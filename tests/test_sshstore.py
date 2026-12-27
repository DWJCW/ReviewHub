"""Exercise both ends through local stdio processes. No SSH connection."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from reviewhub.dispatch import dispatch
from reviewhub.sshstore import SSHStore, _transport, _MAX_REQUEST
from reviewhub.store import Store, Conflict


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "hub.sqlite3"
        self.source = Store(db)
        self.source.publish("demo", "title", "secret document", 0)
        self.source.comment("demo", 1, {}, "secret other comment", "edit")
        row = self.source.comment("demo", 1, {"exact": "yes", "prefix": "secret prefix"},
                                  "所选批注", "question", ("audio/mpeg", b"ID3test"))
        self.cid = row["id"]
        self.source.reply("demo", 1, self.cid, "secret previous reply")
        self.bridge = SSHStore("demo", 1, self.cid)
        self.target = {"doc_id": "demo", "version": 1, "comment_id": self.cid}
        command = [sys.executable, "-B", "-m", "reviewhub", "--data", temp.name, "wire"]
        self.enterContext(patch("reviewhub.sshstore._SSH", command))

    def test_only_one_selection(self):
        raw = asyncio.run(_transport(json.dumps(dict(self.target, action="get")).encode()))
        self.assertNotIn(b"secret", raw)
        doc = self.bridge.get("demo", 1)
        self.assertNotIn("html", doc)
        item, = doc["comments"]
        self.assertEqual(item["anchor"], {"exact": "yes"})
        self.assertEqual(self.bridge.audio(item["audio"]["id"]), ("audio/mpeg", b"ID3test"))
        with self.assertRaises(KeyError):
            self.bridge.audio("foreign")
        with self.assertRaises(ValueError):
            self.bridge.get("other", 1)

    def test_restricted_protocol(self):
        for payload in [b"x" * (_MAX_REQUEST + 1),
                        json.dumps(dict(self.target, action="delete")).encode(),
                        json.dumps(dict(self.target, action="get", audio_id="foreign")).encode(),
                        json.dumps(dict(self.target, action="reply", body="x", request_id=None)).encode()]:
            self.assertEqual(json.loads(asyncio.run(_transport(payload))), {"error": "invalid"})
        with self.assertRaises(ValueError):
            self.bridge.reply("demo", 1, "other", "text", request_id="id")
        with self.assertRaises(ValueError):
            self.bridge.reply("demo", 1, self.cid, "text", author="user", request_id="id")

    def test_end_to_end_and_conflict(self):
        self.source.edit_comment("demo", 1, self.cid, "new", 0, [], [("audio/mpeg", b"ID3second")], "edit")
        async def mock_model(provider, cwd, blocks, timeout):
            self.assertNotIn("secret", blocks[0]["text"])
            self.assertEqual(Path(blocks[1]["path"]).read_bytes(), b"ID3test")
            self.assertEqual(Path(blocks[2]["path"]).read_bytes(), b"ID3second")
            return "材料已收到"
        with patch("reviewhub.dispatch._invoke", mock_model):
            first = dispatch(self.bridge, "demo", 1, self.cid, "codex", post=True)
            again = dispatch(self.bridge, "demo", 1, self.cid, "codex", post=True)
            self.assertEqual(first["reply"], again["reply"])
            self.source.status("demo", 1, self.cid, "resolved")
            with self.assertRaises(Conflict):
                self.bridge.reply("demo", 1, self.cid, "later", request_id="key")
            with self.assertRaises(Conflict):
                SSHStore("demo", 1, self.cid).get("demo", 1)
        self.assertEqual(len(self.source.get("demo")["comments"][1]["replies"]), 2)
