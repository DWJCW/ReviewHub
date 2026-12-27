from pathlib import Path
import socket
import stat
import tempfile
import unittest

from reviewhub import control
from reviewhub.sessions import Sessions


class ControlTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sock = self.root / "local.sock"

    def test_activation_revoke_stop(self):
        auth = Sessions()
        origin = "http://127.0.0.1:8876"
        actions = []

        def handler(cmd):
            actions.append(cmd)
            if cmd == "open":
                return origin + "/#code=" + auth.issue("local")
            if cmd == "status":
                return origin
            if cmd == "revoke":
                auth.revoke_all()
            return "成功"

        def call(cmd):
            return control.request(self.root, "local", cmd)

        with control.listen(self.root, "local", handler):
            self.assertEqual(stat.S_IMODE(self.sock.stat().st_mode), 0o600)
            self.assertEqual(call("status"), origin)
            first, second = call("open"), call("open")
            self.assertNotEqual(first, second)
            code = first.split("#code=")[1]
            session = auth.redeem("local", code)
            self.assertTrue(auth.check("local", session))
            self.assertIsNone(auth.redeem("local", code))
            self.assertEqual(call("revoke"), "成功")
            self.assertFalse(auth.check("local", session))
            self.assertIsNone(auth.redeem("local", second.split("#code=")[1]))
            self.assertEqual(call("stop"), "成功")
        self.assertEqual(actions, ["status", "open", "open", "revoke", "stop"])
        self.assertFalse(self.sock.exists())
        with self.assertRaises(FileNotFoundError):
            call("status")

    def test_duplicate_and_independent_modes(self):
        with control.listen(self.root, "local", lambda cmd: "first"):
            with self.assertRaises(OSError), control.listen(self.root, "local", str):
                self.fail()
            with control.listen(self.root, "private", lambda cmd: "other"):
                self.assertEqual(control.request(self.root, "private", "status"), "other")
                self.assertEqual(control.request(self.root, "local", "status"), "first")

    def test_stale_and_live_socket(self):
        with socket.socket(socket.AF_UNIX) as other:
            other.bind(str(self.sock))
            self.sock.chmod(0o600)
            other.listen()
            with self.assertRaises(OSError), control.listen(self.root, "local", str):
                self.fail()
            self.assertTrue(self.sock.is_socket())
        with self.assertRaises(ConnectionRefusedError):
            control.request(self.root, "local", "status")
        with control.listen(self.root, "local", str):
            self.assertEqual(control.request(self.root, "local", "status"), "status")
            self.sock.unlink()
            self.sock.write_text("replacement")
        self.assertEqual(self.sock.read_text(), "replacement")

    def test_protected_paths(self):
        self.root.chmod(0o755)
        with self.assertRaises(PermissionError), control.listen(self.root, "local", str):
            self.fail()
        self.root.chmod(0o700)
        with self.assertRaises(ValueError), control.listen(self.root, "../bad", str):
            self.fail()
        keep = self.root / "keep"
        keep.write_text("untouched")
        self.sock.symlink_to(keep)
        with self.assertRaises(PermissionError), control.listen(self.root, "local", str):
            self.fail()
        self.assertTrue(self.sock.is_symlink())
        self.sock.unlink()
        self.sock.write_text("regular")
        with self.assertRaises(PermissionError), control.listen(self.root, "local", str):
            self.fail()
        self.assertEqual(self.sock.read_text(), "regular")
        self.assertEqual(keep.read_text(), "untouched")

    def test_invalid_commands_and_callback_failure(self):
        actions = []

        def handle(cmd):
            actions.append(cmd)
            if cmd == "open":
                raise RuntimeError("secret")
            return "ok"

        with control.listen(self.root, "local", handle):
            with self.assertRaises(ValueError):
                control.request(self.root, "local", "stop\n")
            with socket.socket(socket.AF_UNIX) as c:
                c.settimeout(2)
                c.connect(str(self.sock))
                c.sendall(b"stop\n")
                c.shutdown(socket.SHUT_WR)
                self.assertEqual(c.recv(64), b"")
            with self.assertRaises(OSError) as error:
                control.request(self.root, "local", "open")
            self.assertNotIn("secret", str(error.exception))
            self.assertEqual(control.request(self.root, "local", "status"), "ok")
            self.assertEqual(actions, ["open", "status"])


if __name__ == "__main__":
    unittest.main()
