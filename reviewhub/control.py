"""Owner-only, process-local control channel. No credentials are written to disk."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import socket
import stat
import threading
import time
from typing import Callable


_COMMANDS = ("open", "status", "revoke", "stop")
_MAX_REPLY = 4096


def _path(data_dir, name):
    if name not in ("local", "private"):
        raise ValueError("invalid control mode")
    root = Path(data_dir).absolute()
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise PermissionError("控制目录必须属于当前用户且权限为 0700")
    return root / (name + ".sock")


def _socket_info(path):
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("控制路径已被占用")
    return info


def _unlink_same(path, info):
    try:
        if os.path.samestat(info, path.lstat()):
            path.unlink()
    except FileNotFoundError:
        pass


def _clear_stale(path):
    try:
        info = _socket_info(path)
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(0.4)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            _unlink_same(path, info)
            return
        raise OSError("控制服务已启动")


def _read(conn, limit, seconds):
    # Exactly one frame per connection, terminated by a write-side shutdown.
    deadline = time.monotonic() + seconds
    buf = bytearray()
    while len(buf) <= limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        conn.settimeout(remaining)
        part = conn.recv(limit + 1 - len(buf))
        if not part:
            return bytes(buf)
        buf.extend(part)
    raise ValueError("control message too long")


def _serve(listener, done, handler):
    while not done.is_set():
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        except OSError:
            return
        with conn:
            try:
                cmd = _read(conn, 8, 0.5).decode("ascii")
                if done.is_set() or cmd not in _COMMANDS:
                    continue
                payload = handler(cmd).encode("utf-8")
                if len(payload) > _MAX_REPLY:
                    continue
                conn.settimeout(0.5)
                conn.sendall(b"+" + payload)
            except Exception:
                # Close without a success marker. Never echo callback errors or links.
                continue


@contextmanager
def listen(data_dir: Path, name: str, handler: Callable[[str], str]):
    path = _path(data_dir, name)
    # Keep this empty lock file across runs: unlinking a locked inode can
    # allow another starter to acquire a different lock at the same path.
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path.with_suffix(".lock"), flags, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise PermissionError("不安全的控制锁文件")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError("控制服务已启动") from None
        _clear_stale(path)
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(path))
            info = _socket_info(path)
            try:
                path.chmod(0o600)
                listener.listen(8)
                listener.settimeout(0.1)
                done = threading.Event()
                thread = threading.Thread(target=_serve, args=(listener, done, handler), daemon=True)
                thread.start()
                try:
                    yield
                finally:
                    done.set()
                    thread.join(timeout=3)
            finally:
                _unlink_same(path, info)
    finally:
        os.close(fd)


def request(data_dir: Path, name: str, command: str) -> str:
    if command not in _COMMANDS:
        raise ValueError("invalid control command")
    path = _path(data_dir, name)
    if stat.S_IMODE(_socket_info(path).st_mode) != 0o600:
        raise PermissionError("控制套接字权限异常")
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(1)
        conn.connect(str(path))
        conn.sendall(command.encode("ascii"))
        conn.shutdown(socket.SHUT_WR)
        reply = _read(conn, _MAX_REPLY + 1, 3)
    if not reply.startswith(b"+"):
        raise OSError("控制服务未确认操作")
    return reply[1:].decode("utf-8")
