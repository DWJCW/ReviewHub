"""Exercise the private web and Agent APIs through one in-memory ASGI gateway."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from reviewhub.gateway import Gateway
from reviewhub.store import Store
from tests import test_gateway


_TARGET = {"workspace": "lab", "doc_id": "paper"}
_HTML = "<article>原文 🧪 &amp; 数据</article>"
_WAV = b"RIFF1234WAVEprivate-data"
_AGENT = {b"x-reviewhub-agent": b"1"}


class AgentApiTests(unittest.IsolatedAsyncioTestCase):
    # Reuse the ASGI message/response assertions without running a real server.
    request = test_gateway.GatewayTests.call

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Gateway(Store(Path(tmp.name) / "hub.db"), test_gateway.HOST, test_gateway.LOGIN,
                           verify_peer=lambda c, s: c == ("127.0.0.1", 1234) and s[1] == 8778)

    async def post(self, path, args, expected=200, headers=None, extra=()):
        raw = json.dumps(args, ensure_ascii=False).encode()
        status, res, data = await self.request(path, "POST", (raw[:2], raw[2:]), headers, extra)
        self.assertEqual(status, expected, (path, data[:200]))
        self.assertNotIn(b"set-cookie", res)
        self.assertTrue(res[b"content-type"].startswith(b"application/json"))
        obj = json.loads(data)
        if expected != 200:
            self.assertEqual(set(obj), {"error"})
        return obj

    async def agent(self, tool, args=None, expected=200):
        return await self.post("/api/agent/" + tool, {} if args is None else args, expected, _AGENT)

    async def seed(self):
        await self.agent("create_workspace", {"name": "科研", "workspace": "lab"})
        return await self.agent("publish_document", dict(_TARGET, title="旧稿", html=_HTML, base_version=0))

    async def add_thread(self, with_audio=True, key="ask"):
        data = dict(version=1, tag="question", anchor={"exact": "原文", "blockId": "p1"},
                    body="如何复核数据？", request_id=key)
        if with_audio:
            data["audio"] = {"mime": "audio/wav", "data": base64.b64encode(_WAV).decode()}
        comment = await self.post("/api/docs/paper/comments", data)
        return dict(_TARGET, version=1, comment_id=comment["id"])

    async def test_owner_identity_peer_origin_method_and_agent_marker(self):
        path = "/api/agent/create_workspace"
        args = {"workspace": "lab", "name": "科研"}
        for override in ({b"x-reviewhub-agent": None}, {b"x-reviewhub-agent": b"0"},
                         {b"origin": None}, {b"origin": b"https://other.invalid"},
                         {b"host": b"other.invalid"}, {b"x-forwarded-proto": b"http"},
                         {b"tailscale-user-login": None}, {b"tailscale-user-login": b"untrusted"},
                         {b"sec-fetch-site": b"cross-site"}):
            with self.subTest(override=override):
                await self.post(path, args, 403, {**_AGENT, **override})
        await self.post(path, args, 403, _AGENT, extra=((b"X-ReviewHub-Agent", b"1"),))
        await self.post(path, args, 400, {**_AGENT, b"content-type": b"text/plain"})
        self.assertEqual((await self.request(path, headers=_AGENT))[0], 404)
        self.assertEqual((await self.request(path, "POST", (b"{}",), _AGENT, port=8777))[0], 403)
        self.assertEqual((await self.agent("list_workspaces"))["workspaces"], [
            dict(id="default", name="默认工作区", doc_count=0, open_count=0)])
        for name in ("ask", "run_command", "delete_document", "set_status"):
            await self.agent(name, expected=404)
        for bad in ([], {"name": "n", "path": "x"}, {"workspace": "NotValid", "name": "name"}):
            await self.agent("create_workspace", bad, 400)

    async def test_old_version_html_digest_pagination_and_recording(self):
        first = await self.seed()
        self.assertEqual(first["url"], self.app.origin + "/?doc=paper")
        self.assertEqual(first["sha256"], sha256(_HTML.encode()).hexdigest())
        thread = await self.add_thread()
        await self.agent("publish_document", dict(_TARGET, title="新版", html="<p>二</p>", base_version=1))
        latest = await self.agent("get_document", _TARGET)
        self.assertEqual((latest["version"], latest["comment_count"], latest["audio_count"]), (2, 0, 0))
        old = dict(_TARGET, version=1)
        meta = await self.agent("get_document", old)
        self.assertNotIn("html", meta)
        self.assertEqual(meta["versions"], [1, 2])
        self.assertEqual((meta["latest_version"], meta["audio_count"], meta["comment_count"]), (2, 1, 1))
        self.assertEqual(meta["html_length"], len(_HTML))
        self.assertEqual(meta["sha256"], first["sha256"])
        chunks, offset = [], 0
        while offset is not None:
            part = await self.agent("get_document", dict(old, include_html=True, offset=offset, limit=5))
            self.assertEqual(part["html"], _HTML[offset:offset+5])
            chunks.append(part["html"])
            if part["next_offset"] is not None:
                self.assertEqual(part["next_offset"], offset + 5)
            offset = part["next_offset"]
        self.assertEqual("".join(chunks), _HTML)
        thread_info, = (await self.agent("list_comments", old))["comments"]
        self.assertEqual(thread_info["anchor"]["exact"], "原文")
        self.assertEqual(thread_info["audio"], {"mime": "audio/wav", "size": len(_WAV)})
        inbox = await self.agent("inbox", {"workspace": "lab"})
        old_item, = inbox["items"]
        self.assertEqual((old_item["version"], old_item["latest_version"], old_item["has_audio"]), (1, 2, True))
        self.assertEqual(old_item["comment_id"], thread["comment_id"])
        full = await self.agent("pull_review", dict(old, audio="open"))
        self.assertEqual(full["html"], _HTML)
        audio = (await self.agent("fetch_audio", thread))["audio"]
        self.assertEqual(audio, full["comments"][0]["audio"])
        self.assertEqual(audio["sha256"], sha256(_WAV).hexdigest())
        self.assertNotIn("data", audio)
        path = "/api/audio/" + audio["id"]
        status, headers, raw = await self.request(path)
        self.assertEqual((status, headers[b"content-type"], raw), (200, b"audio/wav", _WAV))
        self.assertEqual((await self.request(path, headers={b"tailscale-user-login": None}))[0], 403)
        await self.agent("fetch_audio", dict(thread, version=2), 404)
        await self.agent("fetch_audio", dict(thread, comment_id="missing"), 404)
        await self.agent("pull_review", dict(old, audio="unsupported"), 400)

    async def test_workspace_binding_conflict_and_move(self):
        first = await self.seed()
        thread = await self.add_thread()
        publication = dict(_TARGET, title="旧稿", html=_HTML, base_version=0)
        self.assertEqual(first, await self.agent("publish_document", publication))
        await self.agent("publish_document", dict(publication, html="新内容"), 409)
        for name, args in (("get_document", _TARGET), ("list_comments", _TARGET),
                           ("pull_review", _TARGET), ("fetch_audio", thread),
                           ("publish_document", publication), ("reply_comment", dict(thread, body="回答"))):
            with self.subTest(name=name):
                await self.agent(name, dict(args, workspace="default"), 409)
        move = dict(_TARGET, workspace="default", from_workspace="lab")
        self.assertEqual(await self.agent("move_document", move), {"id": "paper", "workspace": "default"})
        await self.agent("move_document", move, 409)
        await self.agent("reply_comment", dict(thread, body="过期回复"), 409)
        self.assertEqual((await self.agent("inbox", {"workspace": "lab"}))["total"], 0)
        moved, = (await self.agent("inbox", {"workspace": "default"}))["items"]
        self.assertEqual((moved["comment_id"], moved["reply_count"]), (thread["comment_id"], 0))

    async def test_replies_idempotency_and_closed_threads(self):
        await self.seed()
        a = await self.add_thread(False)
        b = await self.add_thread(False, "another")
        await self.agent("fetch_audio", a, 404)
        payload = dict(a, body="已补充")
        result = await self.agent("reply_comment", payload)
        self.assertEqual(result["author"], "agent")
        self.assertEqual(result, await self.agent("reply_comment", dict(reversed(payload.items()))))
        explicit = dict(payload, request_id="answer-2", body="更多说明")
        second = await self.agent("reply_comment", explicit)
        self.assertEqual(second, await self.agent("reply_comment", explicit))
        await self.agent("reply_comment", dict(explicit, body="改写"), 409)
        await self.agent("reply_comment", dict(payload, author="user"), 400)
        page = await self.agent("list_comments", dict(_TARGET, limit=1))
        self.assertEqual(page["next_offset"], 1)
        self.assertEqual(page["comments"][0]["replies"], [result, second])
        next_page = await self.agent("list_comments", dict(_TARGET, offset=page["next_offset"], limit=1))
        self.assertEqual(next_page["comments"][0]["id"], b["comment_id"])
        self.assertIsNone(next_page["next_offset"])
        self.assertEqual((await self.agent("inbox"))["items"][0]["comment_id"], b["comment_id"])
        await self.post("/api/docs/paper/status", dict(version=1, comment_id=a["comment_id"], status="resolved"))
        await self.agent("reply_comment", dict(a, body="迟到回复"), 409)
        remaining = await self.agent("list_comments", dict(_TARGET, open_only=True))
        self.assertEqual([c["id"] for c in remaining["comments"]], [b["comment_id"]])
        self.assertEqual((await self.agent("inbox"))["total"], 1)
        closed, = (await self.agent("list_comments", a))["comments"]
        self.assertEqual((closed["status"], closed["reply_count"]), ("resolved", 2))

    async def test_web_workspace_edits_and_agent_catalog(self):
        await self.seed()
        await self.add_thread(False)
        created = await self.post("/api/workspaces/create", {"name": "中文项目"})
        ws = created["id"]
        self.assertRegex(ws, "^[a-z0-9][a-z0-9_-]{0,47}$")
        self.assertEqual(created, await self.agent("create_workspace", {"name": "中文项目"}))
        renamed = await self.post("/api/workspaces/rename", {"workspace": ws, "name": "改名"})
        self.assertEqual(renamed, {"id": ws, "name": "改名"})
        await self.post("/api/workspaces/rename", {"workspace": ws, "name": " "}, 400)
        await self.post("/api/workspaces/create", {"workspace": ws, "name": "重复"}, 409)
        await self.post("/api/docs/paper/move", {"workspace": ws}, 400)
        move = {"workspace": ws, "from_workspace": "lab"}
        self.assertEqual(await self.post("/api/docs/paper/move", move), {"id": "paper", "workspace": ws})
        await self.post("/api/docs/paper/move", move, 409)
        await self.agent("publish_document", dict(workspace=ws, doc_id="paper2", title="旧稿",
                                                  html="另一份", base_version=0))
        status, _, body = await self.request()
        self.assertEqual(status, 200)
        catalog = json.loads(body)
        self.assertEqual(catalog["workspaces"], (await self.agent("list_workspaces"))["workspaces"])
        active = next(w for w in catalog["workspaces"] if w["id"] == ws)
        self.assertEqual((active["name"], active["doc_count"], active["open_count"]), ("改名", 2, 1))
        self.assertEqual({d["workspace"] for d in catalog["documents"]}, {ws})
        query = dict(workspace=ws, query="PAPER", limit=1)
        first = await self.agent("list_documents", query)
        self.assertEqual((first["total"], first["next_offset"]), (2, 1))
        more = await self.agent("list_documents", dict(query, offset=first["next_offset"]))
        self.assertIsNone(more["next_offset"])
        self.assertEqual({d["id"] for d in first["documents"] + more["documents"]}, {"paper", "paper2"})
        self.assertEqual((await self.agent("list_documents", {"workspace": "lab"}))["total"], 0)
        self.assertEqual((await self.request("/?workspace=" + ws))[0], 200)


if __name__ == "__main__":
    unittest.main()
