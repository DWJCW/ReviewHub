"""Offline client integration. Both the fixture store and cache are temporary."""
import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import wave

from reviewhub import agent_api
from reviewhub.client import Client, OneThread, ORIGIN
from reviewhub.store import Conflict, Store


TARGET = dict(workspace="lab", doc_id="Paper", version=1)
HTML = "<article><p>第一版 🔬</p></article>"


def wav_fixture(sample):
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        writer.writeframes(sample.to_bytes(2, "little") * 320)
    return output.getvalue()


class ClientTests(unittest.TestCase):
    def setUp(self):
        guard = patch("reviewhub.client.HTTPSConnection", side_effect=AssertionError("network disabled"))
        guard.start()
        self.addCleanup(guard.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root / "private"
        self.root.mkdir(mode=0o700)
        self.store = Store(root / "db" / "hub.sqlite3")
        self.store.create_workspace("lab", "实验室")
        self.store.publish("Paper", "标题", HTML, 0, workspace="lab")
        self.wav = wav_fixture(12)
        self.open = self.store.comment("Paper", 1, {"exact": "第一版"}, "数据依据？", "question",
                                       ("audio/wav", self.wav))
        self.closed = self.store.comment("Paper", 1, {}, "", "edit", ("audio/wav", wav_fixture(34)))
        self.store.status("Paper", 1, self.closed["id"], "resolved")
        self.text = self.store.comment("Paper", 1, {}, "无附件", "discuss")
        self.store.publish("Paper", "第二版", "<p>第二版</p>", 1)
        self.audio_id = self.open["audio"]["id"]
        self.thread = dict(TARGET, comment_id=self.open["id"])
        self.downloads = []
        self.client = Client(self.root, transport=self.transport)

    def transport(self, path, payload=None):
        if path.startswith("/api/audio/"):
            self.assertIsNone(payload)
            aid = path.removeprefix("/api/audio/")
            self.downloads.append(aid)
            return self.store.audio(aid)
        self.assertTrue(path.startswith("/api/agent/"))
        return agent_api.run(self.store, path.removeprefix("/api/agent/"), payload, ORIGIN)

    def test_default_pull_historical_version_hashes_and_private_files(self):
        report = self.client.call("pull_review", **TARGET)
        self.assertEqual((report["version"], report["latest_version"], report["threads"]), (1, 2, 3))
        self.assertEqual((report["complete"], report["failed"], report["cached"]), (True, 0, 0))
        self.assertEqual(self.downloads, [self.audio_id])
        clip, = report["audio"]
        self.assertEqual(clip["comment_id"], self.open["id"])
        self.assertEqual(clip["sha256"], sha256(self.wav).hexdigest())
        self.assertEqual(Path(clip["path"]).read_bytes(), self.wav)
        self.assertEqual(Path(report["source"]).read_bytes(), HTML.encode())
        doc = json.loads(Path(report["comments_json"]).read_text())
        self.assertEqual(doc["sha256"], sha256(HTML.encode()).hexdigest())
        self.assertEqual(doc["local_audio"], {self.open["id"]: clip["path"]})
        self.assertNotIn("html", doc)
        digest = Path(report["comments_md"]).read_text()
        for snippet in ("第一版", "数据依据？", self.closed["id"], "未下载", "fetch_audio"):
            self.assertIn(snippet, digest)
        self.assertNotIn(base64.b64encode(self.wav).decode(), digest)
        for path in self.root.rglob("*"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
        latest = self.client.call("pull_review", workspace="lab", doc_id="Paper")
        self.assertEqual((latest["version"], latest["recordings"]), (2, 0))
        self.assertNotEqual(latest["source"], report["source"])
        self.assertEqual(Path(report["source"]).read_text(), HTML)

    def test_multiple_recordings_and_scoped_fetch(self):
        extra = wav_fixture(77)
        saved = self.store.edit_comment("Paper", 1, self.open["id"], "new", 0, [],
                                        [("audio/wav", extra)], "edit")
        second = saved["recordings"][1]["id"]
        result = self.client.call("pull_review", **TARGET)
        self.assertEqual(self.downloads, [self.audio_id, second])
        self.assertEqual(result["recordings"], 2)
        md = Path(result["comments_md"]).read_text()
        for clip in result["audio"]:
            self.assertIn(clip["path"], md)
        meta = self.client.call("list_comments", **self.thread)["comments"][0]
        self.assertEqual([a["id"] for a in meta["recordings"]], self.downloads)
        native = self.client.call("fetch_audio", **self.thread, audio_id=second, native=True)
        self.assertEqual(base64.b64decode(native["_audio"]["data"]), extra)
        with self.assertRaises(KeyError):
            self.client.call("fetch_audio", **self.thread, audio_id=self.closed["audio"]["id"])
        adapter = OneThread(self.client, "lab", "Paper", 1, self.open["id"])
        self.assertEqual(adapter.audio(second), ("audio/wav", extra))

    def test_audio_modes_and_distinct_review_snapshots(self):
        none = self.client.call("pull_review", **TARGET, audio="none")
        self.assertEqual(none["recordings"], 0)
        self.assertEqual(self.downloads, [])
        everything = self.client.call("pull_review", **TARGET, audio="all")
        self.assertEqual(everything["recordings"], 2)
        self.assertEqual(self.downloads, [self.audio_id, self.closed["audio"]["id"]])
        again = self.client.call("pull_review", **TARGET, audio="all")
        self.assertEqual(again["cached"], 2)
        self.assertEqual(again["comments_json"], everything["comments_json"])
        self.store.reply("Paper", 1, self.open["id"], "新回复")
        changed = self.client.call("pull_review", **TARGET, audio="all")
        self.assertNotEqual(changed["comments_json"], again["comments_json"])
        self.assertIn("新回复", Path(changed["comments_md"]).read_text())
        self.assertNotIn("新回复", Path(again["comments_md"]).read_text())
        self.assertEqual(len(self.downloads), 2)

    def test_same_size_cache_tampering_triggers_repair(self):
        first = self.client.call("pull_review", **TARGET)
        source, clip = Path(first["source"]), Path(first["audio"][0]["path"])
        source.write_bytes(b"x" * len(HTML.encode()))
        clip.write_bytes(wav_fixture(56))
        repaired = self.client.call("pull_review", **TARGET)
        self.assertEqual(repaired["cached"], 0)
        self.assertEqual(self.downloads, [self.audio_id, self.audio_id])
        self.assertEqual(source.read_text(), HTML)
        self.assertEqual(clip.read_bytes(), self.wav)
        self.assertTrue(self.client.call("fetch_audio", **self.thread)["cached"])
        self.assertEqual(len(self.downloads), 2)
        self.assertFalse(list(self.root.rglob(".tmp-*")))

    def test_invalid_snapshot_and_thread_metadata_never_download(self):
        snapshot = self.transport("/api/agent/pull_review", TARGET)
        for field, value in (("id", "other"), ("workspace", "other"), ("version", 2),
                             ("sha256", "0"*64), ("html", "tampered")):
            with self.subTest(field=field), patch.object(self.client, "request",
                                                        return_value={**snapshot, field: value}):
                with self.assertRaises(ValueError):
                    self.client.call("pull_review", **TARGET)
        metadata = self.transport("/api/agent/fetch_audio", self.thread)
        for field, value in (("doc_id", "other"), ("workspace", "other"),
                             ("version", 2), ("comment_id", self.closed["id"])):
            with self.subTest(field=field), patch.object(self.client, "request",
                                                        return_value={**metadata, field: value}):
                with self.assertRaises(ValueError):
                    self.client.call("fetch_audio", **self.thread)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(self.downloads, [])

    def test_missing_and_invalid_downloads_report_partial_results(self):
        for response in [KeyError("missing"), ("audio/mpeg", self.wav),
                         ("audio/wav", self.wav[:-2]), ("audio/wav", wav_fixture(99))]:
            def transport(path, payload=None):
                if path == "/api/audio/" + self.audio_id:
                    if isinstance(response, Exception):
                        raise response
                    return response
                return self.transport(path, payload)
            with self.subTest(response=type(response)), patch.object(self.client, "request", transport):
                result = self.client.call("pull_review", **TARGET, audio="all")
                self.assertFalse(result["complete"])
                self.assertEqual((result["failed"], result["recordings"]), (1, 1))
                self.assertEqual(result["audio_errors"][0]["comment_id"], self.open["id"])
                self.assertEqual(result["audio"][0]["comment_id"], self.closed["id"])
                self.assertIn("未下载", Path(result["comments_md"]).read_text())
                self.assertFalse(list(self.root.rglob(self.audio_id + ".wav")))
                with self.assertRaises((ValueError, KeyError)):
                    self.client.call("fetch_audio", **self.thread, native=True)
        restored = self.client.call("pull_review", **TARGET, audio="all")
        self.assertEqual((restored["complete"], restored["recordings"], restored["cached"]), (True, 2, 1))

    def test_native_only_when_requested_and_exact_wav(self):
        plain = self.client.call("fetch_audio", **self.thread)
        self.assertNotIn("_audio", plain)
        self.assertNotIn(base64.b64encode(self.wav).decode(), json.dumps(plain))
        native = self.client.call("fetch_audio", **self.thread, native=True)
        self.assertTrue(native["cached"])
        self.assertEqual(self.downloads, [self.audio_id])
        self.assertEqual(native["_audio"]["mimeType"], "audio/wav")
        self.assertEqual(base64.b64decode(native["_audio"]["data"], validate=True), self.wav)
        with self.assertRaises(KeyError):
            self.client.call("fetch_audio", **TARGET, comment_id=self.text["id"])
        with self.assertRaises(Conflict):
            self.client.call("fetch_audio", **dict(self.thread, workspace="default"))

    def test_bound_thread_audio_reply_and_resolution(self):
        adapter = OneThread(self.client, "lab", "Paper", 1, self.open["id"])
        self.assertEqual(adapter.get("Paper", 1)["comments"], [self.open])
        with self.assertRaises(ValueError):
            adapter.get("Paper", 2)
        with self.assertRaises(KeyError):
            adapter.audio(self.closed["audio"]["id"])
        with self.assertRaises(KeyError):
            OneThread(self.client, "lab", "Paper", 2, self.open["id"])
        self.assertEqual(self.downloads, [])
        self.assertEqual(adapter.audio(self.audio_id), ("audio/wav", self.wav))
        self.assertEqual(adapter.audio(self.audio_id), ("audio/wav", self.wav))
        self.assertEqual(self.downloads, [self.audio_id])
        args = dict(doc_id="Paper", version=1, comment_id=self.open["id"], body="说明",
                    author="agent", request_id="answer", require_open=True)
        for field, invalid in (("doc_id", "Other"), ("version", 2), ("comment_id", self.closed["id"]),
                               ("author", "user"), ("require_open", False)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                adapter.reply(**dict(args, **{field: invalid}))
        reply = adapter.reply(**args)
        self.assertEqual(adapter.reply(**args), reply)
        self.store.status("Paper", 1, self.open["id"], "resolved")
        with self.assertRaises(Conflict):
            adapter.reply(**dict(args, body="迟到", request_id="late"))
        self.assertEqual(self.store.get("Paper", 1)["comments"][0]["replies"], [reply])

    def test_private_folder_permissions_symlinks_and_case_sensitive_ids(self):
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            self.client.call("pull_review", **TARGET)
        self.root.chmod(0o700)
        outside = self.root.parent / "other"
        outside.mkdir(mode=0o700)
        (self.root / "cache").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.client.call("pull_review", **TARGET)
        self.assertFalse(list(outside.iterdir()))
        (self.root / "cache").unlink()
        self.store.publish("paper", "同名", "其他", 0, workspace="lab")
        upper = self.client.call("pull_review", **TARGET, audio="none")
        lower = self.client.call("pull_review", **dict(TARGET, doc_id="paper"))
        self.assertNotEqual(upper["source"].casefold(), lower["source"].casefold())
        self.assertEqual(Path(upper["source"]).read_text(), HTML)


if __name__ == "__main__":
    unittest.main()
