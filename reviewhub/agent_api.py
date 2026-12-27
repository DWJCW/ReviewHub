"""Review operations for the owner-only HTTPS endpoint. No shell or model access."""
from hashlib import sha256
import json
import re

from . import mcp
from .agent_mcp import _tools

TOOLS = _tools(False)


def new_workspace(store, name, workspace=None):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError("Invalid workspace name")
    if workspace is None:
        slug = re.sub('[^a-z0-9]+', '-', name.strip().lower()).strip('-')[:30] or "ws"
        workspace = slug + "-" + sha256(name.strip().encode()).hexdigest()[:10]
    return store.create_workspace(workspace, name)


def run(store, tool, args, origin):
    files = None
    if tool == 'stage_resource':
        import base64
        if set(args) not in ({'digest'}, {'digest','content'}):
            raise ValueError
        data = base64.b64decode(args['content'], validate=True) if 'content' in args else None
        return {'present': store.stage(args['digest'], data)}
    if tool == 'publish_bundle':
        args = args.copy()
        files = args.pop('files')
        tool = 'publish_document'
    if tool not in TOOLS:
        raise KeyError("Unknown operation")
    mcp._validate(TOOLS[tool]["inputSchema"], args)
    if tool == "list_workspaces":
        return {"workspaces": store.list_workspaces()}
    if tool == "create_workspace":
        return new_workspace(store, **args)
    if tool == "move_document":
        return store.move_document(**args)
    if tool == "inbox":
        return store.inbox(**args)
    if tool == "list_documents":
        rows = store.list_docs(args.get("workspace"))
        text = args.get("query", "").casefold().strip()
        if text:
            rows = [d for d in rows if text in (d["title"]+" "+d["id"]).casefold()]
        start = args.get("offset", 0)
        page = rows[start:start+args.get("limit", 30)]
        end = start + len(page)
        for item in page:
            item["url"] = origin + "/?doc=" + item["id"]
        return {"documents": page, "total": len(rows), "next_offset": end if end < len(rows) else None}
    if tool == "publish_document":
        result = store.publish(**args, files=files)
        result["url"] = origin + "/?doc=" + result["id"]
        return result
    if tool == "reply_comment":
        if "request_id" not in args:
            digest = sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            args = {**args, "request_id": "agent-" + digest}
        return store.reply(**args, author="agent", require_open=True)
    doc_id, ws = args["doc_id"], args["workspace"]
    doc = store.get(doc_id, args.get("version"), workspace=ws)
    if tool == "pull_review":
        return doc
    if tool == "fetch_audio":
        item = next((c for c in doc["comments"] if c["id"] == args["comment_id"]), None)
        if not item or not item["audio"]:
            raise KeyError("Recording unavailable")
        aid = args.get("audio_id", item["audio"]["id"])
        clip = next((a for a in item["recordings"] if a["id"] == aid), None)
        if not clip:
            raise KeyError("Recording unavailable")
        return {"workspace": ws, "doc_id": doc_id, "version": doc["version"],
                "comment_id": item["id"], "audio_id": aid, "audio": clip}
    if tool not in ("get_document", "list_comments"):
        raise KeyError("Unknown operation")
    if args.get("open_only"):
        doc["comments"] = [c for c in doc["comments"] if c["status"] == "open"]

    class Snapshot:
        def get(self, *unused):
            return doc

    result = mcp._call(Snapshot(), doc_id, tool, args)
    result["workspace"] = ws
    result["url"] = origin + "/?doc=" + doc_id
    if tool == "get_document":
        if "pdf" in doc:
            result["pdf"] = doc["pdf"]
        result["versions"] = doc["versions"]
        result["audio_count"] = sum(len(c["recordings"]) for c in doc["comments"])
    return result
