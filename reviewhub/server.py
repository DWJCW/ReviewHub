"""Loopback UI and shared review API. Private proxy ingress is isolated in private.py."""
import base64
import gzip
from functools import lru_cache
from io import BytesIO
from hashlib import sha256
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from http.cookies import SimpleCookie, CookieError
from .sessions import Sessions
from . import control, agent_api
import sqlite3
import threading

from .reader import frame, SCRIPT_HASH, STYLE_HASH
from .store import MAX_CLIPS, PDF_CHUNK, Conflict

ROOT = Path(__file__).parent / "static"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}
for name in ("pdf.min.mjs","pdf.worker.min.mjs"):
    STATIC["/pdfjs/"+name] = ("pdfjs/"+name, "text/javascript; charset=utf-8")
STATIC["/pdf.js"] = ("pdf.js", "text/javascript; charset=utf-8")
# Freeze the entire reader build when the process starts. Deployment can
# replace files in the checkout before restarting this process; deriving the
# hash and reading a resource at different times would violate immutable URLs.
_ASSET_BYTES = {name: (ROOT / name).read_bytes() for name in
                sorted({name for name, _ in STATIC.values()} | {"pdfjs/resources.zip"})}


def _asset_prefix():
    return _ASSET_PREFIX


def _asset_digest():
    digest = sha256()
    for name, content in _ASSET_BYTES.items():
        digest.update(name.encode())
        digest.update(content)
    return "/assets/" + digest.hexdigest()[:16]


_ASSET_PREFIX = _asset_digest()


@lru_cache(maxsize=16)
def _static_payload(page):
    name, mime = STATIC[page]
    raw = _ASSET_BYTES[name]
    if page == "/":
        prefix = _asset_prefix().encode()
        for file in (b"/app.css", b"/app.js", b"/i18n.js"):
            raw = raw.replace(b'"' + file + b'"', b'"' + prefix + file + b'"')
    compressed = gzip.compress(raw, compresslevel=9, mtime=0)
    return raw, compressed, mime


def _accepts_gzip(headers):
    qualities = {}
    for field in headers.get_all("Accept-Encoding", []):
        for item in field.split(","):
            coding, *parameters = item.lower().strip().split(";")
            quality = 1.0
            for parameter in parameters:
                match = re.fullmatch(r"q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)", parameter.strip())
                quality = float(match[1]) if match else 0.0
            coding = coding.strip()
            qualities[coding] = max(qualities.get(coding, 0), quality)
    return qualities.get("gzip", qualities.get("*", 0)) > 0


CSP = (f"default-src 'none'; script-src 'self' '{SCRIPT_HASH}'; style-src 'self' '{STYLE_HASH}'; "
       "worker-src 'self'; font-src 'self' blob: data:; img-src data: blob:; frame-src 'self'; connect-src 'self'; media-src blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
LIMIT = 12 * 1024 * 1024
def request_limit(path):
    if path in ('/api/agent/stage_resource', '/api/agent/publish_bundle', '/api/agent/publish_document'):
        return 24 * 1024**2
    return LIMIT


LIBRARY = re.compile(r"/(?:\?(?:doc=[A-Za-z0-9_-]{1,80}|workspace=[a-z0-9][a-z0-9_-]{0,47}))?")
DOC = r"/api/docs/([A-Za-z0-9_-]{1,80})"


def _decode_audio(audio):
    if not isinstance(audio, dict) or not isinstance(audio.get("data"), str):
        raise ValueError
    return audio.get("mime"), base64.b64decode(audio["data"], validate=True)


class Hub(ThreadingHTTPServer):
    # Explicit ceiling on concurrent HTTP workers. Connections are single request.
    def __init__(self, store, port):
        self.store = store
        self.sessions = Sessions()
        self.login = None
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.host

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            return self.shutdown_request(request)
        request.settimeout(12)
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "ReviewHub"
    sys_version = ""

    def log_message(self, *args):
        pass  # No titles, URL parameters, credentials or audio in console.

    def _send(self, status, body, mime=None, disposition=None, *, cache="no-store", headers=()):
        if not mime:
            body = json.dumps(body, ensure_ascii=False).encode()
            mime = "application/json; charset=utf-8"
        self.send_response(status)
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.send_header("Content-Type", mime)
        if getattr(self, "set_cookie", None):
            self.send_header("Set-Cookie", self.set_cookie)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._send(status, {"error": message})

    def do_GET(self):
        try:
            self._route()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except KeyError:
            self._error(404, "找不到文档、版本或批注")
        except Conflict:
            self._error(409, "请求与已保存内容冲突，请刷新后再试")
        except (ValueError, TypeError, OverflowError, RecursionError):
            self._error(400, "请检查输入长度、音频格式和请求参数")
        except sqlite3.Error:
            self._error(503, "存储暂时不可用，请稍后重试")

    do_POST = do_GET

    def _local_access(self, origin, post, h):
        sessions = self.server.sessions
        key = "rh_local_" + str(self.server.server_port)
        flags = "; HttpOnly; SameSite=Strict; Path=/"
        jar = SimpleCookie()
        try:
            jar.load(h.get("Cookie", ""))
        except CookieError:
            return self._error(400, "请清理无效的 Cookie")
        token = jar[key].value if key in jar else ""
        if post and self.path == "/api/session":
            auth = h.get("Authorization", "")
            if (h.get_content_type() != "application/json" or "Transfer-Encoding" in h or
                    len(h.get_all("Content-Length", [])) != 1 or
                    not 0 < int(h["Content-Length"]) <= 100 or
                    json.loads(self.rfile.read(int(h["Content-Length"]))) != {}):
                return self._error(400, "激活请求格式错误")
            if not auth.startswith("Bearer ") or len(h.get_all("Authorization", [])) != 1:
                return self._error(401, "缺少激活码")
            fresh = sessions.redeem(origin, auth[7:])
            if not fresh:
                return self._error(401, "无效或已过期的激活码")
            sessions.revoke(origin, token)
            self.set_cookie = key + "=" + fresh + flags
            return self._send(200, {"ok": True, "remote": False})
        if not sessions.check(origin, token):
            return self._error(401, "请重新激活此设备")
        if post and self.path == "/api/logout":
            sessions.revoke(origin, token)
            self.set_cookie = key + "=; Max-Age=0" + flags
            return self._send(200, {"ok": True})
        return True

    def _route(self):
        post = self.command == "POST"
        h = self.headers
        origin = self.server.origin
        remote = self.server.login is not None
        landing = remote and not post and h.get("Sec-Fetch-Mode") == "navigate" and (
            self.path == "/install" or LIBRARY.fullmatch(self.path))
        if (h.get_all("Host") != [self.server.host] or
                (post or "Origin" in h) and h.get_all("Origin") != [origin] or
                (not landing and h.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"))):
            return self._error(403, "请使用指定的同源地址访问")
        if remote and h.get_all("Tailscale-User-Login") != [self.server.login]:
            return self._error(403, "需要已授权的 Tailscale 身份")
        page = "/" if LIBRARY.fullmatch(self.path) else self.path
        # Cache only immutable generic reader assets, never the shell, PDF
        # ranges, doc state or authenticated user data.
        asset = re.fullmatch(r"/assets/([0-9a-f]{16})(/.*)", page)
        static_cache = "no-store"
        if asset:
            if post or not page.startswith(_asset_prefix() + "/") or asset[2] == "/":
                return self._error(404, "未找到")
            page = asset[2]
            static_cache = "private, max-age=31536000, immutable"
        if not post and page in STATIC:
            raw, compressed, mime = _static_payload(page)
            encoded = _accepts_gzip(h) and len(compressed) < len(raw)
            headers = [("Vary", "Accept-Encoding")]
            if encoded:
                headers.append(("Content-Encoding", "gzip"))
            return self._send(200, compressed if encoded else raw, mime,
                              cache=static_cache, headers=headers)
        if not post and re.fullmatch(r"/pdfjs/(?:cmaps|standard_fonts)/[a-zA-Z0-9_-]+\.(?:bcmap|ttf|pfb)", page):
            with zipfile.ZipFile(BytesIO(_ASSET_BYTES["pdfjs/resources.zip"])) as resources:
                data = resources.read(page.removeprefix("/pdfjs/"))
            return self._send(200, data, "font/ttf" if page.endswith(".ttf") else "application/octet-stream",
                              cache=static_cache)
        if asset:
            return self._error(404, "未找到")
        if remote and not post and page in ("/install/style.css", "/install/copy.js"):
            if page.endswith(".css"):
                return self._send(200, (ROOT/"install.css").read_bytes(), "text/css; charset=utf-8")
            return self._send(200, (ROOT/"install.js").read_bytes(), "text/javascript; charset=utf-8")
        if remote and not post and page in ("/install", "/install/reviewhub.pyz", "/install/skill", "/install/reviewhub-skill.zip", "/install/reviewhub.sha256"):
            from .distribution import payload
            content, mime = payload(page, origin)
            disposition = None
            if page.endswith((".zip", ".pyz")):
                disposition = f'attachment; filename="{page.split("/")[-1]}"'
            return self._send(200, content, mime, disposition)
        if remote:
            # Serve verifies the identity on every request. There is no private
            # session to mint, renew or revoke, even for a stale cookie.
            if self.path in ("/api/session", "/api/logout"):
                return self._error(404, "私网身份由 Tailscale 管理")
        elif not self._local_access(origin, post, h):
            return
        store = self.server.store
        answers = getattr(self.server, "answers", None) if remote else None
        if not post:
            if answers and (job := re.fullmatch(r"/api/answers/([a-f0-9]{32})", self.path)):
                return self._send(200, answers.get(job[1]))
            voice = remote and not h.get_all("X-ReviewHub-Agent") and getattr(self.server, "voice_previews", False)
            if voice and (m := re.fullmatch(DOC + r"/previews/([1-9][0-9]{0,8})", self.path)):
                from .previews import previews
                return self._send(200, previews(store, m[1], int(m[2])))
            if self.path == "/api/docs":
                return self._send(200, {"documents": store.list_docs(), "remote": remote, "voice_previews": voice,
                                        "workspaces": store.list_workspaces(), "answers": bool(answers)})
            if m := re.fullmatch(DOC + r"(?:\?version=([1-9][0-9]{0,8}))?", self.path):
                doc = store.get(m[1], int(m[2]) if m[2] else None)
                doc["frame"] = frame(doc.pop("html"), doc.get("files", []), private=remote)
                return self._send(200, doc)
            if m := re.fullmatch(DOC + r"/pdf/([1-9][0-9]{0,8})/content", self.path):
                ranges = h.get_all("Range", [])
                if len(ranges) != 1 or "If-Range" in h:
                    return self._error(400, "需要单个明确的 PDF 字节范围")
                match = re.fullmatch(r"bytes=([0-9]{1,9})-([0-9]{1,9})", ranges[0])
                if match is None:
                    return self._error(400, "无效的 PDF 字节范围")
                start, end = map(int, match.groups())
                size, digest, data = store.pdf_range(m[1], int(m[2]), start, end)
                headers = [("Accept-Ranges", "bytes"), ("ETag", '"' + digest + '"')]
                if data is None:
                    headers.append(("Content-Range", f"bytes */{size}"))
                    return self._send(416, {"error": "PDF 字节范围超出限制"}, headers=headers)
                headers.append(("Content-Range", f"bytes {start}-{start+len(data)-1}/{size}"))
                return self._send(206, data, "application/octet-stream", headers=headers)
            if m := re.fullmatch(DOC + r"/pdf/([1-9][0-9]{0,8})/([0-9]{1,3})", self.path):
                return self._send(200, store.pdf_part(m[1], int(m[2]), int(m[3])), "application/octet-stream")
            if m := re.fullmatch(DOC + r"/files/([1-9][0-9]{0,8})/([a-f0-9]{64})", self.path):
                content = store.resource(m[1], int(m[2]), m[3])
                return self._send(200, content, "application/octet-stream", "attachment")
            if m := re.fullmatch(r"/api/audio/([a-f0-9]{32})", self.path):
                mime, content = store.audio(m[1])
                return self._send(200, content, mime)
            return self._error(404, "未找到")
        m = re.fullmatch(DOC + r"/(comments|edit|replies|tag|status|move|answer|delete)", self.path)
        if upload := re.fullmatch(r"/api/pdf/([a-f0-9]{32})/([0-9]{1,3})", self.path):
            if (h.get_content_type() != "application/octet-stream" or "Transfer-Encoding" in h
                    or len(h.get_all("Content-Length", [])) != 1):
                raise ValueError
            size = int(h["Content-Length"])
            if not 0 < size <= PDF_CHUNK:
                return self._error(413, "PDF chunk too large")
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError
            store.put_pdf(upload[1], int(upload[2]), data)
            return self._send(200, {"ok": True})
        agent = remote and re.fullmatch(r"/api/agent/([a-z_]{1,48})", self.path)
        if not m and not agent and self.path not in ("/api/workspaces/create","/api/workspaces/rename","/api/pdf/start","/api/pdf/finish"):
            return self._error(404, "未找到")
        if agent and h.get_all("X-ReviewHub-Agent") != ["1"]:
            return self._error(403, "需要 ReviewHub 客户端")
        if (h.get_content_type() != "application/json" or "Transfer-Encoding" in h
                or len(h.get_all("Content-Length", [])) != 1):
            return self._error(400, "需要 JSON 请求和明确的长度")
        length = int(h["Content-Length"])
        if not 0 < length <= request_limit(self.path):
            return self._error(413, "请求过大")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        if self.path == "/api/pdf/start":
            return self._send(200, store.start_pdf(**data))
        if self.path == "/api/pdf/finish":
            return self._send(200, store.finish_pdf(**data))
        if agent:
            return self._send(200, agent_api.run(store, agent[1], data, origin))
        if self.path == "/api/workspaces/create":
            if set(data) not in ({"name"}, {"workspace", "name"}):
                raise ValueError
            return self._send(200, agent_api.new_workspace(store, **data))
        if self.path == "/api/workspaces/rename":
            if set(data) != {"workspace", "name"}:
                raise ValueError
            return self._send(200, store.rename_workspace(**data))
        if m[2] == "answer":
            if not answers:
                return self._error(404, "未启用回答服务")
            if set(data) != {"workspace", "comment_id", "version", "request_id"}:
                raise ValueError
            try:
                return self._send(200, answers.submit(m[1], **data))
            except Conflict:
                return self._error(409, "请检查提问是否仍开放、已有回答或队列已满。")
        if m[2] == "move":
            if set(data) != {"workspace", "from_workspace"}:
                raise ValueError
            return self._send(200, store.move_document(m[1], **data))
        if type(data.get("version")) is not int:
            raise ValueError
        doc, version = m[1], data["version"]
        if m[2] == "delete":
            if set(data) - {"expected_edit"} != {"version", "comment_id", "expected_last_reply"}:
                raise ValueError
            result = store.delete_comment(doc, **data)
        elif m[2] == "tag":
            result = store.set_tag(doc, version, data.get("comment_id"), data.get("tag"))
        elif m[2] == "status":
            result = store.status(doc, version, data.get("comment_id"), data.get("status"))
        else:
            rid = data.get("request_id")
            if not isinstance(rid, str) or not rid:
                raise ValueError
            if m[2] in ("comments", "edit"):
                recordings = data.get("recordings", [])
                if not isinstance(recordings, list) or len(recordings) > MAX_CLIPS:
                    raise ValueError
                clips = [_decode_audio(a) for a in recordings]
                if m[2] == "edit":
                    if set(data) != {"version", "comment_id", "request_id", "body",
                                     "expected_edit", "remove", "recordings"}:
                        raise ValueError
                    result = store.edit_comment(doc, **{**data, "recordings": clips})
                else:
                    if data.get("audio") is not None:
                        if "recordings" in data:
                            raise ValueError
                        clips = [_decode_audio(data["audio"])]
                    result = store.comment(doc, version, data.get("anchor", {}), data.get("body", ""),
                                           data.get("tag"), recordings=clips, request_id=rid)
            else:
                result = store.reply(doc, version, data.get("comment_id"), data.get("body"),
                                     author="user", request_id=rid)
        self._send(200, result)


def controller(server, stop):
    def handle(command):
        if command == "open":
            return server.origin + "/#token=" + server.sessions.issue(server.origin)
        if command == "status":
            return server.origin + "/"
        if command == "revoke":
            server.sessions.revoke_all()
            return "已撤销此入口的全部会话与激活码"
        if command == "stop":
            server.sessions.revoke_all()
            threading.Thread(target=stop, daemon=True).start()
            return "正在关闭此入口"
        raise ValueError("未知命令")
    return handle


def show(url, *, launch):
    if launch:
        import webbrowser
        if webbrowser.open(url):
            return
    print(url, flush=True)


def run(store, port, *, launch=False, quiet=False):
    if launch:
        try:
            url = control.request(store.path.parent, "local", "open")
        except (FileNotFoundError, ConnectionRefusedError):
            pass
        else:
            return show(url, launch=True)
    with Hub(store, port) as server:
        handle = controller(server, server.shutdown)
        with control.listen(store.path.parent, "local", handle):
            print("仅本机。激活链接 10 分钟内可用一次，请勿转发。按 Ctrl+C 停止。", flush=True)
            if not quiet:
                show(handle("open"), launch=launch)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
