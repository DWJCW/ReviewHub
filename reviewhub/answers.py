"""Bounded, local question-answer queue. Only committed replies survive restart."""
from collections import deque
from dataclasses import dataclass, field
import fcntl
from hashlib import sha256
import os
import re
from threading import Lock, Thread
from uuid import uuid4

from .store import Conflict, _doc, _version, _workspace


class AnswerError(Exception):
    """A generator may raise this with a short, public message, never raw stderr."""


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("invalid ID")


@dataclass
class _Job:
    target: tuple
    last: str | None
    key: str
    edit_id: int = 0
    id: str = field(default_factory=lambda: uuid4().hex)
    state: str = "pending"
    error: str = ""

    def public(self):
        data = {"state": self.state, "job_id": self.id}
        if self.error:
            data["error"] = self.error
        return data


class Answers:
    """One running job and at most two waiting per instance. No background retries."""

    def __init__(self, store, generate):
        self._store = store
        self._generate = generate
        self._lock = Lock()
        self._pending = deque()
        self._jobs = {}
        self._requests = {}

    def get(self, job_id):
        _id(job_id)
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError("answer job not found")
            return self._jobs[job_id].public()

    def _question(self, target):
        doc_id, workspace, version, cid = target
        doc = self._store.get(doc_id, version, workspace=workspace)
        item = next((c for c in doc["comments"] if c["id"] == cid), None)
        if item is None:
            raise KeyError("comment not found")
        if item["tag"] != "question" or item["status"] != "open":
            raise Conflict("仅可回答未解决的提问")
        # Keep unrelated threads out of the generation context.
        doc["comments"] = [item]
        return doc, item, item["replies"][-1] if item["replies"] else None

    def _recorded(self, target, key):
        # Store.reply persists this receipt atomically with the actual reply.
        # Check it before billing a retry, including after a restart or follow-up.
        doc_id, _, version, cid = target
        with self._store._db() as db:
            row = db.execute("""SELECT e.doc_id,e.version,r.comment_id,r.author
                                FROM events e LEFT JOIN replies r ON r.id=e.result_id
                                WHERE e.key_digest=?""", (sha256(key.encode()).hexdigest(),)).fetchone()
        if row is None:
            return False
        if tuple(row) != (doc_id, version, cid, "agent"):
            raise Conflict("请求 ID 已用于其他提问")
        return True

    def _remember(self, job, key):
        if job.id not in self._jobs:
            if len(self._jobs) >= 128:
                oldest = next(k for k, v in self._jobs.items() if v.state != "pending")
                del self._jobs[oldest]
                self._requests = {k: v for k, v in self._requests.items() if v.id != oldest}
            self._jobs[job.id] = job
        # A burst of clicks with unique request IDs must not grow memory unbounded.
        if len(self._requests) >= 512:
            alias = next(k for k, v in self._requests.items() if k != v.key)
            del self._requests[alias]
        self._requests[key] = job
        return job.public()

    def submit(self, doc_id, workspace, version, comment_id, request_id):
        _doc(doc_id)
        _workspace(workspace)
        _version(version)
        _id(comment_id)
        if not isinstance(request_id, str) or not re.fullmatch(r"[!-~]{1,128}", request_id):
            raise ValueError("invalid request ID")
        key = "answer-" + sha256(request_id.encode()).hexdigest()
        target = (doc_id, workspace, version, comment_id)
        with self._lock:
            _, item, last = self._question(target)
            edit_id = item["edit_id"]
            prior = self._requests.get(key)
            if prior is not None:
                if prior.target != target:
                    raise Conflict("请求 ID 已用于其他提问")
                return prior.public()
            if self._recorded(target, key):
                return self._remember(_Job(target, None, key, state="done"), key)
            if last and last["author"] != "user":
                raise Conflict("该问题已有回答，请先追问")
            previous = last["id"] if last else None
            for job in self._pending:
                if job.target == target and job.last == previous and job.edit_id == edit_id:
                    return self._remember(job, key)
            if len(self._pending) >= 3:
                raise Conflict("回答队列已满，请稍后再试")
            job = _Job(target, previous, key, edit_id)
            self._pending.append(job)
            if len(self._pending) == 1:
                try:
                    Thread(target=self._run, name="reviewhub-answer", daemon=True).start()
                except RuntimeError:
                    self._pending.pop()
                    raise Conflict("暂时无法启动回答，请稍后再试") from None
            return self._remember(job, key)

    def _answer(self, job):
        # The local and private servers can share one data directory. Serialize
        # generators via an advisory directory lock, never a long SQLite write
        # transaction. The OS releases this lock on process exit.
        fd = os.open(self._store.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            doc, item, last = self._question(job.target)
            if self._recorded(job.target, job.key):
                return
            if item["edit_id"] != job.edit_id or (last["id"] if last else None) != job.last:
                raise Conflict("提问已更新")
            body = self._generate(doc, item)
            if not isinstance(body, str) or not body.strip() or len(body) > 16000 or "\0" in body:
                raise AnswerError("未获得有效的纯文本回答，请重试。")
            doc_id, workspace, version, cid = job.target
            self._store.reply(doc_id, version, cid, body, author="agent", request_id=job.key,
                              require_open=True, workspace=workspace, expected_last_reply=job.last,
                              expected_edit=job.edit_id)
        finally:
            os.close(fd)

    def _run(self):
        while True:
            with self._lock:
                job = self._pending[0]
            error = ""
            try:
                self._answer(job)
            except AnswerError as exc:
                error = (str(exc).strip() or "暂时无法回答，请重试。").splitlines()[0][:120]
            except (Conflict, KeyError):
                error = "工作区或讨论已变化，请刷新后核对。"
            except Exception:
                error = "暂时无法完成回答，请稍后再试。"
            with self._lock:
                job.state = "failed" if error else "done"
                job.error = error
                self._pending.popleft()
                if not self._pending:
                    return
