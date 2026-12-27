"""Private HTTPS ingress behind Tailscale Serve. No listening socket here.

Validate the actual connection from the local daemon before trusting Serve
headers. No application-level credentials are accepted on this listener.
"""
import asyncio
from http.client import HTTPMessage
from io import BytesIO
import re
import time
from threading import BoundedSemaphore

from .server import Handler, request_limit


_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"{_LABEL}\.{_LABEL}\.ts\.net")
_TIMEOUT = 12
_SINGLE = ("Cookie", "Origin", "Authorization", "Content-Type", "Content-Length",
           "Transfer-Encoding", "Sec-Fetch-Site")


class _Request(Handler):
    """Adapt an already parsed ASGI message to Handler without socket setup."""

    def __init__(self, app):
        self.server = app
        self.headers = HTTPMessage()
        self.rfile = BytesIO()
        self.wfile = BytesIO()
        self.response_headers = []
        self.status = None

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, keyword, value):
        if keyword.lower() != "connection":
            self.response_headers.append((keyword.lower().encode("ascii"), value.encode("latin1")))

    def end_headers(self):
        pass


def _reject(app, code):
    req = _Request(app)
    req._error(code, "请求被拒绝" if code < 500 else "服务暂时不可用")
    if code == 405:
        req.send_header("Allow", "GET, POST")
    return req


class Gateway:
    def __init__(self, store, host, login, *, verify_peer, redirect_port=None, diagnostics=None):
        if not isinstance(host, str) or not _HOST.fullmatch(host):
            raise ValueError("需要完整的 Tailscale 主机名")
        if (not isinstance(login, str) or not re.fullmatch(r"[!-~]{1,254}", login)
                or "," in login):
            raise ValueError("需要单个有效的 Tailscale 登录名")
        self.diagnostics = diagnostics
        self.store = store
        self.host = host
        self.origin = "https://" + host
        self.login = login
        self.verify_peer = verify_peer
        self.redirect_port = redirect_port
        self._slots = BoundedSemaphore(8)

    async def _http(self, scope, receive):
        client = scope.get("client")
        if not client or client[0] != "127.0.0.1":
            return _reject(self, 403)
        req = _Request(self)
        headers = req.headers
        raw_headers = scope.get("headers", ())
        if len(raw_headers) > 100 or sum(len(k) + len(v) for k, v in raw_headers) > 32768:
            return _reject(self, 431)
        for name, value in raw_headers:
            if not re.fullmatch(rb"[!#$%&'*+.^_`|~a-zA-Z0-9-]+", name) or re.search(rb"[\0\r\n]", value):
                return _reject(self, 400)
            headers[name.decode("ascii")] = value.decode("latin1")
        server = scope.get("server")
        if not server or not await asyncio.to_thread(self.verify_peer, client, server):
            return _reject(self, 403)
        # A separate upstream handles HTTP. No input can turn a request on
        # that port into a request for content; the destination is constant.
        if server[1] == self.redirect_port:
            if scope.get("method") != "GET" or scope.get("path") != "/":
                return _reject(self, 403)
            query = scope.get("query_string", b"")
            suffix = "?" + query.decode() if re.fullmatch(rb"(?:doc=[A-Za-z0-9_-]{1,80}|workspace=[a-z0-9][a-z0-9_-]{0,47})", query) else ""
            req.send_header("Location", self.origin + "/" + suffix)
            req._send(308, b"", "text/plain")
            return req
        if (headers.get_all("host") != [self.host]
                or headers.get_all("x-forwarded-proto") != ["https"]
                or headers.get_all("tailscale-user-login") != [self.login]):
            return _reject(self, 403)
        req.send_header("Strict-Transport-Security", "max-age=86400")
        if any(len(headers.get_all(name, [])) > 1 for name in _SINGLE):
            return _reject(self, 400)
        req.command = scope.get("method")
        if req.command not in ("GET", "POST"):
            return _reject(self, 405)
        if req.command == "POST" and headers.get("origin") != self.origin:
            return _reject(self, 403)
        path = scope["path"]
        query = scope.get("query_string", b"")
        if len(path) + len(query) > 2048:
            return _reject(self, 414)
        if (not path.isascii() or "?" in path or scope.get("raw_path") not in (None, path.encode())
                or not query.isascii()):
            return _reject(self, 400)
        req.path = path + ("?" + query.decode("ascii") if query else "")
        limit = 0 if req.command == "GET" else (100 if req.path == "/api/session" else request_limit(req.path))
        length = headers.get("content-length")
        transfer = headers.get("transfer-encoding")
        if transfer is not None and (length is not None or transfer.lower() != "chunked"):
            return _reject(self, 400)
        if length is not None:
            if not re.fullmatch("[0-9]{1,12}", length):
                return _reject(self, 400)
            length = int(length)
            if length > limit:
                return _reject(self, 413)

        # ASGI gives us decoded chunks. Cap the actual bytes even without a
        # Content-Length, and never trust a smaller advertised length.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _TIMEOUT
        async with asyncio.timeout_at(deadline):
            while True:
                message = await receive()
                if loop.time() >= deadline:
                    return _reject(self, 408)
                if message["type"] == "http.disconnect":
                    return None
                if message["type"] != "http.request":
                    return _reject(self, 400)
                chunk = message.get("body", b"")
                if req.rfile.tell() + len(chunk) > limit:
                    return _reject(self, 413)
                req.rfile.write(chunk)
                if not message.get("more_body"):
                    break
        size = req.rfile.tell()
        if length is not None and size != length:
            return _reject(self, 400)
        del headers["Transfer-Encoding"]
        del headers["Content-Length"]
        headers["Content-Length"] = str(size)
        req.rfile.seek(0)
        await asyncio.to_thread(req.do_GET)
        return req if req.status is not None else _reject(self, 503)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif event["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return
        start = time.monotonic()
        status, outcome = None, "interrupted"
        acquired = self._slots.acquire(blocking=False)
        try:
            try:
                req = await self._http(scope, receive) if acquired else _reject(self, 503)
            except TimeoutError:
                req = _reject(self, 408)
            except Exception:
                # Keep exception details, paths, headers and user content out of logs.
                req = _reject(self, 500)
            if req is None:
                outcome = "disconnect"
            else:
                status = req.status
                await send({"type": "http.response.start", "status": req.status,
                            "headers": req.response_headers})
                await send({"type": "http.response.body", "body": req.wfile.getvalue()})
                outcome = "response" if acquired else "busy"
        finally:
            if acquired:
                self._slots.release()
            if self.diagnostics is not None:
                await asyncio.to_thread(self.diagnostics.request, scope.get("method"), scope.get("path", ""),
                                        status, outcome, round((time.monotonic() - start) * 1000))
