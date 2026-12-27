"""Single-review SSH bridge. Parameters travel only in stdin, never as shell text."""
import asyncio
import base64
from contextlib import suppress
import json
import sys

from .store import Conflict, _audio, _doc, _text, _version


_SSH = ("ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "reviewhub-host",
        "cd ~/Documents/ReviewHub && .venv/bin/python -m reviewhub wire")
_MAX_REQUEST = 128 * 1024
_MAX_RESPONSE = 12 * 1024 * 1024
_FAILED = "审阅服务器 连接失败或响应无效。若正在回帖，请先核对远端是否已写入。"


def _encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def _handle(store, request):
    action = request["action"]
    fields = {"action", "doc_id", "version", "comment_id"}
    if action == "reply":
        fields.update(("body", "request_id"))
        if "expected_edit" in request:
            fields.add("expected_edit")
    if request.keys() != fields or action not in ("get", "reply"):
        raise ValueError
    doc_id, version, cid = request["doc_id"], request["version"], request["comment_id"]
    _version(version)
    _text(cid, "comment_id", 128)
    if action == "reply":
        key = _text(request["request_id"], "request_id", 128)
        return store.reply(doc_id, version, cid, request["body"], author="agent",
                           request_id=key, require_open=True, expected_edit=request.get("expected_edit"))
    doc = store.get(doc_id, version)
    item = next((c for c in doc["comments"] if c["id"] == cid), None)
    if item is None:
        raise KeyError
    if item["status"] != "open":
        raise Conflict
    clips = []
    for clip in item["recordings"]:
        mime, data = store.audio(clip["id"])
        clips.append({"mime": mime, "data": base64.b64encode(data).decode("ascii")})
    return {"doc_id": doc_id, "version": version, "comment_id": cid, "title": doc["title"],
            "selection": item["anchor"].get("exact", ""), "body": item["body"],
            "tag": item["tag"], "edit_id": item["edit_id"], "audio": clips[0] if clips else None,
            "additional": clips[1:]}


def wire(store):
    """Remote entry point. One bounded request until EOF, one JSON response."""
    try:
        raw = sys.stdin.buffer.read(_MAX_REQUEST + 1)
        if len(raw) > _MAX_REQUEST:
            raise ValueError
        response = _encode({"result": _handle(store, json.loads(raw.decode()))})
        if len(response) > _MAX_RESPONSE:
            raise ValueError
    except Conflict:
        response = _encode({"error": "conflict"})
    except KeyError:
        response = _encode({"error": "missing"})
    except (ValueError, TypeError, RecursionError):
        response = _encode({"error": "invalid"})
    sys.stdout.buffer.write(response)
    sys.stdout.buffer.flush()


async def _transport(raw):
    async with asyncio.timeout(40):
        child = await asyncio.create_subprocess_exec(
            *_SSH, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=_MAX_RESPONSE + 1)
        try:
            child.stdin.write(raw)
            await child.stdin.drain()
            child.stdin.close()
            try:
                await child.stdout.readexactly(_MAX_RESPONSE + 1)
            except asyncio.IncompleteReadError as exc:
                if await child.wait() == 0:
                    return exc.partial
            raise ValueError(_FAILED)
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.kill()
                await child.wait()


class SSHStore:
    """One short-lived dispatch, with one snapshot and no persistent local copy."""
    def __init__(self, doc_id, version, comment_id):
        _doc(doc_id)
        _version(version)
        _text(comment_id, "comment_id", 128)
        self._target = dict(doc_id=doc_id, version=version, comment_id=comment_id)
        self._snapshot = None
        self._attachments = {}

    def _request(self, action, **kwargs):
        raw = _encode(dict(self._target, action=action, **kwargs))
        if len(raw) > _MAX_REQUEST:
            raise ValueError("请求过长")
        try:
            response = json.loads(asyncio.run(_transport(raw)).decode())
        except (OSError, ValueError, RecursionError):
            raise ValueError(_FAILED) from None
        if isinstance(response, dict):
            if response.get("error") == "conflict":
                raise Conflict("审阅服务器 批注已解决或请求 ID 冲突")
            if response.get("error") == "missing":
                raise KeyError("审阅服务器 未找到所选批注")
            if isinstance(response.get("result"), dict):
                return response["result"]
        raise ValueError(_FAILED)

    def get(self, doc_id, version):
        _version(version)
        if doc_id != self._target["doc_id"] or version != self._target["version"]:
            raise ValueError("文档或版本不匹配")
        if self._snapshot is None:
            data = self._request("get")
            if any(data.get(k) != v for k, v in self._target.items()):
                raise ValueError(_FAILED)
            cid = self._target["comment_id"]
            item = {"id": cid, "status": "open", "audio": None,
                    "body": _text(data["body"], "body", 16000, empty=True),
                    "tag": _text(data["tag"], "tag", 32),
                    "anchor": {"exact": _text(data["selection"], "selection", 65536, empty=True)}}
            item["edit_id"] = data.get("edit_id", 0)
            item["recordings"] = []
            clips = [data["audio"], *data.get("additional", [])] if data["audio"] else []
            for i, audio in enumerate(clips):
                if not isinstance(audio, dict) or not isinstance(audio.get("data"), str):
                    raise ValueError(_FAILED)
                handle = f"{cid}-{i}"  # Private local handle, never a remote audio lookup.
                self._attachments[handle] = _audio((audio["mime"], base64.b64decode(audio["data"], validate=True)))
                item["recordings"].append({"id": handle})
            if clips:
                item["audio"] = item["recordings"][0]
            self._snapshot = dict(id=doc_id, version=version, title=_text(data["title"], "title", 160),
                                  comments=[item])
        return self._snapshot

    def audio(self, audio_id):
        if audio_id not in self._attachments:
            raise KeyError("录音与所选批注不匹配")
        return self._attachments[audio_id]

    def reply(self, doc_id, version, comment_id, body, author="agent", request_id=None, *, require_open=True, expected_edit=None):
        _version(version)
        if (self._target != dict(doc_id=doc_id, version=version, comment_id=comment_id)
                or author != "agent" or require_open is not True):
            raise ValueError("拒绝非指定批注或非 Agent 的写入")
        result = self._request("reply", body=_text(body, "body", 16000),
                               request_id=_text(request_id, "request_id", 128), expected_edit=expected_edit)
        if result.get("author") != "agent" or result.get("body") != body.strip():
            raise ValueError(_FAILED)
        return {k: result[k] for k in ("id", "author", "body", "created_at")}
