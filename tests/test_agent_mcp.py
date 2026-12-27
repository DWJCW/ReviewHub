"""Workspace MCP integration through the UTF-8 stdio loop. No network or cache."""
import base64
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from reviewhub.agent_mcp import serve
from reviewhub.store import Conflict


TARGET = {"workspace": "papers", "doc_id": "ch-01"}
THREAD = {**TARGET, "version": 2, "comment_id": "c1"}


def tool(name, /, **args):
    return {"method": "tools/call", "params": {"name": name, "arguments": args}}


def payload(response):
    return json.loads(response["result"]["content"][0]["text"])


class AgentMCPTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.call.side_effect = lambda tool, **args: {"tool": tool, "args": args}

    def exchange(self, *requests, read_only=False):
        messages = [
            {"method": "initialize", "id": 0, "params": {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "tests", "version": "1"}}},
            {"method": "notifications/initialized"},
            *[dict(req, id=i) for i, req in enumerate(requests, 1)],
        ]
        source = b"".join((json.dumps({"jsonrpc": "2.0", **msg}, ensure_ascii=False)
                            + "\n").encode() for msg in messages)
        output = io.BytesIO()
        with patch("sys.stdin", SimpleNamespace(buffer=io.BytesIO(source))), \
                patch("sys.stdout", SimpleNamespace(buffer=output)):
            serve(self.client, read_only=read_only)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in responses], list(range(len(requests) + 1)))
        self.assertIn("untrusted", responses[0]["result"]["instructions"])
        return responses[1:]

    def test_all_routes_forward_explicit_args(self):
        actions = [
            tool("list_workspaces"),
            tool("create_workspace", name="学术论文", workspace="papers"),
            tool("list_documents", workspace="papers", query="卫星", offset=3, limit=100),
            tool("inbox", offset=1),
            tool("get_document", **TARGET, version=2, include_html=True, offset=3, limit=20),
            tool("list_comments", **THREAD, reply_offset=1, open_only=True),
            tool("reply_comment", **THREAD, body="已说明"),
            tool("publish_document", **TARGET, title="版本", html="<p>新版本</p>", base_version=2),
            tool("move_document", **TARGET, from_workspace="drafts"),
            tool("pull_review", **TARGET, audio="none"),
            tool("fetch_audio", **THREAD),
        ]
        info, *results = self.exchange({"method": "tools/list"}, *actions)
        self.assertEqual({t["name"] for t in info["result"]["tools"]},
                         {a["params"]["name"] for a in actions})
        for req, result in zip(actions, results):
            params = req["params"]
            self.assertEqual(payload(result), {"tool": params["name"], "args": params["arguments"]})

    def test_remote_read_only_keeps_cache_access(self):
        writes = ["create_workspace", "reply_comment", "publish_document", "move_document"]
        info, cache, audio, *blocked = self.exchange(
            {"method": "tools/list"}, tool("pull_review", **TARGET),
            tool("fetch_audio", **THREAD), *(tool(n) for n in writes), read_only=True)
        schemas = {t["name"]: t["inputSchema"] for t in info["result"]["tools"]}
        self.assertEqual(set(schemas), {"list_workspaces", "list_documents", "inbox",
                                       "get_document", "list_comments", "pull_review", "fetch_audio"})
        self.assertEqual(schemas["pull_review"]["properties"]["audio"]["default"], "open")
        self.assertFalse(schemas["fetch_audio"]["properties"]["native"]["default"])
        self.assertEqual(self.client.call.call_count, 2)
        self.assertEqual(payload(cache)["tool"], "pull_review")
        self.assertEqual(len(audio["result"]["content"]), 1)
        self.assertTrue(all(r["error"]["code"] == -32602 for r in blocked))

    def test_reject_before_client(self):
        invalid = self.exchange(
            tool("create_workspace", workspace="missing_name"),
            tool("list_documents", workspace="../other"),
            tool("inbox", limit=101), tool("inbox", offset=-1),
            tool("get_document", **TARGET, version=True),
            tool("list_comments", **TARGET, reply_offset=2),
            tool("reply_comment", **THREAD, body="\t"),
            tool("reply_comment", **THREAD, body="ok", request_id="bad id"),
            tool("publish_document", **TARGET, title="x", base_version=0, path="/tmp/doc"),
            tool("move_document", **TARGET),
            tool("pull_review", **TARGET, audio="yes"),
            tool("fetch_audio", **THREAD, native=1),
            tool("fetch_audio", **THREAD, path="/tmp/x"))
        self.assertTrue(all(payload(r)["error"] == "invalid_input" for r in invalid))
        self.client.call.assert_not_called()

    def test_audio_only_in_native_audio_content(self):
        data = base64.b64encode(b"ID3a").decode()
        block = {"type": "audio", "data": data, "mimeType": "audio/mpeg"}
        meta = {"path": "/cache/fixture.mp3"}
        # Even a client returning an unexpected attachment must not expose it in text.
        self.client.call.side_effect = [dict(meta, _audio=block), dict(meta, _audio=block),
                                        {"path": "/cache/other.ogg"}, dict(meta, _audio=block)]
        native = tool("fetch_audio", **THREAD, native=True)
        plain, audio, other = self.exchange(tool("fetch_audio", **THREAD), native, native)
        self.assertEqual(payload(plain), meta)
        self.assertEqual(len(plain["result"]["content"]), 1)
        self.assertEqual(payload(audio), meta)
        self.assertEqual(audio["result"]["content"][1], block)
        self.assertIn("native_notice", payload(other))
        with patch("reviewhub.agent_mcp._AUDIO_LIMIT", 3):
            self.assertEqual(payload(self.exchange(native)[0])["error"], "invalid_input")

    def test_expected_client_errors(self):
        self.client.call.side_effect = [ValueError("invalid query"), KeyError("missing"),
                                        Conflict("stale"), OSError("sensitive path")]
        rows = self.exchange(*(tool("list_workspaces") for _ in range(4)))
        self.assertTrue(all(r["result"]["isError"] for r in rows))
        self.assertEqual([payload(r)["error"] for r in rows],
                         ["invalid_input", "not_found", "conflict", "io_error"])
        self.assertNotIn("sensitive path", str(rows))
