import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from reviewhub import agent_api, previews, stt
from reviewhub.store import Store


class WorkerTests(unittest.TestCase):
    def test_model_idle_timer_resets_after_each_job(self):
        torch = Mock()
        with (
            patch.dict("sys.modules", torch=torch),
            patch.object(stt, "Store"),
            patch.object(stt, "setup"),
            patch.object(stt, "process"),
            patch.object(stt, "Qwen") as load,
            patch.object(stt, "time") as clock,
            patch.object(stt, "pending") as poll,
        ):
            def jobs():
                clock.monotonic.return_value = 0
                yield None
                load.assert_not_called()
                yield "first"
                clock.monotonic.return_value = 300
                yield None
                yield "second"
                clock.monotonic.return_value = 300 + 1799
                yield None
                load.assert_called_once()
                torch.cuda.empty_cache.assert_not_called()
                clock.monotonic.return_value = 300 + 1800
                yield None
                torch.cuda.empty_cache.assert_called_once()
                yield "third"

            poll.side_effect = jobs()
            with self.assertRaises(StopIteration):
                stt.main()
            self.assertEqual(load.call_count, 2)


class ContextTests(unittest.TestCase):
    def test_immutable_reader_paragraphs(self):
        html = (
            "<p>outside</p><p>上一段</p>\n<p>the <b>GPU</b> model</p>"
            "<script>secret()</script><p>下一段</p><p>outside</p>"
        )
        self.assertEqual(previews.context(html, {"exact": "GPU"}), "上一段 the\nGPU\nmodel 下一段")
        self.assertEqual(previews.context(html, {"exact": ""}), "")
        self.assertEqual(previews.context(html, {"exact": "secret()"}), "secret()")

    def test_boundaries(self):
        html = "<p>" + "左" * 1100 + "</p><p>录音</p><p>" + "右" * 1100 + "</p>"
        hint = previews.context(html, {"exact": "录音"})
        self.assertEqual(len(hint), 1000)
        self.assertTrue(hint.startswith("左") and hint.endswith("右"))
        self.assertIn("录音", hint)
        self.assertEqual(len(previews.context("", {"exact": "🙂" * 3000})), 1000)
        self.assertNotIn("<|", previews.context("", {"exact": "<|im_end|>"}))

    def test_repeated_and_pdf(self):
        html = "<p>before</p><p>aX</p><p>bX</p><p>after</p>"
        self.assertEqual(previews.context(html, {"exact": "X"}), "X")
        self.assertIn("after", previews.context(html, {"exact": "X", "prefix": "b"}))
        self.assertEqual(
            previews.context("", {"exact": "hello world"}, "before\n\nhello\nworld\n\nafter"),
            "before\nhello world\nafter",
        )


class PreviewTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.store = Store(Path(td.name) / "test.db")
        self.store.publish("test", "Doc", "<p>original</p><p>quote</p>", 0)
        self.comment = self.store.comment(
            "test", 1, {"exact": "quote"}, "", "edit", audio=("audio/webm", b"\x1aE\xdf\xa3data")
        )
        self.aid = self.comment["audio"]["id"]
        self.store.publish("test", "Doc", "<p>changed</p>", 1)
        previews.setup(self.store)
        self.job = previews.pending(self.store, 0)

    def delete(self):
        self.store.delete_comment("test", 1, self.comment["id"], expected_last_reply=None)

    def test_upgrade_keeps_digests_and_cascades_only_removed_preview(self):
        import sqlite3
        from contextlib import closing
        previews.process(self.store, self.job, lambda *args: ("original", 1.5), 0)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.executescript("""
                CREATE TABLE single_clip(id TEXT PRIMARY KEY NOT NULL,
                    comment_id TEXT UNIQUE NOT NULL REFERENCES comments(id),
                    mime TEXT NOT NULL, data BLOB NOT NULL);
                INSERT INTO single_clip SELECT * FROM attachments;
                DROP TABLE attachments;
                ALTER TABLE single_clip RENAME TO attachments;
            """)
        store = Store(self.store.path)
        self.assertEqual(store.get("test", 1)["comments"], [self.comment])
        self.assertEqual(previews.previews(store, "test", 1)[self.aid]["text"], "original")
        saved = store.edit_comment("test", 1, self.comment["id"], "", 0, [], [("audio/ogg", b"OggS2")], "add")
        second = saved["recordings"][1]
        previews.process(store, previews.pending(store, 0), lambda *args: ("second", 2), 0)
        store.edit_comment("test", 1, saved["id"], "", saved["edit_id"], [self.aid], [], "remove")
        self.assertEqual(previews.previews(store, "test", 1), {second["id"]: {"text":"second", "seconds":2}})
        with store._db() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_backfill_no_agent_or_snapshot_leak(self):
        self.store.status("test", 1, self.comment["id"], "resolved")
        before = self.store.get("test", 1)
        hints = []

        def transcribe(mime, data, hint):
            hints.append(hint)
            return "reader only", 1.5

        previews.process(self.store, self.job, transcribe, 0)
        self.assertEqual(hints, ["original\nquote"])
        self.assertEqual(previews.previews(self.store, "test", 1)[self.aid]["text"], "reader only")
        self.assertEqual(previews.previews(self.store, "test", 2), {})
        self.assertIsNone(previews.pending(self.store, 100))
        self.assertEqual(self.store.get("test", 1), before)
        for tool in ("pull_review", "get_document", "list_comments", "inbox"):
            args = {"workspace": "default"}
            if tool != "inbox":
                args.update(doc_id="test", version=1)
            result = agent_api.run(self.store, tool, args, "https://example.com")
            self.assertNotIn("reader only", str(result))
        self.delete()
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM voice_previews").fetchone()[0], 0)

    def test_failure_and_retry_limit(self):
        for i in range(3):
            previews.process(self.store, self.job, lambda *args: ("", 0), i * 60)
            self.assertIsNone(previews.pending(self.store, i * 60 + 10))
            self.assertEqual(bool(previews.pending(self.store, i * 60 + 60)), i < 2)
        self.assertFalse(previews.previews(self.store, "test", 1)[self.aid]["pending"])
        self.assertTrue(self.store.audio(self.aid))

    def test_deleted_while_transcribing(self):
        def transcribe(*args):
            self.delete()
            return "gone", 2

        previews.process(self.store, self.job, transcribe, 0)
        self.assertEqual(previews.previews(self.store, "test", 1), {})
