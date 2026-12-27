"""Process-local activation codes and sessions. Share one instance across HTTP handlers.

Scopes are exact, server-configured identifiers. Never take the scope from an
untrusted request header. Only issue() can register one. Restarting the process
invalidates all outstanding credentials.
"""
from collections import deque
from dataclasses import dataclass, field
from hashlib import sha256
import re
import secrets
from threading import Lock
import time


_CODE_TTL = 600
_LIFETIME = 12 * 3600
_IDLE = 2 * 3600
_MAX_SCOPES = 16
_MAX_CODES = 8
_MAX_SESSIONS = 32
_MAX_FAILURES = 8
_WINDOW = 30
_COOLDOWN = 15
_SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,299}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")


def _valid_scope(scope):
    return type(scope) is str and len(scope) <= 300 and _SCOPE.fullmatch(scope) is not None


def _digest(value, length):
    if type(value) is not str or len(value) != length or not _TOKEN.fullmatch(value):
        return None
    return sha256(value.encode("ascii")).digest()


@dataclass
class _Bucket:
    codes: dict[bytes, float] = field(default_factory=dict)
    sessions: dict[bytes, tuple[float, float]] = field(default_factory=dict)
    failures: deque[float] = field(default_factory=deque)
    blocked_until: float = float("-inf")

    def prune(self, now):
        for key, expires in list(self.codes.items()):
            if expires <= now:
                del self.codes[key]
        for key, (expires, idle) in list(self.sessions.items()):
            if min(expires, idle) <= now:
                del self.sessions[key]
        while self.failures and self.failures[0] <= now - _WINDOW:
            self.failures.popleft()


class Sessions:
    """A test clock returns elapsed seconds. In production include time asleep."""

    def __init__(self, clock=None):
        self._lock = Lock()
        self._buckets = {}
        self._clock = clock
        self._last = None
        self._tick = time.monotonic()

    def _now(self):
        # Called under the lock. A wall-clock rollback cannot prolong a live
        # session. The wall clock also counts sleep on platforms whose monotonic
        # clock pauses while suspended.
        if self._clock is not None:
            return self._clock()
        tick = time.monotonic()
        now = time.time()
        if self._last is not None:
            now = max(now, self._last + (tick - self._tick))
        self._last, self._tick = now, tick
        return now

    def issue(self, scope: str) -> str:
        if not _valid_scope(scope):
            raise ValueError("invalid activation scope")
        with self._lock:
            now = self._now()
            for name, bucket in list(self._buckets.items()):
                bucket.prune(now)
                if not (bucket.codes or bucket.sessions or bucket.failures or now < bucket.blocked_until):
                    del self._buckets[name]
            if scope not in self._buckets and len(self._buckets) >= _MAX_SCOPES:
                raise ValueError("too many activation scopes")
            bucket = self._buckets.setdefault(scope, _Bucket())
            code = secrets.token_urlsafe(16)
            if len(bucket.codes) >= _MAX_CODES:
                del bucket.codes[next(iter(bucket.codes))]
            bucket.codes[_digest(code, 22)] = now + _CODE_TTL
            return code

    def redeem(self, scope: str, code: str) -> str | None:
        if not _valid_scope(scope):
            return None
        with self._lock:
            bucket = self._buckets.get(scope)
            now = self._now()
            if bucket is None or now < bucket.blocked_until:
                return None
            bucket.prune(now)
            key = _digest(code, 22)
            if key not in bucket.codes:
                bucket.failures.append(now)
                if len(bucket.failures) >= _MAX_FAILURES:
                    bucket.blocked_until = now + _COOLDOWN
                    bucket.failures.clear()
                return None
            token = secrets.token_urlsafe(32)
            del bucket.codes[key]
            if len(bucket.sessions) >= _MAX_SESSIONS:
                del bucket.sessions[next(iter(bucket.sessions))]
            bucket.sessions[_digest(token, 43)] = now + _LIFETIME, now + _IDLE
            return token

    def check(self, scope: str, session: str) -> bool:
        key = _digest(session, 43)
        if not _valid_scope(scope) or key is None:
            return False
        with self._lock:
            bucket = self._buckets.get(scope)
            if bucket is None or key not in bucket.sessions:
                return False
            now = self._now()
            expires, idle = bucket.sessions[key]
            if min(expires, idle) <= now:
                del bucket.sessions[key]
                return False
            bucket.sessions[key] = expires, now + _IDLE
            return True

    def revoke(self, scope: str, session: str) -> None:
        key = _digest(session, 43)
        if not _valid_scope(scope) or key is None:
            return
        with self._lock:
            bucket = self._buckets.get(scope)
            if bucket:
                bucket.sessions.pop(key, None)

    def revoke_all(self) -> None:
        with self._lock:
            self._buckets.clear()
