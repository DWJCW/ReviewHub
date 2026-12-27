"""Exercise JSON-RPC through the real CLI, without an MCP SDK dependency."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from reviewhub.store import Store


def call(name, **arguments):
    return {"method": "tools/call", "params": {"name": name, "arguments": arguments}}


def data(response):
    return json.loads(response["result"]["content"][0]["text"])


class MCPTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "hub.sqlite3")

    def exchange(self, *messages, publish=False):
        args = [sys.executable, "-B", "-m", "reviewhub", "--data", str(self.root), "mcp", "demo"]
        if publish:
            args.append("--allow-publish")
        init = {"method": "initialize", "params": {"protocolVersion": "2025-11-25",
                "clientInfo": {"name": "test", "version": "1"}, "capabilities": {}}}
        lines = [json.dumps({"jsonrpc": "2.0", "id": 0, **init}),
                 '{"jsonrpc":"2.0","method":"notifications/initialized"}']
        for i, msg in enumerate(messages, 1):
            lines.append(msg if isinstance(msg, str) else json.dumps({"jsonrpc": "2.0", "id": i, **msg}))
        proc = subprocess.run(args, cwd=Path(__file__).resolve().parents[1], check=True,
                              input="\n".join(lines) + "\n", capture_output=True,
                              encoding="utf-8", timeout=10)
        responses = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-11-25")
        return responses[1:]

    def test_scope_and_protocol(self):
        info, denied, other, malformed, ping = self.exchange(
            {"method": "tools/list"}, call("publish_document", title="x", html="x", base_version=0),
            call("get_document", doc_id="other"), "{", {"method": "ping"})
        self.assertEqual({t["name"] for t in info["result"]["tools"]},
                         {"get_document", "reply_comment", "list_comments"})
        self.assertEqual(denied["error"]["code"], -32602)
        self.assertEqual(data(other)["error"], "invalid_input")
        self.assertEqual(malformed["error"]["code"], -32700)
        self.assertEqual(ping["result"], {})
        self.assertEqual(self.store.list_docs(), [])

    def test_publish_and_pages(self):
        pub, meta, start, end, conflict, path, wrong = self.exchange(
            call("publish_document", title="示例", html="ab中🙂", base_version=0),
            call("get_document"), call("get_document", include_html=True, limit=2),
            call("get_document", version=1, include_html=True, offset=2),
            call("publish_document", title="stale", html="x", base_version=0),
            call("publish_document", title="path", path="/tmp/x", base_version=1),
            call("get_document", version=True), publish=True)
        self.assertEqual(data(pub)["version"], 1)
        self.assertNotIn("html", data(meta))
        self.assertEqual(data(start)["next_offset"], 2)
        self.assertEqual(data(start)["html"] + data(end)["html"], "ab中🙂")
        self.assertIsNone(data(end)["next_offset"])
        self.assertEqual(data(conflict)["error"], "conflict")
        self.assertTrue(path["result"]["isError"])
        self.assertTrue(wrong["result"]["isError"])

    def test_comments_and_replies(self):
        s = self.store
        for doc in ("demo", "other"):
            s.publish(doc, "title", "text", 0)
        other = s.comment("other", 1, {}, "private", "edit")
        c = s.comment("demo", 1, {"exact": "text"}, "意见", "question",
                      audio=("audio/mpeg", b"ID3private"))
        s.comment("demo", 1, {}, "next", "edit")
        args = dict(version=1, comment_id=c["id"], body="答复")
        reply = call("reply_comment", **args, request_id="r1")
        one, two, invalid, foreign, page, more = self.exchange(
            reply, reply, call("reply_comment", **args),
            call("reply_comment", version=1, comment_id=other["id"], body="x", request_id="r2"),
            call("list_comments", limit=1), call("list_comments", offset=1))
        self.assertEqual(data(one), data(two))
        self.assertEqual(data(invalid)["error"], "invalid_input")
        self.assertEqual(data(foreign)["error"], "not_found")
        self.assertEqual(data(page)["next_offset"], 1)
        self.assertEqual(data(more)["comments"][0]["body"], "next")
        item = data(page)["comments"][0]
        self.assertEqual(item["replies"], [data(one)])
        self.assertEqual(item["audio"], {"mime": "audio/mpeg", "size": 10})
        self.assertEqual(item["replies"][0]["author"], "agent")
        self.assertEqual(s.get("other")["comments"][0]["replies"], [])
