"""Private single-owner review hub. All network exposure is deliberately loopback."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

from .store import Store, Conflict


def read_html(path):
    if path == Path("-"):
        data = sys.stdin.buffer.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise ValueError("HTML 文件超过 10 MiB")
        return data.decode("utf-8-sig")
    with path.open('rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("需要普通 HTML 文件")
        data = f.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("HTML 文件超过 10 MiB")
    return data.decode("utf-8-sig")


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(prog="python3 -m reviewhub")
    p.add_argument("--data", type=Path, default=(Path.home() / "Library/Application Support/ReviewHub" if sys.platform=="darwin" else Path.home()/".local/share/ReviewHub"))
    subs = p.add_subparsers(dest="action", required=True)
    pub = subs.add_parser("publish", help="发布单个 UTF-8 HTML 文件")
    pub.add_argument("doc_id")
    pub.add_argument("file", type=Path)
    pub.add_argument("--title", required=True)
    pub.add_argument("--base", type=int, default=0)
    subs.add_parser("list")
    subs.add_parser("demo")
    start = subs.add_parser("start", help="首次初始化示例，启动并打开本机浏览器")
    start.add_argument("--port", type=int, default=8876)
    serv = subs.add_parser("serve")
    serv.add_argument("--port", type=int, default=8876)
    serv.add_argument("--seed", action="store_true")
    serv.add_argument("--quiet", action="store_true")
    mcp = subs.add_parser("mcp")
    mcp.add_argument("doc_id")
    mcp.add_argument("--allow-publish", action="store_true")
    sub = subs.add_parser("backup", help="在线一致性备份，包含所有录音")
    sub.add_argument("file", type=Path)
    packet = subs.add_parser("packet", help="导出单条批注的离线音频请求模板，不发送")
    packet.add_argument("doc_id")
    packet.add_argument("version", type=int)
    packet.add_argument("comment_id")
    packet.add_argument("provider", choices=["codex", "agy"])
    packet.add_argument("file", type=Path)
    packet.add_argument("--convert", action="store_true", help="仅对自己可信的录音使用本机 FFmpeg 生成 WAV 副本")
    ask = subs.add_parser("ask", help="经本机明确授权，发送选定的单条批注给模型")
    ask.add_argument("doc_id")
    ask.add_argument("version", type=int)
    ask.add_argument("comment_id")
    ask.add_argument("provider", choices=["codex", "agy"])
    ask.add_argument("--send", action="store_true", required=True)
    ask.add_argument("--convert", action="store_true")
    ask.add_argument("--post", action="store_true")
    ask.add_argument("--timeout", type=int, default=180)
    manage = subs.add_parser("device", help="向本机服务申请激活链接或撤销会话")
    manage.add_argument("command", choices=["open","link","status","stop","revoke"])
    manage.add_argument("--private", action="store_true")
    subs.add_parser("private", help="开启独立的 Tailscale 私网入口")
    ask.add_argument("--ssh-host", action="store_true", help="通过 SSH 获取 审阅服务器 上选定的批注，模型在本机运行")
    subs.add_parser("wire", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.action == "ask" and args.ssh_host:
        from .sshstore import SSHStore
        from .dispatch import dispatch
        remote = SSHStore(args.doc_id, args.version, args.comment_id)
        result = dispatch(remote, args.doc_id, args.version, args.comment_id, args.provider,
                          convert=args.convert, post=args.post, timeout=args.timeout)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    data = args.data.expanduser()
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    if data.is_symlink() or data.stat().st_uid != os.getuid() or data.stat().st_mode & 0o077:
        p.error("请使用只属于当前用户、权限 0700 的独立数据目录")
    if args.action == "device":
        from .control import request
        from .server import show
        mode = "private" if args.private else "local"
        if args.private and args.command == "revoke":
            p.error("私网没有网页会话。请在 Tailscale 管理端移除对应设备，或停止私网服务。")
        cmd = "open" if args.command == "link" else args.command
        try:
            result = request(data, mode, cmd)
        except OSError:
            sys.exit("未连接到服务。请先启动对应入口。")
        if args.command == "open":
            return show(result, launch=True)
        print(result)
        return
    db = data / "hub.sqlite3"
    if db.is_symlink():
        p.error("不允许数据库符号链接")
    store = Store(db)
    if args.action == "wire":
        from .sshstore import wire
        return wire(store)
    if args.action == "private":
        from .private import run_private
        return run_private(store)
    if args.action == "start" or args.action == "serve" and args.seed:
        from .server import run
        if not store.list_docs():
            examples = Path(__file__).resolve().parents[1] / "examples"
            store.publish("architecture", "把审阅留在自己的服务器上", read_html(examples / "architecture.html"), 0)
            store.publish("first-review", "一次批注如何回到 Agent", read_html(examples / "review.html"), 0)
        if args.action == "start":
            return run(store, args.port, launch=True)
    if args.action == "serve":
        from .server import run
        return run(store, args.port, quiet=args.quiet)
    if args.action == "mcp":
        from .mcp import serve
        return serve(store, args.doc_id, args.allow_publish)
    if args.action == "ask":
        from .dispatch import dispatch
        result = dispatch(store, args.doc_id, args.version, args.comment_id, args.provider,
                          convert=args.convert, post=args.post, timeout=args.timeout)
    elif args.action == "packet":
        from .native import build_packet
        obj = build_packet(store, args.doc_id, args.version, args.comment_id, args.provider, convert=args.convert)
        with args.file.open("x", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        result = {"private_packet": str(args.file), "sent": False}
    elif args.action == "backup":
        import sqlite3
        from contextlib import closing
        with args.file.open("xb"):
            pass
        with closing(sqlite3.connect(db)) as src, closing(sqlite3.connect(args.file)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("备份未通过检查")
        result = {"backup": str(args.file)}
    elif args.action == "demo":
        path = Path(__file__).resolve().parents[1] / "examples" / "review.html"
        result = store.publish("first-review", "一次批注如何回到 Agent", read_html(path), 0)
    elif args.action == "publish":
        from .resources import collect
        html = read_html(args.file)
        files = {}
        if args.file != Path("-"):
            for name, digest, data in collect(args.file.parent, html):
                store.stage(digest, data)
                files[name] = digest
        result = store.publish(args.doc_id, args.title, html, args.base, files=files)
    else:
        result = store.list_docs()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (Conflict, ValueError, OSError, KeyError) as exc:
        sys.exit(f"ReviewHub: {exc}")
