"""Installer tests use only a temporary home and fake client executables."""
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

from reviewhub.setup_agent import install


_FAKE = r'''
from pathlib import Path
import sys, json
assert sys.argv[1:5] == ["mcp", "add", "reviewhub", "--"]
command, *args = sys.argv[5:]
assert Path(command).is_absolute() and args[0]=="-I" and Path(args[1]).is_absolute()
assert Path.cwd() == Path.home()
if Path(sys.argv[0]).name == "codex":
    path = Path.home() / ".codex/config.toml"
    text = path.read_text().partition("[mcp_servers.reviewhub]")[0].rstrip()
    path.write_text(text + "\n[mcp_servers.reviewhub]\ncommand = " + json.dumps(command)
                    + "\nargs = " + json.dumps(args) + "\n")
else:
    path = Path.home() / ".gemini/config/mcp_config.json"
    data = json.loads(path.read_bytes())
    data["mcpServers"]["reviewhub"] = dict(command=command, args=args, disabled=False)
    path.write_text(json.dumps(data))
'''


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "Test Home"
        self.bin = self.home / "bin"
        self.bin.mkdir(parents=True)
        self.package = self.home / "installer.pyz"
        self.make_app("v1")
        self.codex = self.home / ".codex/config.toml"
        self.agy = self.home / ".gemini/config/mcp_config.json"
        self.codex.parent.mkdir()
        self.agy.parent.mkdir(parents=True)
        self.codex.write_text('[mcp_servers.other]\ncommand = "existing"\n[secrets]\nkey="private-value"\n')
        self.agy.write_bytes(b"")
        self.enterContext(patch.dict(os.environ, {"HOME":str(self.home), "PATH":str(self.bin)}, clear=True))
        self.enterContext(patch.object(sys, "argv", [str(self.package)]))

    def make_app(self, version):
        with zipfile.ZipFile(self.package, "w") as package:
            package.writestr("__main__.py", "pass")
            package.writestr("skill/SKILL.md", version)
            package.writestr("skill/agents/openai.yaml", "interface: {}")
            package.writestr("../../should-not-extract", "no")

    def binary(self, name, body=_FAKE):
        path = self.bin / name
        path.write_text("#!" + sys.executable + " -B\n" + body)
        path.chmod(0o700)

    def test_auto_upgrade_and_backups(self):
        self.binary("codex")
        self.binary("agy")
        old = self.codex.read_bytes()
        report = install()
        self.assertNotIn("private-value", json.dumps(report))
        self.assertEqual(report["registered"], ["codex", "agy"])
        app = self.home / ".local/share/reviewhub-agent/reviewhub.pyz"
        skill = self.home / ".agents/skills/reviewhub"
        self.assertEqual(app.read_bytes(), self.package.read_bytes())
        self.assertEqual((skill / "SKILL.md").read_text(), "v1")
        self.assertTrue((skill / "agents/openai.yaml").is_file())
        self.assertEqual((self.home / ".gemini/config/skills/reviewhub").resolve(), skill)
        self.assertEqual([Path(f).read_bytes() for f in report["backups"]], [old, b""])
        for backup in report["backups"]:
            self.assertEqual(Path(backup).stat().st_mode & 0o777, 0o600)
        self.assertEqual(install("both")["backups"], [])
        self.make_app("v2")
        result = install("both", read_only=True)
        self.assertEqual((skill / "SKILL.md").read_text(), "v2")
        self.assertEqual(app.read_bytes(), self.package.read_bytes())
        codex = tomllib.loads(self.codex.read_text())["mcp_servers"]
        agy = json.loads(self.agy.read_bytes())["mcpServers"]
        self.assertEqual(codex["other"]["command"], "existing")
        for config in (codex, agy):
            entry = config["reviewhub"]
            self.assertEqual([entry["command"], *entry["args"]], result["command"])
            self.assertEqual(entry["args"], ["-I", str(app), "mcp", "--read-only"])

    def test_auto_no_cli_and_explicit_targets(self):
        self.assertEqual(install()["registered"], [])
        with self.assertRaises(ValueError):
            install("both")
        self.binary("agy")
        self.assertEqual(install("skill")["registered"], [])
        self.assertEqual(install()["registered"], ["agy"])
        self.assertEqual(self.agy.stat().st_mode & 0o777, 0o600)

    def test_preserve_conflicts_and_user_edits(self):
        self.binary("codex")
        self.binary("agy")
        self.agy.write_text('{"mcpServers":{"reviewhub":{"command":"foreign"}}}')
        old = self.codex.read_bytes()
        with self.assertRaises(ValueError):
            install()
        self.assertEqual(self.codex.read_bytes(), old)
        self.assertIn("foreign", self.agy.read_text())
        report = install("codex")
        self.assertEqual(report["registered"], ["codex"])
        customized = Path(report["skill"]) / "SKILL.md"
        customized.write_text("mine")
        with self.assertRaises(ValueError):
            install("codex")
        self.assertEqual(customized.read_text(), "mine")

    def test_cli_failure_or_removal_of_other_entries_is_rejected(self):
        old = self.codex.read_bytes()
        for body in ("raise SystemExit(3)", _FAKE.replace("text +", "'' +")):
            self.binary("codex", body)
            with self.assertRaises(ValueError):
                install("codex")
            self.assertEqual(self.codex.read_bytes(), old)
            self.assertFalse((self.home / ".local/share/reviewhub-agent/reviewhub.pyz").exists())

    def test_rollback_when_last_config_cannot_be_installed(self):
        from reviewhub.setup_agent import _write

        def fail_last(path, data):
            if path == self.agy:
                raise OSError("simulated filesystem error")
            _write(path, data)

        self.binary("codex")
        self.binary("agy")
        original = self.codex.read_bytes()
        with patch("reviewhub.setup_agent._write", side_effect=fail_last), self.assertRaises(OSError):
            install("both")
        self.assertEqual(self.codex.read_bytes(), original)
        self.assertEqual(self.agy.read_bytes(), b"")
        self.assertFalse((self.home / ".agents/skills/reviewhub/SKILL.md").exists())
        self.assertFalse((self.home / ".local/share/reviewhub-agent/reviewhub.pyz").exists())
        self.assertEqual(install("both")["registered"], ["codex", "agy"])

    def test_upgrade_preserves_read_only_and_rejects_other_origins(self):
        self.binary("codex")
        self.binary("agy")
        install(read_only=True)
        self.make_app("v2")
        self.assertTrue(install()["read_only"])
        for config in (self.agy, self.codex):
            self.assertIn("--read-only", config.read_text())
        with patch("reviewhub.setup_agent.ORIGIN", "https://another.example.ts.net"):
            with self.assertRaises(ValueError):
                install()
