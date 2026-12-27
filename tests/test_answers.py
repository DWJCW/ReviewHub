"""Offline question-answer scheduling. No network, model or real model clients."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from reviewhub.answers import AnswerError, Answers
from reviewhub.store import Conflict, Store


class AnswerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hub.sqlite3"
        self.store = Store(self.path)
        self.store.create_workspace("other", "其他")
        self.store.publish("doc", "文稿", "<p>第一版</p>", 0)
        self.question = self.add("第一问")
        self.target = ("doc", "default", 1, self.question)
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.addCleanup(self.resume.set)
        self.calls = []

    def add(self, text, tag="question"):
        return self.store.comment("doc", 1, {"exact": "第一版"}, text, tag)["id"]

    def slow(self, doc, item):
        self.calls.append(item["id"])
        self.entered.set()
        if not self.resume.wait(5):
            raise TimeoutError
        return "回答"

    def wait(self, queue, submitted, state="done"):
        end = time.monotonic() + 5
        self.assertRegex(submitted["job_id"], "^[0-9a-f]{32}$")
        while time.monotonic() < end:
            status = queue.get(submitted["job_id"])
            if status["state"] != "pending":
                self.assertEqual(status["state"], state, status)
                return status
            time.sleep(0.002)
        self.fail("queue never finished")

    def test_edit_during_generation_does_not_publish_stale_answer(self):
        queue = Answers(self.store, self.slow)
        first = queue.submit(*self.target, "old")
        self.assertTrue(self.entered.wait(3))
        self.store.edit_comment("doc", 1, self.question, "changed", 0, [], [], "edit")
        second = queue.submit(*self.target, "new")
        self.resume.set()
        self.wait(queue, first, "failed")
        self.wait(queue, second)
        self.assertEqual(len(self.store.get("doc")["comments"][0]["replies"]), 1)

    def test_validate_without_generating(self):
        fn = Mock()
        q = Answers(self.store, fn)
        for index, invalid in [(0,"../doc"), (1,None), (1,"A"), (2,False), (2,0), (3,[]),
                               (3,"short"), (3,"z"*32), (4,""), (4,None), (4,"x"*129), (4,"a b")]:
            values = [*self.target, "key"]
            values[index] = invalid
            with self.subTest(index=index), self.assertRaises(ValueError):
                q.submit(*values)
        with self.assertRaises(ValueError):
            q.get("abc")
        with self.assertRaises(KeyError):
            q.get("a"*32)
        for i, val in [(0, "missing"), (2, 2), (3, "a"*32)]:
            values = [*self.target, "k"]
            values[i] = val
            with self.assertRaises(KeyError):
                q.submit(*values)
        with self.assertRaises(Conflict):
            q.submit("doc", "other", 1, self.question, "bad-space")
        for tag in ("discuss", "edit"):
            with self.assertRaises(Conflict):
                q.submit("doc", "default", 1, self.add("不是问题", tag), "bad-tag")
        self.store.status("doc", 1, self.question, "resolved")
        with self.assertRaises(Conflict):
            q.submit(*self.target, "closed")
        self.store.status("doc", 1, self.question, "open")
        self.store.reply("doc", 1, self.question, "已答")
        with self.assertRaises(Conflict):
            q.submit(*self.target, "answered")
        fn.assert_not_called()

    def test_one_answer_only_on_selected_revision_and_followup(self):
        self.add("另一条无关的批注")
        self.store.publish("doc", "新版", "<p>第二版</p>", 1)
        before = self.store.get("doc", 1)
        generate = Mock(return_value="只回答问题。")
        q = Answers(self.store, generate)
        first = q.submit(*self.target, "answer-1")
        done = self.wait(q, first)
        self.assertEqual(done, q.submit(*self.target, "answer-1"))
        doc, item = generate.call_args.args
        self.assertEqual(doc["comments"], [item])
        self.assertEqual((doc["html"], item["id"]), (before["html"], self.question))
        after = self.store.get("doc", 1)
        answer = after["comments"][0]["replies"].pop()
        self.assertEqual((answer["body"], answer["author"]), ("只回答问题。", "agent"))
        self.assertEqual(before, after)
        self.assertEqual(self.store.get("doc")["comments"], [])
        self.store.reply("doc", 1, self.question, "能再说明吗？", author="user")
        restarted = Answers(Store(self.path), generate)
        self.assertEqual(restarted.submit(*self.target, "answer-1")["state"], "done")
        generate.assert_called_once()
        self.wait(restarted, restarted.submit(*self.target, "answer-2"))
        self.assertEqual(generate.call_count, 2)
        replies = self.store.get("doc", 1)["comments"][0]["replies"]
        self.assertEqual([r["author"] for r in replies], ["agent", "user", "agent"])

    def test_single_worker_two_waiters_and_concurrent_duplicate_clicks(self):
        q = Answers(self.store, self.slow)
        ids = [self.add("问题" + str(i)) for i in range(3)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(lambda i: q.submit(*self.target, "k" + str(i)), range(16)))
        self.assertTrue(self.entered.wait(3))
        self.assertEqual(jobs, [jobs[0]] * len(jobs))
        self.assertEqual(jobs[0]["state"], "pending")
        with self.assertRaises(Conflict):
            q.submit("doc", "default", 1, ids[0], "k0")
        waiting = [q.submit("doc", "default", 1, cid, cid) for cid in ids[:2]]
        with self.assertRaises(Conflict):
            q.submit("doc", "default", 1, ids[2], "too-many")
        self.assertEqual(q.submit(*self.target, "more-clicks"), jobs[0])
        self.assertEqual(self.calls, [self.question])
        self.resume.set()
        for job in [jobs[0], *waiting]:
            self.wait(q, job)
        self.assertEqual(self.calls, [self.question, *ids[:2]])
        self.wait(q, q.submit("doc", "default", 1, ids[2], "too-many"))
        self.assertEqual(self.calls, [self.question, *ids])

    def test_two_instances_share_receipt_and_preflight(self):
        a, b = Answers(self.store, self.slow), Answers(Store(self.path), self.slow)
        first = a.submit(*self.target, "same")
        self.assertTrue(self.entered.wait(3))
        second = b.submit(*self.target, "same")
        self.resume.set()
        self.wait(a, first)
        self.wait(b, second)
        self.assertEqual(self.calls, [self.question])
        self.assertEqual(len(self.store.get("doc")["comments"][0]["replies"]), 1)
        with self.assertRaises(Conflict):
            Answers(Store(self.path), self.slow).submit("doc", "default", 1, self.add("其他问题"), "same")

    def test_stale_pending_question_skipped_before_generation(self):
        q = Answers(self.store, self.slow)
        first = q.submit(*self.target, "one")
        self.assertTrue(self.entered.wait(3))
        other = self.add("第二问")
        second = q.submit("doc", "default", 1, other, "two")
        self.store.status("doc", 1, other, "resolved")
        self.resume.set()
        self.wait(q, first)
        self.wait(q, second, "failed")
        self.assertEqual(self.calls, [self.question])

    def test_changes_during_generation_never_post(self):
        for i, change in enumerate(("resolved", "user", "agent", "workspace")):
            with self.subTest(change=change):
                self.resume.clear()
                self.entered.clear()
                cid = self.add(change)
                q = Answers(self.store, self.slow)
                job = q.submit("doc", "default", 1, cid, str(i))
                self.assertTrue(self.entered.wait(3))
                if change == "resolved":
                    self.store.status("doc", 1, cid, "resolved")
                elif change == "workspace":
                    self.store.move_document("doc", "other", "default")
                else:
                    self.store.reply("doc", 1, cid, "人工追加", author=change)
                self.resume.set()
                self.wait(q, job, "failed")
                item = self.store.get("doc")["comments"][-1]
                self.assertEqual(item["status"], "resolved" if change == "resolved" else "open")
                self.assertEqual([r["body"] for r in item["replies"]],
                                 ["人工追加"] if change in ("user", "agent") else [])

    def test_atomic_last_reply_guard_and_legacy_reply(self):
        reply = self.store.reply
        args = ("doc", 1, self.question)
        original = reply(*args, "first", author="user", expected_last_reply=None)
        with self.assertRaises(Conflict):
            reply(*args, "stale", expected_last_reply=None)
        reply(*args, "answer", expected_last_reply=original["id"])
        with self.assertRaises(Conflict):
            reply(*args, "duplicate", expected_last_reply=original["id"])
        reply(*args, "legacy")
        self.assertEqual(len(self.store.get("doc")["comments"][0]["replies"]), 3)

    def test_failure_redaction_and_explicit_retry_only(self):
        generate = Mock(side_effect=[AnswerError("服务繁忙，请稍后再试。\nsecret"),
                                     RuntimeError("secret"), "", "x"*16001, None, "成功"])
        q = Answers(self.store, generate)
        for i in range(5):
            failed = self.wait(q, q.submit(*self.target, str(i)), "failed")
            self.assertNotIn("secret", str(failed))
            if i == 0:
                self.assertEqual(failed["error"], "服务繁忙，请稍后再试。")
            self.assertEqual(q.submit(*self.target, str(i)), failed)
        self.assertEqual(self.store.get("doc")["comments"][0]["replies"], [])
        self.wait(q, q.submit(*self.target, "retry"))
        self.assertEqual(generate.call_count, 6)
        self.assertEqual(len(self.store.get("doc")["comments"][0]["replies"]), 1)


if __name__ == "__main__":
    unittest.main()
