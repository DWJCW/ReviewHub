"""Workspace migration, consistency and inbox regression tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from reviewhub.store import Conflict, Store


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hub.sqlite3"
        self.s = Store(self.path)

    def test_empty_create_rename_and_validation(self):
        s = self.s
        self.assertEqual(s.list_workspaces(), [
            dict(id="default", name="默认工作区", doc_count=0, open_count=0)])
        expected = {"id": "paper_1", "name": "论文"}
        self.assertEqual(s.create_workspace("paper_1", " 论文 "), expected)
        self.assertEqual(s.create_workspace("paper_1", "论文"), expected)
        with self.assertRaises(Conflict):
            s.create_workspace("paper_1", "新名称")
        self.assertEqual(s.list_docs("paper_1"), [])
        self.assertEqual(s.inbox("paper_1"), {"items": [], "total": 0, "next_offset": None})
        self.assertEqual(s.rename_workspace("paper_1", "论文修订")["name"], "论文修订")
        s.rename_workspace("default", "归档")
        self.assertEqual([w["name"] for w in Store(self.path).list_workspaces()], ["归档", "论文修订"])
        for invalid in ("", "A", "_abc", "a b", "./x", "a"*49, "中文", 3, None):
            with self.assertRaises(ValueError):
                s.create_workspace(invalid, "test")
        for invalid in ("", " ", None, "a"*81):
            with self.assertRaises(ValueError):
                s.rename_workspace("paper_1", invalid)
        for op in (s.list_docs, s.inbox):
            with self.assertRaises(KeyError):
                op("missing")
        with self.assertRaises(KeyError):
            s.publish("a", "标题", "文本", 0, workspace="missing")
        self.assertEqual(s.list_docs(), [])

    def test_publish_global_id_and_atomic_move_all_versions(self):
        s = self.s
        s.create_workspace("lab", "实验")
        old = s.publish("a", "同名", "第一版", 0, workspace="lab")
        self.assertEqual(old, s.publish("a", "同名", "第一版", 0))
        s.publish("b", "同名", "第一版", 0)
        c = s.comment("a", 1, {}, "意见", "discuss")
        # Check binding before returning a previously successful operation.
        for text, base in [("第一版", 0), ("第二版", 1)]:
            with self.assertRaises(Conflict):
                s.publish("a", "同名", text, base, workspace="default")
        self.assertEqual(s.publish("a", "同名", "第二版", 1)["workspace"], "lab")
        with self.assertRaises(Conflict):
            s.publish("a", "标题", "内容", 1, workspace="lab")
        self.assertEqual(s.list_docs("lab")[0]["open_count"], 0)
        self.assertEqual(s.list_workspaces()[1]["open_count"], 0)
        self.assertEqual(s.inbox("lab")["total"], 1)
        args = ("a", 1, c["id"], "意见回复")
        r = s.reply(*args, workspace="lab", require_open=True, request_id="post-1")
        with self.assertRaises(KeyError):
            s.move_document("a", "missing", "lab")
        self.assertEqual(s.move_document("a", "default", "lab"), dict(id="a", workspace="default"))
        with self.assertRaises(Conflict):
            s.move_document("a", "default", "lab")
        with self.assertRaises(Conflict):
            s.get("a", 1, workspace="lab")
        for key in ("post-1", "post-2"):
            with self.assertRaises(Conflict):
                s.reply(*args, workspace="lab", request_id=key)
        self.assertEqual(s.list_docs("lab"), [])
        self.assertEqual(s.inbox("lab")["total"], 0)
        self.assertEqual(s.inbox("default")["total"], 1)
        self.assertEqual(s.get("a", 1, workspace="default")["comments"][0]["replies"], [r])
        self.assertEqual(s.get("a")["versions"], [1, 2])
        self.assertEqual(s.get("a")["workspace"], "default")
        self.assertEqual(len(s.list_docs("default")), 2)
        s.status("a", 1, c["id"], "resolved")
        with self.assertRaises(Conflict):
            s.reply(*args, workspace="default", require_open=True)

    def test_inbox_history_priority_pagination_and_previews(self):
        s = self.s
        s.create_workspace("lab", "科研")
        s.publish("paper", "旧标题", "一", 0, workspace="lab")
        old = s.comment("paper", 1, {"exact": "原"*300}, "问"*400, "question", ("audio/ogg", b"OggSdata"))
        s.publish("paper", "新标题", "二", 1)
        current = s.comment("paper", 2, {}, "其他", "edit")
        s.reply("paper", 2, current["id"], "已有回复")
        s.publish("other", "其他", "其他", 0)
        s.comment("other", 1, {}, "外部", "question")
        page = s.inbox("lab", limit=1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["next_offset"], 1)
        item, = page["items"]
        self.assertEqual(item["comment_id"], old["id"])
        self.assertEqual((item["version"], item["latest_version"], item["title"]), (1, 2, "旧标题"))
        self.assertTrue(item["has_audio"] and item["needs_reply"])
        self.assertEqual((item["last_author"], item["reply_count"]), ("user", 0))
        self.assertEqual((item["body"], item["exact"]), ("问"*240, "原"*160))
        self.assertNotIn(old["audio"]["id"], json.dumps(item))
        more = s.inbox("lab", 1, page["next_offset"])
        self.assertIsNone(more["next_offset"])
        self.assertEqual(more["items"][0]["last_author"], "agent")
        self.assertFalse(more["items"][0]["needs_reply"])
        s.reply("paper", 2, current["id"], "补"*400, author="user")
        item = s.inbox("lab")["items"][0]
        self.assertEqual((item["comment_id"], item["reply_count"], item["last_body"]),
                         (current["id"], 2, "补"*240))
        self.assertTrue(item["needs_reply"])
        self.assertEqual(s.inbox()["total"], 3)
        self.assertEqual(s.list_workspaces()[1]["open_count"], 1)
        s.status("paper", 1, old["id"], "resolved")
        self.assertEqual(s.inbox("lab")["total"], 1)
        s.status("paper", 1, old["id"], "open")
        self.assertEqual(s.inbox("lab")["items"][0]["comment_id"], old["id"])
        self.assertEqual(s.inbox("lab", 1, 3), dict(total=2, next_offset=None, items=[]))
        for limit, offset in ((0,0), (101,0), (False,0), (1,True), (1,-1), (1,2**64)):
            with self.assertRaises(ValueError):
                s.inbox(limit=limit, offset=offset)

    def test_concurrent_migration_preserves_original_rows_and_retry_receipts(self):
        s = self.s
        s.publish("doc", "文稿", "<p>文字</p>", 0)
        raw = b"OggSvoice"
        args = ("doc", 1, {}, "问题", "question", ("audio/ogg", raw), "key")
        c = s.comment(*args)
        s.reply("doc", 1, c["id"], "回复", request_id="answer")
        s.publish("doc", "文稿", "版本二", 1)
        before = s.get("doc", 1)
        # Reproduce the previous database layout without changing any old rows.
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                DROP TRIGGER default_document_workspace;
                DROP VIEW latest_documents;
                DROP TABLE document_workspaces;
                DROP TABLE workspaces;
                DROP TABLE attachment_digests;
                DROP INDEX events_reopened;
            """)
        with ThreadPoolExecutor(max_workers=8) as pool:
            snapshots = list(pool.map(lambda _: Store(self.path).get("doc", 1), range(8)))
        self.assertEqual(snapshots, [before]*8)
        self.assertEqual(s.list_workspaces(), [
            dict(id="default", name="默认工作区", doc_count=1, open_count=0)])
        self.assertEqual(s.comment(*args), before["comments"][0])
        self.assertEqual(c["audio"]["sha256"], sha256(raw).hexdigest())
        self.assertEqual(s.audio(c["audio"]["id"]), ("audio/ogg", raw))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            db.execute("UPDATE attachments SET data=?", (b"OggSchanged",))
            db.commit()
        with self.assertRaises(ValueError):
            Store(self.path).audio(c["audio"]["id"])

    def test_concurrent_publication_and_move_compare_previous_binding(self):
        s = self.s
        for space in ("a","b","c"):
            s.create_workspace(space, space)

        def publish(space):
            try:
                return s.publish("doc", "title", "same", 0, workspace=space)["workspace"]
            except Conflict:
                return None

        def move(space):
            try:
                return s.move_document("doc", space, winner)["workspace"]
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            spaces = {"a","b","c"}
            results = list(pool.map(publish, spaces))
            self.assertEqual(results.count(None), 2)
            winner = s.get("doc")["workspace"]
            results = list(pool.map(move, spaces - {winner}))
            self.assertEqual(results.count(None), 1)
        self.assertIn(s.get("doc")["workspace"], results)
        self.assertEqual(s.get("doc")["versions"], [1])


if __name__ == "__main__":
    unittest.main()
