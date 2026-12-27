from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import unittest
from unittest.mock import patch

from reviewhub.sessions import Sessions


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.s = Sessions(clock=lambda: self.now)

    def login(self, scope="local"):
        return self.s.redeem(scope, self.s.issue(scope))

    def test_opaque_digests_and_single_use(self):
        code = self.s.issue("local")
        self.assertRegex(code, r"^[\w-]{22}$")
        bucket = self.s._buckets["local"]
        self.assertIn(sha256(code.encode()).digest(), bucket.codes)
        token = self.s.redeem("local", code)
        self.assertRegex(token, r"^[\w-]{43}$")
        self.assertIn(sha256(token.encode()).digest(), bucket.sessions)
        self.assertNotIn(token, repr(vars(self.s)))
        self.assertNotIn(code, repr(vars(self.s)))
        self.assertIsNone(self.s.redeem("local", code))
        self.assertFalse(self.s.check("local", code))
        self.assertTrue(self.s.check("local", token))
        self.assertFalse(Sessions().check("local", token))

    def test_scope_isolation_and_revocation(self):
        a, b = "remote:a.example", "remote:b.example"
        first = self.login(a)
        code = self.s.issue(b)
        self.assertIsNone(self.s.redeem(a, code))
        second = self.s.redeem(b, code)
        self.assertFalse(self.s.check(a, second))
        self.s.revoke(a, second)
        self.assertTrue(self.s.check(b, second))
        self.s.revoke(a, first)
        self.assertFalse(self.s.check(a, first))
        pending = self.s.issue("local")
        self.s.revoke_all()
        self.assertFalse(self.s.check(b, second))
        self.assertIsNone(self.s.redeem("local", pending))

    def test_activation_expiry(self):
        one, two = self.s.issue("local"), self.s.issue("local")
        self.now = 599.9
        self.assertIsNotNone(self.s.redeem("local", one))
        self.now = 600
        self.assertIsNone(self.s.redeem("local", two))

    def test_idle_and_absolute_expiry(self):
        active, inactive = self.login(), self.login()
        for hour in range(1, 12):
            self.now = hour * 3600
            self.assertTrue(self.s.check("local", active))
            if hour == 2:
                self.assertFalse(self.s.check("local", inactive))
        self.now = 12 * 3600
        self.assertFalse(self.s.check("local", active))

    def test_real_clock_handles_sleep_and_wall_clock_rollback(self):
        with patch("reviewhub.sessions.time.monotonic", side_effect=[0, 1, 2, 3, 604]), \
             patch("reviewhub.sessions.time.time", side_effect=[1000, 2000, 2001, 500]):
            s = Sessions()
            self.assertIsNone(s.redeem("local", s.issue("local")))
            self.assertIsNone(s.redeem("local", s.issue("local")))

    def test_one_concurrent_winner(self):
        code = self.s.issue("local")
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: self.s.redeem("local", code), range(24)))
        winners = [t for t in results if t]
        self.assertEqual(len(winners), 1)
        self.assertTrue(self.s.check("local", winners[0]))

    def test_rate_limit_is_scoped_and_does_not_extend_when_blocked(self):
        active = self.login("remote")
        code = self.s.issue("remote")
        for _ in range(8):
            self.assertIsNone(self.s.redeem("remote", "invalid"))
        self.assertTrue(self.s.check("remote", active))
        self.assertIsNotNone(self.login("local"))
        self.now = 14
        self.assertIsNone(self.s.redeem("remote", code))
        self.now = 15
        self.assertIsNotNone(self.s.redeem("remote", code))
        for _ in range(7):
            self.s.redeem("remote", "bad")
        self.now += 30
        self.s.redeem("remote", "bad")
        self.assertIsNotNone(self.login("remote"))

    def test_invalid_input_and_bounded_storage(self):
        for bad in ("", "bad scope", "local\n", "x"*10000, "中文", None, [], 4):
            with self.assertRaises(ValueError):
                self.s.issue(bad)
            self.assertIsNone(self.s.redeem(bad, "value"))
            self.assertFalse(self.s.check(bad, "value"))
            self.s.revoke(bad, None)
        for i in range(100):
            self.s.redeem(f"remote:{i}", "bad")
        self.assertEqual(len(self.s._buckets), 0)
        codes = [self.s.issue("local") for _ in range(9)]
        self.assertIsNone(self.s.redeem("local", codes[0]))
        sessions = [self.login() for _ in range(33)]
        self.assertFalse(self.s.check("local", sessions[0]))
        self.assertTrue(self.s.check("local", sessions[-1]))
        for bad in ("x"*10000, " "*22, "界"*43, None, 8, []):
            self.assertIsNone(self.s.redeem("local", bad))
            self.assertFalse(self.s.check("local", bad))
            self.s.revoke("local", bad)
        for i in range(15):
            self.s.issue(f"remote:{i}")
        with self.assertRaises(ValueError):
            self.s.issue("extra")
        self.now = 8000
        self.assertIsNotNone(self.login("extra"))


if __name__ == "__main__":
    unittest.main()
