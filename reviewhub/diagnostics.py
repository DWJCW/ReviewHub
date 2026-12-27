"""Bounded, owner-only diagnostics for the private gateway and its timer."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time

_DAYS = {"access": 3, "issues": 7, "network": 7}
_LIMIT = 512 * 1024
_LOCK = threading.Lock()


class Diagnostics:
    def __init__(self, data):
        self.directory = data / "diagnostics"
        self.cleaned = None
        self.failed = False

    def _clean(self, today):
        parent = self.directory.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise PermissionError
        self.directory.mkdir(mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError
        for path in self.directory.iterdir():
            match = re.fullmatch(r"(access|issues|network)-(\d{4}-\d{2}-\d{2})\.jsonl(?:\.1)?", path.name)
            if match and match[2] <= (today - timedelta(days=_DAYS[match[1]])).isoformat():
                if path.is_file() and not path.is_symlink():
                    path.unlink(missing_ok=True)
        self.cleaned = today

    def _append(self, kind, record):
        now = datetime.now(timezone.utc)
        if now.date() != self.cleaned:
            self._clean(now.date())
        path = self.directory / f"{kind}-{now.date()}.jsonl"
        line = (json.dumps({"utc": now.isoformat(timespec="milliseconds"), **record}) + "\n").encode()
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        # One writer per stream. The timer owns network, the gateway owns the rest.
        if len(line) > _LIMIT:
            raise OSError
        for _ in range(2):
            with os.fdopen(os.open(path, flags, 0o600), "ab") as out:
                info = os.fstat(out.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_uid != os.getuid() or info.st_mode & 0o077):
                    raise PermissionError
                if info.st_size + len(line) <= _LIMIT:
                    out.write(line)
                    return
            path.replace(str(path) + ".1")
        raise OSError

    def write(self, kind, **record):
        with _LOCK:
            try:
                self._append(kind, record)
                self.failed = False
            except OSError:
                if not self.failed:
                    self.failed = True
                    print("ReviewHub diagnostics unavailable", file=sys.stderr)

    def request(self, method, path, status, outcome, elapsed_ms):
        route = "home" if path == "/" else "other"
        for prefix in ("api/docs", "api/audio", "api/pdf", "api/agent", "api", "install", "pdfjs"):
            if path == "/" + prefix or path.startswith("/" + prefix + "/"):
                route = prefix
                break
        issue = status is None or outcome != "response" or status >= 400 or elapsed_ms >= 1000
        self.write("issues" if issue else "access", method=method if method in ("GET", "POST") else "other",
                   route=route, status=status, outcome=outcome, ms=elapsed_ms)


def sample():
    """Check local control planes independently, even when the web process is down."""
    from . import control, private

    log = Diagnostics(private.DATA)
    start = time.monotonic()
    try:
        gateway = control.request(private.DATA, "private", "status").startswith("https://")
    except (OSError, ValueError):
        gateway = False
    state = {"gateway": gateway, "tailscale": "unavailable", "https_route": None}
    try:
        info = private.status()
        me = info.get("Self") or {}
        state["tailscale"] = ("stopped" if info.get("BackendState") != "Running" else
                              "offline" if not me.get("Online") else
                              "warning" if info.get("Health") else "online")
        host = me.get("DNSName", "").rstrip(".").lower()
        cfg = json.loads(subprocess.check_output(private.TS + ["serve", "status", "--json"],
                                                 stderr=subprocess.DEVNULL, timeout=5)) or {}
        state["https_route"] = any(
            (entry.get("Web") or {}).get(host + ":443", {}).get("Handlers", {}).get("/", {})
            .get("Proxy", "").startswith("http://127.0.0.1:")
            for entry in (cfg.get("Foreground") or {}).values())
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError):
        pass
    log.write("network", **state, ms=round((time.monotonic() - start) * 1000))
    return int(log.failed)


if __name__ == "__main__":
    sys.exit(sample())
