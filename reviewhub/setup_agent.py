"""Install the running ReviewHub zipapp and register local stdio clients."""
import hashlib
import re
from .client import ORIGIN
from contextlib import suppress
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

_CONFIG = {"codex": ".codex/config.toml", "agy": ".gemini/config/mcp_config.json"}
_SKILL = ("SKILL.md", "agents/openai.yaml")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"拒绝覆盖链接或非普通文件：{path}")
    return path.read_bytes() if path.exists() else None


def _write(path, data):
    """Private files, atomic replacement. mkstemp uses mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate configuration key")
    return result


def _parse(client, raw):
    """Separate the target entry to detect unrelated edits by a CLI."""
    try:
        if client == "codex":
            config = tomllib.loads(raw.decode())
            key = "mcp_servers"
        else:
            config = json.loads(raw, object_pairs_hook=_unique) if raw.strip() else {}
            key = "mcpServers"
        servers = config.setdefault(key, {})
        if not isinstance(servers, dict):
            raise ValueError
        if "reviewhub" in servers and not isinstance(servers["reviewhub"], dict):
            raise ValueError
        return config, servers.pop("reviewhub", None)
    except (AttributeError, ValueError, RecursionError):
        raise ValueError(f"{client} 配置无效，未修改原文件") from None


def _fingerprint(entry):
    return _digest(json.dumps(entry, sort_keys=True, default=str).encode())


def _register(client, binary, original, command, receipt):
    before, old = _parse(client, original)
    if old is not None:
        if receipt.get(client) != _fingerprint(old):
            raise ValueError(f"{client} 已有同名 reviewhub 配置或注册项已被修改，未覆盖")
        if old.get("command") == command[0] and old.get("args") == command[1:]:
            return original
    # Let each vendor's CLI write a private copy. Never relay its logs, which
    # could contain configuration values or environment secrets.
    with tempfile.TemporaryDirectory(prefix="reviewhub-install-") as tmp:
        home = Path(tmp).resolve()
        staged = home / _CONFIG[client]
        if client == "agy" and not original.strip():
            original = b'{"mcpServers":{}}\n'
        _write(staged, original)
        env = {"HOME": str(home), "CODEX_HOME": str(home / ".codex"),
               "PATH": os.environ.get("PATH", os.defpath), "TMPDIR": str(home)}
        try:
            subprocess.run([binary, "mcp", "add", "reviewhub", "--", *command], env=env,
                           cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise ValueError(f"{client} MCP 注册失败，请检查客户端版本") from None
        result = _read(staged)
        after, new = _parse(client, result or b"")
        if (before != after or new is None or new.get("command") != command[0]
                or new.get("args") != command[1:]):
            raise ValueError(f"{client} 注册结果不符或影响其他配置，未修改原文件")
        receipt[client] = _fingerprint(new)
        return result


def install(target="auto", read_only=False):
    """Install for the current macOS or Linux account. No elevated privileges."""
    if sys.platform not in ("darwin", "linux") or target not in ("auto", "both", "skill", *_CONFIG):
        raise ValueError("仅支持 macOS/Linux 和 auto、both、skill、codex、agy")
    clients = {}
    for name in _CONFIG:
        if target in ("auto", "both", name):
            binary = shutil.which(name)
            if binary:
                clients[name] = os.path.abspath(binary)
            elif target != "auto":
                raise ValueError(f"未找到 {name} 可执行文件")
    home = Path.home().resolve()
    root = home / ".local/share/reviewhub-agent"
    app = root / "reviewhub.pyz"
    receipt_file = root / "install.json"
    skill = home / ".agents/skills/reviewhub"
    agy_skill = home / ".gemini/config/skills/reviewhub"
    files = {app: Path(sys.argv[0]).read_bytes()}
    try:
        with zipfile.ZipFile(io.BytesIO(files[app])) as package:
            for member in _SKILL:
                files[skill / member] = package.read("skill/" + member)
    except (zipfile.BadZipFile, KeyError):
        raise ValueError("请从含完整技能文件的 reviewhub.pyz 运行安装") from None

    old_receipt = _read(receipt_file)
    receipt = json.loads(old_receipt or b"{}")
    if not isinstance(receipt, dict):
        raise ValueError("安装记录无效")
    previous_origin = receipt.get("origin")
    if old_receipt and not previous_origin:
        # Upgrade a known pre-receipt-format installation without ever using
        # its contents as code. Keep bindings specific to a single host.
        legacy = _read(app)
        if not legacy or _digest(legacy) != receipt.get(str(app.relative_to(home))):
            raise ValueError("无法验证已有安装")
        with zipfile.ZipFile(io.BytesIO(legacy)) as old_app:
            match = re.search(rb"^HOST = '([a-z0-9.-]+)'$", old_app.read("reviewhub/client.py"), re.M)
            if not match:
                raise ValueError("无法验证原有服务地址")
            previous_origin = "https://" + match[1].decode("ascii")
    if previous_origin and previous_origin != ORIGIN:
        raise ValueError("已有不同的审阅服务器，已阻止跨库更新")
    receipt["origin"] = ORIGIN
    link = "agy" in clients and not agy_skill.is_symlink()
    if "agy" in clients and (agy_skill.exists() or agy_skill.is_symlink()):
        if not agy_skill.is_symlink() or agy_skill.resolve() != skill.resolve():
            raise ValueError("agy 已有同名 reviewhub 技能，未覆盖")
    if skill.is_symlink() or (skill.exists() and not old_receipt and any(skill.iterdir())):
        raise ValueError("已有同名 reviewhub 技能，未覆盖")
    previous = {receipt_file: old_receipt}
    for path, data in files.items():
        old = previous[path] = _read(path)
        key = str(path.relative_to(home))
        if old is not None and old != data and receipt.get(key) != _digest(old):
            raise ValueError(f"现有文件不属于本安装或已被修改，未覆盖：{path.name}")
        receipt[key] = _digest(data)

    command = [os.path.abspath(sys.executable), "-I", str(app), "mcp"]
    # A regular upgrade must never escalate a previously read-only MCP.
    for client in clients:
        config = home / _CONFIG[client]
        if client == "codex" and os.environ.get("CODEX_HOME"):
            config = Path(os.environ["CODEX_HOME"]).expanduser().absolute() / "config.toml"
        _, current = _parse(client, _read(config) or b"")
        if current and "--read-only" in (current.get("args") or []):
            read_only = True
    if read_only:
        command.append("--read-only")
    configs = []
    for client, binary in clients.items():
        path = home / _CONFIG[client]
        if client == "codex" and os.environ.get("CODEX_HOME"):
            path = Path(os.environ["CODEX_HOME"]).expanduser().absolute() / "config.toml"
        configs.append(path)
        old = previous[path] = _read(path)
        files[path] = _register(client, binary, old or b"", command, receipt)
    files[receipt_file] = json.dumps(receipt, sort_keys=True).encode()

    backups = []
    changed = []
    new_dirs = [p for p in (skill / "agents", skill) if not p.exists()]
    try:
        for path, data in files.items():
            old = previous[path]
            if _read(path) != old:
                raise ValueError("安装期间文件发生变化，请检查后再试")
            if old == data:
                continue
            if path in configs and old is not None:
                backup = Path(tempfile.mkdtemp(prefix="backup-", dir=root)) / path.name
                _write(backup, old)
                backups.append(str(backup))
            _write(path, data)
            changed.append(path)
        if link:
            agy_skill.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            agy_skill.symlink_to(skill, target_is_directory=True)
    except (ValueError, OSError):
        for path in reversed(changed):
            if _read(path) == files[path]:
                if previous[path] is None:
                    path.unlink()
                else:
                    _write(path, previous[path])
        for directory in new_dirs:
            with suppress(OSError):
                directory.rmdir()  # Only our empty directories, never their contents.
        raise
    return {"app": str(app), "skill": str(skill), "registered": list(clients),
            "command": command, "read_only": read_only, "backups": backups}
