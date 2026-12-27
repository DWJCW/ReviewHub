"""Single-owner ingress for the dedicated userspace Tailscale node on Linux."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import threading
import time

from . import control
from .gateway import Gateway

ROOT = Path(__file__).resolve().parent.parent
DATA = Path.home()/".local/share/ReviewHub"
SOCKET = DATA/"tailscale/tailscaled.sock"
TS = [str(ROOT/".tailscale/tailscale"), "--socket=" + str(SOCKET)]


def identity(status):
    if status.get("BackendState") != "Running":
        raise ValueError("请在审阅服务器完成 Tailscale 登录")
    me = status.get("Self") or {}
    hostname = me.get("DNSName", "").rstrip(".").lower()
    login = (status.get("User") or {}).get(str(me.get("UserID")), {}).get("LoginName")
    if not hostname or not login or me.get("Tags") or not me.get("UserID"):
        raise ValueError("需由所有者本人登录独立的 Tailscale 节点")
    return hostname, login


def status():
    result = subprocess.run(TS + ["status", "--json"], capture_output=True, timeout=10)
    if result.returncode:
        raise ValueError("请检查审阅服务器上的 reviewhub-net 服务")
    return json.loads(result.stdout)


def daemon_process():
    """Identify our own userspace daemon from its private Unix control socket."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(2)
        conn.connect(str(SOCKET))
        cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _ = struct.unpack("3i", cred)
    proc = Path("/proc") / str(pid)
    if uid != os.getuid() or not (proc/"exe").samefile(ROOT/".tailscale/tailscaled"):
        raise ValueError("无法验证 ReviewHub 专属 Tailscale 进程")
    return proc


def owns_connection(proc, client, server):
    """Match the reverse TCP tuple to an established socket held by tailscaled.

    Serve connects to a literal IPv4 loopback address. Neither a loopback
    address alone nor a user-provided forwarding header authenticates Serve.
    Errors, including a disappearing process or socket, must fail closed.
    """
    if not client or not server or client[0] != "127.0.0.1" or server[0] != "127.0.0.1":
        return False
    ip = socket.inet_aton("127.0.0.1")
    addr = f"{struct.unpack('=I', ip)[0]:08X}:"
    src, dst = addr + f"{client[1]:04X}", addr + f"{server[1]:04X}"
    try:
        with open("/proc/net/tcp", encoding="ascii") as lines:
            for row in lines:
                cols = row.split()
                if len(cols) >= 10 and cols[1:4] == [src, dst, "01"] and cols[7] == str(os.getuid()):
                    target = "socket:[" + cols[9] + "]"
                    break
            else:
                return False
        for fd in (proc/"fd").iterdir():
            try:
                if os.readlink(fd) == target:
                    return True
            except FileNotFoundError:
                continue
    except OSError:
        return False
    return False


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _start_route(stack, port, target, hostname):
    """Foreground routes disappear with their child processes. Never reset Serve."""
    scheme = "https" if port == 443 else "http"
    child = subprocess.Popen(TS + ["serve", f"--{scheme}={port}", target],
                             stdin=subprocess.DEVNULL)
    stack.callback(_stop, child)
    for _ in range(60):
        if child.poll() is not None:
            break
        cfg = json.loads(subprocess.check_output(TS + ["serve", "status", "--json"], timeout=5)) or {}
        for fg in (cfg.get("Foreground") or {}).values():
            route = (fg.get("Web") or {}).get(f"{hostname}:{port}", {})
            proxy = route.get("Handlers", {}).get("/", {}).get("Proxy")
            if proxy == target and not fg.get("AllowFunnel") and not cfg.get("AllowFunnel"):
                return child
        time.sleep(0.2)
    raise ValueError(f"Tailscale 私网端口 {port} 未就绪")


def run_private(store):
    import uvicorn
    from .diagnostics import Diagnostics
    from .question import generate
    from .answers import Answers
    proc = daemon_process()
    with socket.socket() as sock, socket.socket() as redirect, ExitStack() as stack:
        for listener in (sock, redirect):
            listener.bind(("127.0.0.1", 0))
            listener.listen(32)
        app = Gateway(store, *identity(status()), redirect_port=redirect.getsockname()[1],
                      diagnostics=Diagnostics(store.path.parent),
                      verify_peer=lambda client, server: owns_connection(proc, client, server))
        if os.environ.get("REVIEWHUB_ANSWERS") == "1":
            app.answers = Answers(store, lambda doc, item: generate(store, doc, item))
        if os.environ.get("REVIEWHUB_PREVIEWS") == "1":
            from .previews import setup
            setup(store)
            app.voice_previews = True
        config = uvicorn.Config(app, proxy_headers=False, access_log=False, server_header=False,
                                ws="none", http="h11", lifespan="off", log_level="warning",
                                limit_concurrency=24, timeout_keep_alive=5, timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)

        def handle(command):
            if command == "stop":
                server.should_exit = True
                return "正在关闭私网入口"
            if command == "revoke":
                return "请通过 Tailscale 管理设备访问权限"
            return app.origin + "/"

        children = []
        for port, listener in ((443, sock), (80, redirect)):
            target = f"http://127.0.0.1:{listener.getsockname()[1]}"
            children.append(_start_route(stack, port, target, app.host))

        def monitor(child):
            child.wait()
            server.should_exit = True

        for child in children:
            threading.Thread(target=monitor, args=(child,), daemon=True).start()
        with control.listen(store.path.parent, "private", handle):
            server.run(sockets=[sock, redirect])
            if any(child.poll() is not None for child in children):
                raise ValueError("Tailscale Serve 已断开，请检查服务状态")
