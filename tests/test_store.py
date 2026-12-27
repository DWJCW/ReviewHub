"""Regression tests for the SQLite store, including independent concurrent connections."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from reviewhub.store import Conflict, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "subdir" / "review.sqlite"
        self.store = Store(self.path)
        self.first = self.store.publish("doc", "文稿", "<p>第一版</p>", 0)

    def test_publish_round_trip(self):
        s = self.store
        self.assertEqual(self.first["sha256"], sha256("<p>第一版</p>".encode()).hexdigest())
        self.assertEqual(s.publish("doc", "文稿", "<p>第一版</p>", 0), self.first)
        self.assertEqual(s.publish("doc", "文稿", "<p>第一版</p>", 1), self.first)
        second = s.publish("doc", "文稿", "<p>第二版</p>", 1)
        self.assertEqual(second["version"], 2)
        self.assertEqual(second, s.publish("doc", "文稿", "<p>第二版</p>", 1))
        self.assertEqual(s.publish("doc", "改名", "<p>第二版</p>", 2)["version"], 3)
        for base in (0, 1, 2, 4):
            with self.assertRaises(Conflict):
                s.publish("doc", "错版", "wrong", base)
        with self.assertRaises(Conflict):
            s.publish("new", "文稿", "<p>文本</p>", 1)
        reopened = Store(self.path)
        latest = reopened.get("doc")
        self.assertEqual(latest["versions"], [1, 2, 3])
        self.assertEqual(latest["version"], 3)
        self.assertEqual(latest["title"], "改名")
        self.assertEqual(reopened.get("doc", 1)["html"], "<p>第一版</p>")
        self.assertEqual(reopened.get("doc", 2)["title"], "文稿")
        self.assertEqual(len(reopened.list_docs()), 1)

    def test_thread_round_trip_and_open_count(self):
        s = self.store
        anchor = dict(exact="第一版", prefix="前文 ", suffix=" 下文", blockId="p1")
        c = s.comment("doc", 1, anchor, "为什么？", "question")
        self.assertEqual(c["anchor"], anchor)
        self.assertIsNone(c["audio"])
        whole = s.comment("doc", 1, {}, "全文建议", "edit")
        self.assertEqual(whole["anchor"], dict(exact="", prefix="", suffix="", blockId=""))
        self.assertEqual(s.list_docs()[0]["open_count"], 2)
        replies = [s.reply("doc", 1, c["id"], "解释"), s.reply("doc", 1, c["id"], "收到", "user")]
        self.assertEqual([r["author"] for r in replies], ["agent", "user"])
        self.assertEqual(s.status("doc", 1, c["id"], "resolved"), {"status": "resolved"})
        self.assertEqual(s.list_docs()[0]["open_count"], 1)
        self.assertEqual(s.get("doc")["comments"], [dict(c, status="resolved", replies=replies), whole])
        s.status("doc", 1, c["id"], "open")
        self.assertEqual(s.list_docs()[0]["open_count"], 2)
        s.publish("doc", "文稿", "<p>第二版</p>", 1)
        self.assertEqual(s.list_docs()[0]["open_count"], 0)
        self.assertEqual(s.get("doc")["comments"], [])
        self.assertEqual(s.get("doc", 1)["comments"][0], dict(c, replies=replies))
        json.dumps(s.get("doc", 1))

    def test_deletion_is_a_revision_scoped_selection_and_retries_are_safe(self):
        s = self.store
        for anchor in ({}, {"exact": "  "}):
            with self.assertRaises(ValueError):
                s.comment("doc", 1, anchor, "", "delete")
        args = ("doc", 1, {"exact": "第一版"}, "", "delete")
        mark = s.comment(*args, request_id="strike")
        self.assertEqual(mark["tag"], "delete")
        self.assertEqual(Store(self.path).comment(*args, request_id="strike"), mark)
        self.assertEqual(s.inbox()["items"][0]["tag"], "delete")
        self.assertEqual(s.get("doc")["html"], "<p>第一版</p>")
        with self.assertRaises(ValueError):
            s.set_tag("doc", 1, mark["id"], "question")
        whole = s.comment("doc", 1, {}, "note", "edit")
        with self.assertRaises(ValueError):
            s.set_tag("doc", 1, whole["id"], "delete")
        s.publish("doc", "新版", "<p>第一版</p>", 1)
        self.assertEqual(s.get("doc")["comments"], [])
        self.assertEqual(s.get("doc", 1)["comments"], [mark, whole])

    def test_delete_discussion_removes_audio_and_replies_only_on_the_target(self):
        s = self.store
        s.publish("other", "Other", "other", 0)
        keep = s.comment("doc", 1, {}, "keep", "question")
        mark = s.comment("doc", 1, {"exact":"版"}, "", "delete", ("audio/ogg", b"OggSsample"))
        cid = mark["id"]
        reply = s.reply("doc", 1, cid, "answer")
        with self.assertRaises(KeyError):
            s.delete_comment("other", 1, cid, reply["id"])
        with self.assertRaises(Conflict):
            s.delete_comment("doc", 1, cid, None)
        self.assertEqual(s.get("doc")["comments"][1]["replies"], [reply])
        s.delete_comment("doc", 1, cid, reply["id"])
        self.assertEqual(s.get("doc")["comments"], [keep])
        self.assertEqual(s.inbox()["total"], 1)
        self.assertEqual(s.list_docs()[0]["open_count"], 1)
        with closing(sqlite3.connect(self.path)) as db:
            for table in ("attachments", "attachment_digests", "replies", "deletion_marks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_edit_validates_final_content_and_keeps_thread(self):
        s = self.store
        clip = ("audio/ogg", b"OggSone")
        original = s.comment("doc", 1, {"exact":"版"}, "", "discuss", clip)
        aid = original["audio"]["id"]
        cid = original["id"]
        other = s.comment("doc", 1, {}, "other", "edit", clip)
        reply = s.reply("doc", 1, cid, "answered")
        s.status("doc", 1, cid, "resolved")
        for body, remove, additions, error in [
            (" ", [aid], [], ValueError), ("x", [other["audio"]["id"]], [], Conflict),
            ("x", [aid, aid], [], ValueError), ("x", [aid], [("audio/wav", b"bad")], ValueError),
            ("x", [], [clip]*8, ValueError), ("x", [], [("audio/ogg", b"OggS"+bytes(8*1024**2-4))], ValueError)
        ]:
            with self.assertRaises(error):
                s.edit_comment("doc", 1, cid, body, 0, remove, additions, "edit1")
        self.assertEqual(s.audio(aid), clip)
        before = s.get("doc")["comments"][0]
        saved = s.edit_comment("doc", 1, cid, "text", 0, [], [], "edit1")
        self.assertEqual(saved, dict(before, body="text", edit_id=saved["edit_id"], edited_at=saved["edited_at"]))
        self.assertTrue(saved["edited_at"])
        self.assertEqual(saved["replies"], [reply])
        self.assertEqual(saved["status"], "resolved")
        new = s.edit_comment("doc", 1, cid, "text", saved["edit_id"], [aid], [], "edit2")
        self.assertEqual(new["recordings"], [])
        self.assertIsNone(new["audio"])
        with self.assertRaises(KeyError):
            s.audio(aid)
        self.assertEqual(s.get("doc")["comments"], [new, other])

    def test_concurrent_edit_and_rollback(self):
        s = self.store
        item = s.comment("doc", 1, {}, "original", "question", ("audio/mpeg", b"ID3old"))
        aid = item["audio"]["id"]
        def change(key):
            try:
                return s.edit_comment("doc", 1, item["id"], key, 0, [aid], [("audio/mpeg", b"ID3new")], key)
            except Conflict:
                return None
        with s._db(write=True) as db:
            db.execute("""CREATE TRIGGER reject_edit BEFORE INSERT ON events WHEN new.action='edit'
                          BEGIN SELECT RAISE(ABORT,'failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            change("first")
        self.assertEqual(s.get("doc")["comments"], [item])
        self.assertEqual(s.audio(aid)[1], b"ID3old")
        with s._db(write=True) as db:
            db.execute("DROP TRIGGER reject_edit")
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = list(filter(None, pool.map(change, ["first","second"])))
        self.assertEqual(len(winners), 1)
        self.assertEqual(s.get("doc")["comments"], winners)

    def test_cross_scope_and_missing_ids(self):
        s = self.store
        cid = s.comment("doc", 1, {}, "test", "discuss")["id"]
        s.publish("doc", "v2", "two", 1)
        s.publish("other", "v1", "one", 0)
        for doc_id, version in [("doc", 2), ("other", 1), ("missing", 1)]:
            with self.assertRaises(KeyError):
                s.reply(doc_id, version, cid, "reply")
            with self.assertRaises(KeyError):
                s.status(doc_id, version, cid, "resolved")
        for doc_id, version in [("doc", 3), ("missing", 1)]:
            with self.assertRaises(KeyError):
                s.get(doc_id, version)
            with self.assertRaises(KeyError):
                s.comment(doc_id, version, {}, "text", "edit")
        with self.assertRaises(KeyError):
            s.audio(cid)
        comment = s.get("doc", 1)["comments"][0]
        self.assertEqual(comment["status"], "open")
        self.assertEqual(comment["replies"], [])

    def test_retry_keys_bind_operation_target_and_payload(self):
        s = self.store
        s.publish("other", "文稿", "one", 0)
        s.publish("doc", "文稿", "two", 1)
        audio = ("audio/ogg", b"OggSsample")
        args = ("doc", 1, {"exact": "第"}, "body", "edit", audio, "key")
        c = s.comment(*args)
        self.assertEqual(Store(self.path).comment(*args), c)
        for index, changed in enumerate(["other", 2, {}, "changed", "question", ("audio/ogg", b"OggSnew")]):
            with self.subTest(index=index), self.assertRaises(Conflict):
                s.comment(*args[:index], changed, *args[index+1:])
        with self.assertRaises(Conflict):
            s.reply("doc", 1, c["id"], "body", request_id="key")
        reply = s.reply("doc", 1, c["id"], "body", request_id="response")
        self.assertEqual(reply, s.reply("doc", 1, c["id"], "body", request_id="response"))
        with self.assertRaises(Conflict):
            s.reply("doc", 1, c["id"], "body", "user", "response")
        with self.assertRaises(Conflict):
            s.reply("doc", 1, c["id"], "changed", request_id="response")
        self.assertEqual(s.get("doc", 1)["comments"], [dict(c, replies=[reply])])

    def test_audio_metadata_and_boundaries(self):
        s = self.store
        for mime, data in [
            ("audio/webm;codecs=opus", b"\x1aE\xdf\xa3webm"),
            ("audio/mp4", b"\x00\x00\x00\x14ftypM4A "),
            ("audio/ogg", b"OggS" + bytes(8 * 1024**2 - 4)),
            ("audio/wav", b"RIFF1234WAVEdata"),
            ("audio/mpeg", b"ID3mp3"),
            ("audio/mpeg", b"\xff\xfb\x90\x00"),
        ]:
            with self.subTest(mime=mime):
                c = s.comment("doc", 1, {}, "", "question", (mime, data))
                a = c["audio"]
                self.assertEqual(a["size"], len(data))
                self.assertEqual(a["mime"], mime.partition(";")[0])
                self.assertEqual(s.audio(a["id"]), (a["mime"], data))
        json.dumps(s.get("doc"))
        for bad in [("audio/mp4", b"OggS"), ("audio/wav", b"RIFF1234FAKE"),
                    ("audio/ogg", b"OggS" + bytes(8 * 1024**2 - 3)), ("audio/ogg", "OggS"),
                    ("audio/mpeg", b""), ("text/html", b"<audio>"), (1, b"OggS"), ()]:
            with self.assertRaises(ValueError):
                s.comment("doc", 1, {}, "test", "edit", bad)
        self.assertEqual(len(s.get("doc")["comments"]), 6)

    def test_validation(self):
        s = self.store
        for bad_id in ["", "a/b", "../a", "a b", "中文", "a" * 81, 42, None, "a\n"]:
            with self.assertRaises(ValueError):
                s.publish(bad_id, "title", "html", 0)
        for bad_version in [False, True, 0.0, -1, "1", 2**80]:
            with self.assertRaises(ValueError):
                s.publish("doc", "title", "html", bad_version)
        for title, html in [(" ", "x"), ("a" * 161, "x"), ("a", ""), ("a", "界" * 3500000)]:
            with self.assertRaises(ValueError):
                s.publish("new", title, html, 0)
        s.publish("A_1-" * 20, "a" * 160, "x" * (10 * 1024**2), 0)
        for anchor, body, tag in [({}, "", "edit"), ({}, "  ", "edit"), ([], "a", "edit"),
                                  ({"exact": 1}, "a", "edit"), ({"other": ""}, "a", "edit"),
                                  ({}, "x" * 16001, "edit"), ({}, "a", "unknown")]:
            with self.assertRaises(ValueError):
                s.comment("doc", 1, anchor, body, tag)
        for key in ["", "spaces here", "a" * 129, 1, "key\n"]:
            with self.assertRaises(ValueError):
                s.comment("doc", 1, {}, "test", "edit", request_id=key)
        cid = s.comment("doc", 1, {}, "x" * 16000, "question", request_id="k" * 128)["id"]
        with self.assertRaises(ValueError):
            s.reply("doc", 1, cid, " ")
        with self.assertRaises(ValueError):
            s.reply("doc", 1, cid, "text", "admin")
        with self.assertRaises(ValueError):
            s.status("doc", 1, cid, "invalid")

    def test_concurrent_first_start(self):
        path = self.path.with_name("new.sqlite")

        def first_publish(_):
            return Store(path).publish("doc", "title", "html", 0)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(first_publish, range(8)))
        self.assertEqual(results, [results[0]] * 8)
        self.assertEqual(Store(path).get("doc")["versions"], [1])

    def test_concurrent_publish_and_retries(self):
        s = self.store

        def publish(index):
            try:
                return s.publish("doc", "title", str(index), 1)["version"]
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(publish, range(8))).count(2), 1)
            comments = list(pool.map(lambda _: s.comment("doc", 2, {}, "body", "edit",
                                                          request_id="retry"), range(8)))
            self.assertEqual(len({c["id"] for c in comments}), 1)
            replies = list(pool.map(lambda _: s.reply("doc", 2, comments[0]["id"], "reply",
                                                       request_id="answer"), range(8)))
            self.assertEqual(len({r["id"] for r in replies}), 1)
        self.assertEqual(s.get("doc")["comments"], [dict(comments[0], replies=[replies[0]])])

    def test_audit_and_atomic_failure(self):
        s = self.store
        args = ("doc", 1, {"exact": "private quote"}, "private body", "edit",
                ("audio/ogg", b"OggSprivate"), "private-key")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'simulate failure'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                s.comment(*args)
            self.assertEqual(s.get("doc")["comments"], [])
            self.assertEqual(db.execute("SELECT count(*) FROM attachments").fetchone()[0], 0)
            db.execute("DROP TRIGGER reject_event")
            c = s.comment(*args)
            s.comment(*args)
            s.reply("doc", 1, c["id"], "private reply")
            s.status("doc", 1, c["id"], "resolved")
            s.status("doc", 1, c["id"], "resolved")
            actions = [r[0] for r in db.execute("SELECT action FROM events ORDER BY seq")]
            self.assertEqual(actions, ["publish", "comment", "reply", "resolved"])
            log = repr(db.execute("SELECT * FROM events").fetchall())
            for secret in ("private", "文稿", "第一版"):
                self.assertNotIn(secret, log)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
