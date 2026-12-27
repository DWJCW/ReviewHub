"""Check or install the ReviewHub tailnet exceptions in macOS Clash Verge Rev."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

SUPPORT = Path.home() / "Library/Application Support"
VERGE = SUPPORT / "io.github.clash-verge-rev.clash-verge-rev"
CLI = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
DEFAULT = """// Define main function (script entry)

function main(config, profileName) {
  return config;
}"""


def render(status, script, settings):
    suffix = status.get("MagicDNSSuffix", "").lower()
    if (status.get("BackendState") != "Running" or
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net", suffix)):
        raise ValueError("Connect Tailscale with MagicDNS first")
    peers = [p.get("DNSName", "").rstrip(".").lower() for p in status.get("Peer", {}).values()]
    host = "reviewhub." + suffix
    if host not in peers:
        raise ValueError("No reviewhub device in the active tailnet")
    template = Path(__file__).with_name("clash-verge.js").read_text(encoding="utf-8")
    desired = template.replace("@TAILNET@", suffix)
    if script.strip() not in (DEFAULT, desired.strip()):
        raise ValueError("Custom global script detected. Merge the template manually")
    # Only touch a known top-level scalar. Leave custom bypass lists and YAML intact.
    bypass = f"system_proxy_bypass: '*.{suffix},{host}'"
    lines = settings.splitlines()
    current = [line for line in lines if line.startswith("system_proxy_bypass:")]
    if current not in (["system_proxy_bypass: null"], [bypass]) or "use_default_bypass: true" not in lines:
        raise ValueError("Custom bypass settings detected. Preserve them and add the tailnet manually")
    return desired, re.sub("^" + re.escape(current[0]) + "$", bypass, settings, flags=re.MULTILINE)


def install(root, status, apply=False):
    paths = (root / "profiles/Script.js", root / "verge.yaml")
    if any(path.is_symlink() or not path.is_file() for path in paths):
        raise ValueError("Expected regular Clash Verge configuration files")
    old = tuple(path.read_text(encoding="utf-8") for path in paths)
    new = render(status, *old)
    if old == new:
        print("Clash Verge tailnet settings match")
        return
    if not apply:
        print("Changes needed. Quit Clash Verge and rerun with --apply")
        return
    if subprocess.run(["pgrep", "-x", "clash-verge"], stdout=subprocess.DEVNULL).returncode != 1:
        raise ValueError("Quit Clash Verge before applying changes")
    backup = Path(tempfile.mkdtemp(prefix="reviewhub-backup-", dir=root))
    print("Local backup:", backup)
    for path, content in zip(paths, old):
        (backup / path.name).write_text(content, encoding="utf-8")
    for path, content in zip(paths, new):
        staged = backup / (path.name + ".new")
        staged.write_text(content, encoding="utf-8")
        staged.replace(path)
    print("Start Clash Verge and verify the system proxy exceptions")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        raw = subprocess.check_output([CLI, "status", "--json"], timeout=10)
        install(VERGE, json.loads(raw), args.apply)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.error(str(error))
