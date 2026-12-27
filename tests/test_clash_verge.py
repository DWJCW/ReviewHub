import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deploy import clash_verge as verge


STATUS = {"BackendState": "Running", "MagicDNSSuffix": "demo.ts.net",
          "Peer": {"id": {"DNSName": "reviewhub.demo.ts.net."}}}
SETTINGS = "use_default_bypass: true\nsystem_proxy_bypass: null\nother: unchanged\n"


class ClashVergeTests(unittest.TestCase):
    def test_preserves_customizations_and_rejects_unknown_tailnets(self):
        for script, settings, status in [
                ("custom()", SETTINGS, STATUS),
                (verge.DEFAULT, SETTINGS.replace("null", "custom"), STATUS),
                (verge.DEFAULT, SETTINGS, dict(STATUS, Peer={})),
                (verge.DEFAULT, SETTINGS, dict(STATUS, MagicDNSSuffix="*.ts.net")),
                (verge.DEFAULT, SETTINGS, dict(STATUS, BackendState="Stopped"))]:
            with self.assertRaises(ValueError):
                verge.render(status, script, settings)

    @patch("builtins.print")
    @patch("subprocess.run")
    def test_check_apply_and_repeat(self, run, output):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "profiles").mkdir()
            script = root / "profiles/Script.js"
            script.write_text(verge.DEFAULT)
            settings = root / "verge.yaml"
            settings.write_text(SETTINGS)
            verge.install(root, STATUS)
            self.assertEqual(settings.read_text(), SETTINGS)
            run.return_value.returncode = 0
            with self.assertRaises(ValueError):
                verge.install(root, STATUS, apply=True)
            run.return_value.returncode = 1
            for _ in range(2):
                verge.install(root, STATUS, apply=True)
            backup, = root.glob("reviewhub-backup-*")
            self.assertEqual((backup / "Script.js").read_text(), verge.DEFAULT)
            self.assertEqual((backup / "verge.yaml").read_text(), SETTINGS)
            self.assertIn("*.demo.ts.net,reviewhub.demo.ts.net", settings.read_text())
            self.assertIn("other: unchanged", settings.read_text())

    @unittest.skipUnless(shutil.which("node"), "Requires Node")
    def test_new_subscriptions_keep_rules_and_dns(self):
        script, _ = verge.render(STATUS, verge.DEFAULT, SETTINGS)
        program = script + """
const config = { rules: ['MATCH,Proxy'], dns: {
  'fake-ip-filter': ['+.example.org'], 'nameserver-policy': {'+.example.org':'system'}
}};
console.log(JSON.stringify(main(main(config))));
"""
        result = json.loads(subprocess.check_output(["node", "-e", program]))
        self.assertEqual(result["rules"], ["DOMAIN-SUFFIX,demo.ts.net,DIRECT", "MATCH,Proxy"])
        self.assertEqual(result["dns"]["fake-ip-filter"], ["+.demo.ts.net", "+.example.org"])
        self.assertEqual(result["dns"]["nameserver-policy"],
                         {"+.example.org": "system", "+.demo.ts.net": "system"})
