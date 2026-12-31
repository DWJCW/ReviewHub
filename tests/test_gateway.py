"""Exercise ASGI messages in memory, without binding a port or using Tailscale."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reviewhub.gateway import Gateway
from reviewhub.server import LIMIT
from reviewhub.private import identity, owns_connection
import os
import sys
import socket
from reviewhub.store import Store


HOST = "demo.tail123.ts.net"
LOGIN = "review+private@example.org"
BASE = {b"host": HOST.encode(), b"x-forwarded-proto": b"https",
        b"tailscale-user-login": LOGIN.encode()}


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "review.db")
        store.publish("test", "private title", "<p>private document</p>", 0)
        self.app = Gateway(store, HOST, LOGIN, redirect_port=8777, verify_peer=lambda c, s: c == ("127.0.0.1", 1234))

    async def call(self, path="/api/docs", method="GET", chunks=(b"",), headers=None,
                   extra=(), client="127.0.0.1", disconnect=False, port=8778):
        path, _, query = path.partition("?")
        h = BASE.copy()
        if method == "POST":
            h.update({b"origin": self.app.origin.encode(), b"content-type": b"application/json"})
        h.update(headers or {})
        scope = {"type": "http", "http_version": "1.1", "scheme": "http",
                 "server": ("127.0.0.1", port), "client": (client, 1234) if client else None, "method": method,
                 "path": path, "raw_path": path.encode(), "query_string": query.encode(),
                 "headers": [(k, v) for k, v in h.items() if v is not None] + list(extra)}
        sent = []
        queue = [{"type": "http.request", "body": chunk, "more_body": i + 1 < len(chunks)}
                 for i, chunk in enumerate(chunks)]

        async def receive():
            if disconnect:
                return {"type": "http.disconnect"}
            if not queue:
                await asyncio.sleep(2)
            return queue.pop(0)

        async def send(message):
            sent.append(message)

        await self.app(scope, receive, send)
        if disconnect:
            self.assertEqual(sent, [])
            return
        start, final = sent
        self.assertEqual(start["type"], "http.response.start")
        self.assertEqual(final["type"], "http.response.body")
        res = dict(start["headers"])
        self.assertEqual(res[b"cache-control"], b"no-store")
        self.assertNotIn(b"connection", res)
        self.assertNotIn(b"access-control-allow-origin", res)
        self.assertEqual(int(res[b"content-length"]), len(final["body"]))
        if start["status"] != 200:
            self.assertNotIn(b"private", final["body"])
            self.assertNotIn(b"set-cookie", res)
        return start["status"], res, final["body"]

    async def test_reader_previews_opt_in(self):
        from reviewhub import previews
        store = self.app.store
        c = store.comment('test',1,{},'','edit',audio=('audio/webm',b'\x1aE\xdf\xa3test'))
        previews.setup(store)
        previews.process(store,previews.pending(store,0),lambda *a: ('only-reader',2),0)
        path = '/api/docs/test/previews/1'
        self.assertEqual((await self.call(path))[0],404)
        self.app.voice_previews = True
        self.assertEqual((await self.call(path,headers={b'tailscale-user-login':None}))[0],403)
        self.assertEqual(json.loads((await self.call(path))[2])[c['audio']['id']]['text'],'only-reader')
        self.assertNotIn(b'only-reader',(await self.call('/api/docs/test'))[2])
        agent = {b'x-reviewhub-agent': b'1'}
        self.assertEqual((await self.call(path,headers=agent))[0],404)
        self.assertEqual((await self.call('/api/agent/previews','POST',(b'{}',),agent))[0],404)

    async def test_direct_owner_no_cookie(self):
        for headers in ({}, {b"cookie": b"__Host-rh=expired"}, {b"authorization": b"Bearer stale"}):
            status, response, data = await self.call(headers=headers)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(data)["remote"])
            self.assertIn(b"strict-transport-security", response)
            self.assertNotIn(b"set-cookie", response)
            self.assertEqual(json.loads(data)["documents"][0]["id"], "test")
        for path in ("/api/session", "/api/logout"):
            status, _, _ = await self.call(path, "POST", (b"{}",))
            self.assertEqual(status, 404)
        status, _, content = await self.call("/api/docs/test?version=1")
        self.assertEqual(status, 200)
        self.assertIn("private document", json.loads(content)["frame"])
        payload = json.dumps(dict(version=1, tag="edit", body="ok", request_id="one")).encode()
        status, _, _ = await self.call("/api/docs/test/comments", "POST", (payload[:3], payload[3:]),
                                       {b"content-length": str(len(payload)).encode()})
        self.assertEqual(status, 200)

    async def test_only_canonical_redirect_and_top_level_links(self):
        http = {b"x-forwarded-proto": b"http"}
        for suffix, expected in [("", ""), ("?doc=test", "?doc=test"), ("?next=unsafe", "")]:
            status, h, content = await self.call("/"+suffix, headers=http, port=8777)
            self.assertEqual((status, content), (308, b""))
            self.assertEqual(h[b"location"], (self.app.origin+"/"+expected).encode())
        self.assertEqual((await self.call("/api/docs", headers=http, port=8777))[0], 403)
        self.assertEqual((await self.call("/", "POST", (b"{}",), http, port=8777))[0], 403)
        self.assertEqual((await self.call("/", headers=http))[0], 403)
        self.assertEqual((await self.call("/api/docs", port=8777))[0], 403)
        self.assertEqual((await self.call("/", port=8777))[0], 308)
        outside = {b"sec-fetch-site": b"cross-site", b"sec-fetch-mode": b"navigate"}
        self.assertEqual((await self.call("/", headers=outside))[0], 200)
        self.assertEqual((await self.call(headers=outside))[0], 403)

    async def test_untrusted_loopback(self):
        self.app.verify_peer = lambda *args: False
        for path in ("/", "/api/docs", "/api/audio/" + "a"*32):
            self.assertEqual((await self.call(path))[0], 403)

    async def test_identity_checked_on_every_request(self):
        cookie = {b"cookie": b"__Host-rh=old"}
        for name, invalid in ((b"host", b"elsewhere"), (b"tailscale-user-login", b"other@example.org"),
                              (b"x-forwarded-proto", b"http")):
            for value in (None, invalid):
                self.assertEqual((await self.call(headers={**cookie, name: value}))[0], 403)
            self.assertEqual((await self.call(headers=cookie, extra=[(name.upper(), BASE[name])]))[0], 403)
        for client in ("::1", "192.0.2.10", None):
            self.assertEqual((await self.call(client=client, headers=cookie))[0], 403)
        for origin in (b"null", None, b"https://other"):
            self.assertEqual((await self.call("/api/logout", "POST",
                                              headers={**cookie, b"origin": origin}))[0], 403)
        self.assertEqual((await self.call(headers=cookie))[0], 200)
        self.assertEqual((await self.call(method="DELETE", headers=cookie))[0], 405)
        self.assertEqual((await self.call("/", headers={b"tailscale-user-login": None}))[0], 403)

    async def test_limits_deadline_disconnect(self):
        for h, status in [({b"content-length": str(LIMIT+1).encode()}, 413),
                          ({b"content-length": b"9"}, 400), ({b"content-length": b"-1"}, 400),
                          ({b"content-length": b"2", b"transfer-encoding": b"chunked"}, 400)]:
            self.assertEqual((await self.call("/api/docs/test/comments", "POST", (b"{}",), h))[0], status)
        with patch("reviewhub.server.LIMIT", 8):
            result = await self.call("/api/docs/test/comments", "POST", (b"1234", b"56789"),
                                     {b"transfer-encoding": b"chunked"})
            self.assertEqual(result[0], 413)
        with patch("reviewhub.gateway._TIMEOUT", 0.01):
            self.assertEqual((await self.call(chunks=()))[0], 408)
        await self.call(disconnect=True)

    async def test_configuration_and_private_errors(self):
        for host in ("example.com:8443", "a.tail123.ts.net:8443", "a.tail123.ts.net:443",
                     "ü.tail123.ts.net:8443", "a.tail123.ts.net:8443/path"):
            with self.assertRaises(ValueError):
                Gateway(None, host, LOGIN, verify_peer=None)
        for login in ("", None, "a,other", "a\n", "a b"):
            with self.assertRaises(ValueError):
                Gateway(None, HOST, login, verify_peer=None)
        with patch.object(self.app.store, "list_docs", side_effect=RuntimeError("private data")):
            self.assertEqual((await self.call())[0], 500)

    async def test_pdf_range_never_bypasses_identity(self):
        raw = b"%PDF-1.7\nrange test\n%%EOF"
        token = self.app.store.start_pdf(len(raw))["token"]
        self.app.store.put_pdf(token, 0, raw)
        self.app.store.finish_pdf(token, "PDF", "default", "pdf", 0)
        path = "/api/docs/pdf/pdf/1/content"
        good = {b"range": b"bytes=0-7", b"accept-encoding": b"gzip"}
        self.assertEqual((await self.call(path, headers={**good, b"tailscale-user-login":None}))[0],403)
        self.assertEqual((await self.call(path, headers={**good, b"sec-fetch-site":b"cross-site"}))[0],403)
        self.assertEqual((await self.call(path, headers=good, extra=[(b"range", b"bytes=8-9")]))[0],400)
        status, headers, data = await self.call(path, headers=good)
        self.assertEqual((status, data),(206,raw[:8]))
        self.assertEqual(headers[b"content-range"],f"bytes 0-7/{len(raw)}".encode())
        self.assertNotIn(b"content-encoding",headers)
        self.assertEqual((await self.call(path,headers={b"range":b"bytes=999-1000"}))[0],416)

    async def test_audio_and_lifespan(self):
        raw = b"RIFF1234WAVEprivate"
        item = self.app.store.comment("test", 1, {}, "", "edit", ("audio/wav", raw))
        path = "/api/audio/" + item["audio"]["id"]
        self.assertEqual((await self.call(path, headers={b"tailscale-user-login":None}))[0], 403)
        status, headers, data = await self.call(path)
        self.assertEqual((status, headers[b"content-type"], data), (200, b"audio/wav", raw))
        events = iter(("lifespan.startup", "lifespan.shutdown"))
        sent = []

        async def receive():
            return {"type": next(events)}

        async def send(message):
            sent.append(message["type"])

        await self.app({"type": "lifespan"}, receive, send)
        self.assertEqual(sent, ["lifespan.startup.complete", "lifespan.shutdown.complete"])
        self.assertEqual((await self.call(path))[0], 200)


class PeerTest(unittest.TestCase):
    def test_untagged_owner(self):
        info = {"BackendState":"Running", "Self":{"DNSName":HOST+".", "UserID":1},
                "User":{"1":{"LoginName":LOGIN}}}
        self.assertEqual(identity(info), (HOST, LOGIN))
        for extra in ({"Tags":["tag:web"]},{"UserID":2},{"DNSName":""}):
            with self.assertRaises(ValueError):
                identity(dict(info, Self=dict(info["Self"], **extra)))
        with self.assertRaises(ValueError):
            identity(dict(info, BackendState="NeedsLogin"))

    @unittest.skipUnless(sys.platform == "linux", "Linux dedicated daemon only")
    def test_kernel_ownership(self):
        with socket.socket() as listener, socket.socket() as outbound:
            listener.bind(("127.0.0.1",0))
            listener.listen(1)
            outbound.connect(listener.getsockname())
            conn, addr = listener.accept()
            with conn:
                self.assertTrue(owns_connection(Path("/proc/self"), addr, conn.getsockname()))
                self.assertFalse(owns_connection(Path("/proc/0"), addr, conn.getsockname()))
                self.assertFalse(owns_connection(Path("/proc/self"), addr, ("127.0.0.1",0)))


if __name__ == "__main__":
    unittest.main()
