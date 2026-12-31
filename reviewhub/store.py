"""File-backed persistence for Review Hub. Each operation owns its SQLite transaction."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import resources


class Conflict(Exception):
    """The requested write or workspace binding conflicts with current state."""


PDF_CHUNK = 1024**2
PDF_LIMIT = 200 * PDF_CHUNK

MAX_CLIPS = 8
MAX_AUDIO = 8 * 1024**2


def _single_attachment(db):
    return any(row["origin"] == "u" for row in db.execute("PRAGMA index_list(attachments)"))


_ATTACHMENTS = """CREATE TABLE IF NOT EXISTS {table} (
    id TEXT PRIMARY KEY NOT NULL,
    comment_id TEXT NOT NULL REFERENCES comments(id),
    mime TEXT NOT NULL,
    data BLOB NOT NULL
);"""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS pdf_files (
    token TEXT PRIMARY KEY, size INTEGER NOT NULL, started INTEGER NOT NULL,
    doc_id TEXT, version INTEGER, digest TEXT, UNIQUE(doc_id,version)
);
CREATE TABLE IF NOT EXISTS pdf_parts (
    token TEXT NOT NULL REFERENCES pdf_files(token) ON DELETE CASCADE,
    part INTEGER NOT NULL, content BLOB NOT NULL, PRIMARY KEY(token,part)
);
CREATE TABLE IF NOT EXISTS revisions (
    doc_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    title TEXT NOT NULL,
    html TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (doc_id, version)
);
CREATE TABLE IF NOT EXISTS resource_blobs (
    digest TEXT PRIMARY KEY, content BLOB NOT NULL, staged INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS revision_files (
    doc_id TEXT NOT NULL, version INTEGER NOT NULL, path TEXT NOT NULL,
    digest TEXT NOT NULL REFERENCES resource_blobs(digest),
    PRIMARY KEY(doc_id, version, path),
    FOREIGN KEY(doc_id, version) REFERENCES revisions(doc_id, version)
);
CREATE INDEX IF NOT EXISTS files_by_digest ON revision_files(digest);
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY NOT NULL,
    doc_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    anchor TEXT NOT NULL,
    body TEXT NOT NULL,
    tag TEXT NOT NULL CHECK (tag IN ('question', 'edit', 'discuss')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (doc_id, version) REFERENCES revisions(doc_id, version)
);
CREATE INDEX IF NOT EXISTS comments_revision ON comments(doc_id, version);
-- Keep the original tag CHECK and foreign keys intact on existing libraries.
-- Older readers see deletion requests as editing suggestions.
CREATE TABLE IF NOT EXISTS deletion_marks (
    comment_id TEXT PRIMARY KEY NOT NULL REFERENCES comments(id) ON DELETE CASCADE
);
""" + _ATTACHMENTS.format(table="attachments") + """
CREATE TABLE IF NOT EXISTS attachment_digests (
    audio_id TEXT PRIMARY KEY NOT NULL REFERENCES attachments(id),
    sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replies (
    id TEXT PRIMARY KEY NOT NULL,
    comment_id TEXT NOT NULL REFERENCES comments(id),
    author TEXT NOT NULL CHECK (author IN ('agent', 'user')),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS replies_comment ON replies(comment_id);
-- Mutation metadata doubles as the retry ledger. Never log text, bytes or raw keys.
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    action TEXT NOT NULL,
    result_id TEXT,
    created_at TEXT NOT NULL,
    key_digest TEXT UNIQUE,
    payload_digest TEXT,
    FOREIGN KEY (doc_id, version) REFERENCES revisions(doc_id, version)
);
CREATE INDEX IF NOT EXISTS events_revision ON events(doc_id, version, created_at);
CREATE INDEX IF NOT EXISTS events_reopened ON events(result_id, created_at) WHERE action='open';
CREATE INDEX IF NOT EXISTS events_edited ON events(result_id, seq) WHERE action='edit';
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL
);
INSERT OR IGNORE INTO workspaces(id,name) VALUES ('default','默认工作区');
-- One binding per global ID, so moving a document never rewrites history.
CREATE TABLE IF NOT EXISTS document_workspaces (
    doc_id TEXT PRIMARY KEY NOT NULL,
    workspace TEXT NOT NULL REFERENCES workspaces(id)
);
CREATE INDEX IF NOT EXISTS documents_by_workspace ON document_workspaces(workspace,doc_id);
CREATE VIEW IF NOT EXISTS latest_documents AS
    SELECT d.workspace,d.doc_id,
        (SELECT max(version) FROM revisions WHERE doc_id=d.doc_id) AS version
    FROM document_workspaces d;
-- Older writers may still publish during a rolling upgrade.
CREATE TRIGGER IF NOT EXISTS default_document_workspace AFTER INSERT ON revisions
WHEN NEW.version=1
BEGIN
    INSERT OR IGNORE INTO document_workspaces(doc_id,workspace) VALUES (NEW.doc_id,'default');
END;
"""


def _workspace(workspace):
    if not isinstance(workspace, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", workspace):
        raise ValueError("invalid workspace ID")


def _require_workspace(db, workspace):
    _workspace(workspace)
    if db.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace,)).fetchone() is None:
        raise KeyError("workspace not found")


def _binding(db, doc_id, expected=None):
    row = db.execute("SELECT workspace FROM document_workspaces WHERE doc_id=?", (doc_id,)).fetchone()
    if row is None:
        raise KeyError("document not found")
    if expected is not None:
        _workspace(expected)
        if expected != row["workspace"]:
            raise Conflict("文档 ID 已属于其他工作区，请核对工作区或使用新的文档 ID")
    return row["workspace"]


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _text(value, name, limit, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        raise ValueError(f"invalid {name} (maximum {limit} characters)")
    if not empty and not value.strip():
        raise ValueError(f"{name} is required")
    value.encode("utf-8")  # reject lone surrogates before binding to SQLite
    return value


def _doc(doc_id):
    if not isinstance(doc_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", doc_id):
        raise ValueError("invalid document ID")


def _version(version, minimum=1):
    if type(version) is not int or not minimum <= version <= 2**63 - 1:
        raise ValueError("invalid version")


def _anchor(anchor):
    limits = {"exact": 65536, "prefix": 4096, "suffix": 4096, "blockId": 1024}
    if not isinstance(anchor, dict) or anchor.keys() - limits.keys():
        raise ValueError("invalid anchor")
    fields = {k: _text(anchor.get(k, ""), k, n, empty=True) for k, n in limits.items()}
    return json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def _audio(audio):
    if not isinstance(audio, tuple) or len(audio) != 2:
        raise ValueError("expected (MIME type, audio bytes)")
    mime, data = audio
    mime = _text(mime, "MIME type", 255).partition(";")[0].strip().lower()
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_AUDIO:
        raise ValueError("audio must be nonempty and at most 8 MiB")
    signatures = {
        "audio/webm": data.startswith(b"\x1aE\xdf\xa3"),
        "audio/mp4": data[4:8] == b"ftyp",
        "audio/ogg": data.startswith(b"OggS"),
        "audio/wav": data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/mpeg": data.startswith(b"ID3") or (
            len(data) >= 4 and data[0] == 0xff and data[1] & 0xe0 == 0xe0
            and data[1] & 0x18 != 0x08 and data[1] & 6 != 0
        ),
    }
    if not signatures.get(mime):
        raise ValueError("unsupported audio type or file signature mismatch")
    return mime, data


def _recordings(audio, recordings):
    if recordings is None:
        recordings = [] if audio is None else [audio]
    elif audio is not None:
        raise ValueError("ambiguous audio")
    if not isinstance(recordings, list) or len(recordings) > MAX_CLIPS:
        raise ValueError("invalid recordings")
    clips = [_audio(a) for a in recordings]
    if sum(len(data) for _, data in clips) > MAX_AUDIO:
        raise ValueError("too much audio")
    return [(mime, data, sha256(data).hexdigest()) for mime, data in clips]


def _receipt(request_id, *payload):
    if request_id is None:
        return None, None
    if not isinstance(request_id, str) or not re.fullmatch(r"[!-~]{1,128}", request_id):
        raise ValueError("invalid request ID")
    return sha256(request_id.encode()).hexdigest(), sha256(json.dumps(payload).encode()).hexdigest()


def _replay(db, receipt):
    key, digest = receipt
    if key is None:
        return None
    row = db.execute("SELECT result_id, payload_digest FROM events WHERE key_digest=?", (key,)).fetchone()
    if row is None:
        return None
    if row["payload_digest"] != digest:
        raise Conflict("request ID already used for a different operation")
    return row["result_id"]


def _event(db, doc_id, version, action, result_id, timestamp, receipt=(None, None)):
    db.execute("""INSERT INTO events
                  (doc_id,version,action,result_id,created_at,key_digest,payload_digest)
                  VALUES (?,?,?,?,?,?,?)""", (doc_id, version, action, result_id, timestamp, *receipt))


def _require_comment(db, doc_id, version, comment_id):
    _text(comment_id, "comment ID", 128)
    row = db.execute("SELECT status FROM comments WHERE doc_id=? AND version=? AND id=?",
                     (doc_id, version, comment_id)).fetchone()
    if row is None:
        raise KeyError("comment not found")
    return row["status"]


def _check_edit(db, comment_id, expected_edit):
    if type(expected_edit) is not int or expected_edit < 0:
        raise ValueError("invalid edit number")
    current = db.execute("SELECT max(seq) FROM events WHERE action='edit' AND result_id=?",
                         (comment_id,)).fetchone()[0] or 0
    if current != expected_edit:
        raise Conflict("comment changed")


def _remove_audio(db, aid):
    db.execute("DELETE FROM attachment_digests WHERE audio_id=?", (aid,))
    db.execute("DELETE FROM attachments WHERE id=?", (aid,))


def _add_audio(db, cid, mime, data, digest):
    aid = uuid4().hex
    db.execute("INSERT INTO attachments (id,comment_id,mime,data) VALUES (?,?,?,?)",
               (aid, cid, mime, data))
    db.execute("INSERT INTO attachment_digests(audio_id,sha256) VALUES (?,?)", (aid, digest))


def _comments(db, doc_id, version, comment_id=None):
    # Fetch each body and anchor only once, even with multiple recordings.
    where = " WHERE c.doc_id=? AND c.version=?"
    params = (doc_id, version)
    if comment_id is not None:
        where += " AND c.id=?"
        params += (comment_id,)
    rows = db.execute("""SELECT c.id,c.anchor,c.body,
                         CASE WHEN m.comment_id IS NULL THEN c.tag ELSE 'delete' END AS tag,
                         c.status,c.created_at,coalesce(e.seq,0) AS edit_id,e.created_at AS edited_at
                         FROM comments c LEFT JOIN deletion_marks m ON m.comment_id=c.id
                         LEFT JOIN events e ON e.seq=(SELECT max(seq) FROM events
                             WHERE action='edit' AND result_id=c.id)"""
                      + where + " ORDER BY c.rowid", params)
    comments = {}
    for row in rows:
        comments[row["id"]] = dict(id=row["id"], anchor=json.loads(row["anchor"]),
                                   body=row["body"], tag=row["tag"], status=row["status"],
                                   created_at=row["created_at"], edit_id=row["edit_id"],
                                   edited_at=row["edited_at"], audio=None, recordings=[], replies=[])
    clips = db.execute("""SELECT a.comment_id,a.id,a.mime,length(a.data) AS size,h.sha256
                          FROM comments c JOIN attachments a ON a.comment_id=c.id
                          LEFT JOIN attachment_digests h ON h.audio_id=a.id"""
                       + where + " ORDER BY a.rowid", params)
    for row in clips:
        clip = dict(row)
        item = comments[clip.pop("comment_id")]
        item["recordings"].append(clip)
        if not item["audio"]:  # First clip for clients predating multi-recording support.
            item["audio"] = clip
    replies = db.execute("""SELECT r.id,r.author,r.body,r.created_at,r.comment_id
                            FROM comments c JOIN replies r ON r.comment_id=c.id"""
                         + where + " ORDER BY r.rowid", params)
    for row in replies:
        reply = dict(row)
        parent = reply.pop("comment_id")
        comments[parent]["replies"].append(reply)
    return list(comments.values())


class Store:
    def __init__(self, db_path):
        self.path = Path(db_path).expanduser().absolute()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Set restrictive permissions at creation, before any content is persisted.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with self._db() as db:
            # Two processes enabling WAL on a new file can receive SQLITE_BUSY
            # immediately, without SQLite waiting for the connection timeout.
            deadline = time.monotonic() + 2
            while True:
                try:
                    db.execute("PRAGMA journal_mode=WAL").fetchone()
                    break
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            # executescript starts with an implicit commit in legacy transaction
            # mode. Begin inside the script so schema and backfill commit together.
            # Dropping the old parent with FK enforcement would cascade into
            # voice_previews. Only this short-lived migration connection may
            # suspend enforcement. Recheck under the lock for concurrent starts.
            if _single_attachment(db):
                db.execute("PRAGMA foreign_keys=OFF")
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
            if _single_attachment(db):
                db.execute(_ATTACHMENTS.format(table="new_attachments"))
                db.execute("INSERT INTO new_attachments SELECT * FROM attachments ORDER BY rowid")
                db.execute("DROP TABLE attachments")
                db.execute("ALTER TABLE new_attachments RENAME TO attachments")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("attachment migration failed")
            db.execute("CREATE INDEX IF NOT EXISTS attachments_comment ON attachments(comment_id)")
            db.execute("""INSERT INTO document_workspaces(doc_id,workspace)
                          SELECT doc_id,'default' FROM revisions WHERE version=1
                          AND NOT EXISTS (SELECT 1 FROM document_workspaces d
                                          WHERE d.doc_id=revisions.doc_id)""")
            # Hash only missing digests, never on metadata reads.
            db.create_function("audio_digest", 1, lambda data: sha256(data).hexdigest())
            db.execute("""INSERT INTO attachment_digests(audio_id,sha256)
                          SELECT id,audio_digest(data) FROM attachments a
                          WHERE NOT EXISTS (SELECT 1 FROM attachment_digests h
                                            WHERE h.audio_id=a.id)""")

    @contextmanager
    def _db(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                # Serialize writers before reading the latest version or retry ledger.
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def list_workspaces(self):
        with self._db() as db:
            return [dict(row) for row in db.execute("""
                SELECT w.id,w.name,count(d.doc_id) AS doc_count,
                    sum((SELECT count(*) FROM comments c WHERE c.doc_id=d.doc_id
                         AND c.version=d.version AND c.status='open')) AS open_count
                FROM workspaces w LEFT JOIN latest_documents d ON d.workspace=w.id
                GROUP BY w.id ORDER BY w.id='default' DESC,w.id""")]

    def create_workspace(self, workspace, name):
        _workspace(workspace)
        name = _text(name, "workspace name", 80).strip()
        with self._db(write=True) as db:
            row = db.execute("SELECT name FROM workspaces WHERE id=?", (workspace,)).fetchone()
            if row is None:
                db.execute("INSERT INTO workspaces(id,name) VALUES (?,?)", (workspace, name))
            elif row["name"] != name:
                raise Conflict("该工作区 ID 已存在，请使用重命名命令或另选 ID")
            return {"id": workspace, "name": name}

    def rename_workspace(self, workspace, name):
        name = _text(name, "workspace name", 80).strip()
        with self._db(write=True) as db:
            _require_workspace(db, workspace)
            db.execute("UPDATE workspaces SET name=? WHERE id=?", (name, workspace))
            return {"id": workspace, "name": name}

    def move_document(self, doc_id, workspace, from_workspace):
        _doc(doc_id)
        _workspace(from_workspace)
        with self._db(write=True) as db:
            _require_workspace(db, workspace)
            current = _binding(db, doc_id, from_workspace)
            if current != workspace:
                db.execute("UPDATE document_workspaces SET workspace=? WHERE doc_id=?", (workspace, doc_id))
                version = db.execute("SELECT max(version) FROM revisions WHERE doc_id=?", (doc_id,)).fetchone()[0]
                _event(db, doc_id, version, "move", workspace, _now())
            return {"id": doc_id, "workspace": workspace}

    def start_pdf(self, size):
        if type(size) is not int or not 0 < size <= PDF_LIMIT:
            raise ValueError("PDF exceeds 200 MiB")
        token = uuid4().hex
        with self._db(write=True) as db:
            now = int(time.time())
            db.execute("DELETE FROM pdf_files WHERE doc_id IS NULL AND started < ?", (now-86400,))
            db.execute("INSERT INTO pdf_files(token,size,started) VALUES (?,?,?)", (token,size,now))
        return {"token": token, "chunk": PDF_CHUNK}

    def put_pdf(self, token, part, content):
        with self._db(write=True) as db:
            row = db.execute("SELECT size FROM pdf_files WHERE token=? AND doc_id IS NULL", (token,)).fetchone()
            if not row:
                raise KeyError
            if part < 0 or not content or len(content) != min(PDF_CHUNK, row[0]-part*PDF_CHUNK):
                raise ValueError
            if part == 0 and not content.startswith(b"%PDF-"):
                raise ValueError
            db.execute("INSERT OR REPLACE INTO pdf_parts VALUES (?,?,?)", (token,part,content))

    def pdf_part(self, doc_id, version, part):
        with self._db() as db:
            row = db.execute("""SELECT content FROM pdf_files JOIN pdf_parts USING(token)
                                WHERE doc_id=? AND version=? AND part=?""", (doc_id,version,part)).fetchone()
            if not row:
                raise KeyError
            return row[0]

    def pdf_range(self, doc_id, version, start, end):
        """Read one bounded, inclusive byte range, without rewriting stored PDFs.

        Return (size, digest, bytes or None); None indicates an unsatisfiable
        or oversized range. The original upload/download chunk layout stays intact.
        """
        if type(start) is not int or type(end) is not int or start < 0:
            raise ValueError("invalid PDF range")
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("""SELECT token,size,digest FROM pdf_files
                                WHERE doc_id=? AND version=?""", (doc_id, version)).fetchone()
            if row is None:
                raise KeyError("PDF not found")
            token, size, digest = row
            stop = min(end + 1, size)
            if start >= stop or end - start + 1 > PDF_CHUNK:
                return size, digest, None
            parts = bytearray()
            while start < stop:
                part, offset = divmod(start, PDF_CHUNK)
                length = min(PDF_CHUNK - offset, stop - start)
                chunk = db.execute("""SELECT substr(content,?,?) FROM pdf_parts
                                      WHERE token=? AND part=?""",
                                   (offset + 1, length, token, part)).fetchone()
                if chunk is None or len(chunk[0]) != length:
                    raise sqlite3.DatabaseError("incomplete PDF storage")
                parts.extend(chunk[0])
                start += length
            return size, digest, bytes(parts)

    def finish_pdf(self, token, title, workspace, doc_id, base_version):
        if not isinstance(token,str) or not re.fullmatch("[a-f0-9]{32}",token):
            raise ValueError
        _workspace(workspace)
        with self._db(write=True) as db:
            row = db.execute("SELECT size FROM pdf_files WHERE token=? AND doc_id IS NULL", (token,)).fetchone()
            if not row:
                raise KeyError
            digest, total, tail = sha256(), 0, b""
            for (data,) in db.execute("SELECT content FROM pdf_parts WHERE token=? ORDER BY part", (token,)):
                digest.update(data)
                total += len(data)
                tail = (tail + data)[-1024:]
            if total != row[0] or b"%%EOF" not in tail:
                raise ValueError
            # Older HTML-only clients can still pull comments and verify the manifest.
            html = f"<p>PDF · {total} bytes · SHA-256 {digest.hexdigest()}</p>"
            result = self._publish(db, doc_id, title, html, base_version, workspace, pdf=True)
            if result["version"] == base_version + 1 and not db.execute(
                    "SELECT 1 FROM pdf_files WHERE doc_id=? AND version=?", (doc_id,result["version"])).fetchone():
                db.execute("UPDATE pdf_files SET doc_id=?,version=?,digest=? WHERE token=?",
                           (doc_id,result["version"],digest.hexdigest(),token))
            else:
                db.execute("DELETE FROM pdf_files WHERE token=?", (token,))
            return result

    def stage(self, digest, data=None):
        if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('Invalid digest')
        now = int(time.time())
        with self._db(write=True) as db:
            if data is not None:
                if not 0 < len(data) <= resources.MAX_FILE or sha256(data).hexdigest() != digest:
                    raise ValueError('Invalid file size or digest')
                db.execute("""DELETE FROM resource_blobs WHERE staged < ? AND NOT EXISTS
                    (SELECT 1 FROM revision_files WHERE digest=resource_blobs.digest)""", (now-86400,))
                db.execute("INSERT OR IGNORE INTO resource_blobs VALUES(?,?,?)", (digest,data,now))
            return db.execute("UPDATE resource_blobs SET staged=? WHERE digest=?", (now,digest)).rowcount > 0

    def resource(self, doc_id, version, digest):
        with self._db() as db:
            row = db.execute("""SELECT content FROM revision_files JOIN resource_blobs USING(digest)
                WHERE doc_id=? AND version=? AND digest=?""", (doc_id,version,digest)).fetchone()
            if not row:
                raise KeyError('Unknown attachment')
            return row[0]

    def publish(self, doc_id, title, html, base_version, *, workspace=None, files=None):
        if len(_text(html, "HTML", 10 * 1024**2).encode()) > 10 * 1024**2:
            raise ValueError("HTML exceeds 10 MiB")
        if files is None:
            files = {}
        if not isinstance(files, dict) or set(files) != set(resources.references(html)):
            raise ValueError('Missing or unexpected resources')
        with self._db(write=True) as db:
            return self._publish(db, doc_id, title, html, base_version, workspace, files=files)

    def _publish(self, db, doc_id, title, html, base_version, workspace, *, pdf=False, files=None):
        _doc(doc_id)
        _version(base_version, 0)
        title = _text(title, "title", 160).strip()
        digest = sha256(html.encode()).hexdigest()
        if files is None:
            files = {}
        total = 0
        for path, key in files.items():
            if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
                raise ValueError('Invalid resource digest')
            blob = db.execute("SELECT length(content), substr(content,1,16) FROM resource_blobs WHERE digest=?",
                              (key,)).fetchone()
            if not blob or total + blob[0] > resources.MAX_TOTAL:
                raise ValueError('Missing or oversized resource')
            total += blob[0]
            if path.startswith('assets/'):
                resources.image_type(blob[1])
        old = db.execute("""SELECT doc_id AS id,title,version,sha256,created_at FROM revisions
                            WHERE doc_id=? ORDER BY version DESC LIMIT 1""", (doc_id,)).fetchone()
        latest = old["version"] if old else 0
        if old:
            workspace = _binding(db, doc_id, workspace)
        else:
            workspace = "default" if workspace is None else workspace
            _require_workspace(db, workspace)
        if (old and base_version in (latest, latest - 1)
                and title == old["title"] and digest == old["sha256"]
                and files == dict(db.execute("SELECT path,digest FROM revision_files WHERE doc_id=? AND version=?",
                                             (doc_id, latest)))
                and pdf == bool(db.execute("SELECT 1 FROM pdf_files WHERE doc_id=? AND version=?",
                                           (doc_id, latest)).fetchone())):
            return dict(old, workspace=workspace)
        if base_version != latest:
            raise Conflict(f"expected base version {latest}")
        version, now = latest + 1, _now()
        if not old:
            db.execute("INSERT INTO document_workspaces(doc_id,workspace) VALUES (?,?)", (doc_id, workspace))
        db.execute("INSERT INTO revisions (doc_id,version,title,html,sha256,created_at) VALUES (?,?,?,?,?,?)",
                   (doc_id, version, title, html, digest, now))
        db.executemany("INSERT INTO revision_files VALUES(?,?,?,?)",
                       ((doc_id,version,path,key) for path,key in files.items()))
        _event(db, doc_id, version, "publish", None, now)
        return dict(id=doc_id, title=title, version=version, sha256=digest, created_at=now,
                    workspace=workspace)

    def list_docs(self, workspace=None):
        with self._db() as db:
            if workspace is not None:
                db.execute("BEGIN")
                _require_workspace(db, workspace)
            return [dict(row) for row in db.execute("""
                SELECT d.workspace,v.doc_id AS id,v.title,v.version,
                    (SELECT count(*) FROM comments c WHERE c.doc_id=v.doc_id
                       AND c.version=v.version AND c.status='open') AS open_count,
                    (SELECT max(created_at) FROM events e WHERE e.doc_id=v.doc_id
                       AND e.version=v.version) AS updated_at
                FROM latest_documents d JOIN revisions v USING (doc_id,version)
                WHERE (? IS NULL OR d.workspace=?)
                ORDER BY updated_at DESC, v.doc_id""", (workspace, workspace))]

    def get(self, doc_id, version=None, *, workspace=None):
        _doc(doc_id)
        if version is not None:
            _version(version)
        with self._db() as db:
            db.execute("BEGIN")  # keep revision, comments and replies in one snapshot
            workspace = _binding(db, doc_id, workspace)
            versions = [r[0] for r in db.execute(
                "SELECT version FROM revisions WHERE doc_id=? ORDER BY version", (doc_id,))]
            if not versions or (version is not None and version not in versions):
                raise KeyError("revision not found")
            version = versions[-1] if version is None else version
            row = db.execute("""SELECT doc_id AS id,title,version,html,sha256,created_at
                                FROM revisions WHERE doc_id=? AND version=?""", (doc_id, version)).fetchone()
            result = dict(row, workspace=workspace, versions=versions, comments=_comments(db, doc_id, version))
            pdf = db.execute("SELECT size,digest FROM pdf_files WHERE doc_id=? AND version=?", (doc_id,version)).fetchone()
            if pdf:
                result["pdf"] = dict(size=pdf[0], sha256=pdf[1], chunk=PDF_CHUNK)
            files = [dict(item) for item in db.execute("""SELECT path,digest,length(content) AS size
                FROM revision_files JOIN resource_blobs USING(digest)
                WHERE doc_id=? AND version=? ORDER BY path""", (doc_id,version))]
            if files:
                result['files'] = files
            return result

    def inbox(self, workspace=None, limit=30, offset=0):
        """Open threads across all versions, user-last first and newest activity first."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if type(offset) is not int or not 0 <= offset <= 2**63 - 1:
            raise ValueError("invalid offset")
        with self._db() as db:
            db.execute("BEGIN")
            if workspace is not None:
                _require_workspace(db, workspace)
            params = (workspace, workspace)
            total = db.execute("""
                SELECT count(*) FROM comments c JOIN document_workspaces d USING(doc_id)
                WHERE c.status='open' AND (? IS NULL OR d.workspace=?)""", params).fetchone()[0]
            # Page just row IDs first. Even a long selection or a recording
            # should never be copied into the sort buffer.
            rows = db.execute("""
                WITH page AS (
                    SELECT c.rowid AS cid, r.rowid AS rid, d.workspace,
                        coalesce(r.author,'user') AS last_author,
                        max(coalesce(r.created_at,c.created_at),coalesce(edit.created_at,c.created_at),
                            coalesce((SELECT max(e.created_at) FROM events e
                                      WHERE e.action='open' AND e.result_id=c.id),c.created_at)) AS updated_at
                    FROM comments c JOIN document_workspaces d USING(doc_id)
                    LEFT JOIN events edit ON edit.seq=(SELECT max(seq) FROM events
                        WHERE action='edit' AND result_id=c.id)
                    LEFT JOIN replies r ON r.rowid=(
                        SELECT max(rowid) FROM replies WHERE comment_id=c.id)
                    WHERE c.status='open' AND (? IS NULL OR d.workspace=?)
                    ORDER BY last_author DESC,updated_at DESC,c.rowid DESC
                    LIMIT ? OFFSET ?
                )
                SELECT p.workspace,c.doc_id,v.title,c.version,c.id AS comment_id,
                    CASE WHEN m.comment_id IS NULL THEN c.tag ELSE 'delete' END AS tag,c.status,
                    (SELECT max(version) FROM revisions WHERE doc_id=c.doc_id) AS latest_version,
                    substr(c.body,1,240) AS body,c.anchor,
                    EXISTS(SELECT 1 FROM attachments WHERE comment_id=c.id) AS has_audio,
                    (SELECT count(*) FROM replies WHERE comment_id=c.id) AS reply_count,
                    p.last_author,substr(coalesce(r.body,c.body),1,240) AS last_body,p.updated_at
                FROM page p JOIN comments c ON c.rowid=p.cid
                LEFT JOIN deletion_marks m ON m.comment_id=c.id
                JOIN revisions v ON v.doc_id=c.doc_id AND v.version=c.version
                LEFT JOIN replies r ON r.rowid=p.rid
                ORDER BY p.last_author DESC,p.updated_at DESC,p.cid DESC""", (*params, limit, offset))
            items = []
            for row in rows:
                item = dict(row)
                item["exact"] = json.loads(item.pop("anchor"))["exact"][:160]
                item["has_audio"] = bool(item["has_audio"])
                item["needs_reply"] = item["last_author"] == "user"
                items.append(item)
            end = offset + len(items)
            return {"items": items, "total": total, "next_offset": end if end < total else None}

    def comment(self, doc_id, version, anchor, body, tag, audio=None, request_id=None, *, recordings=None):
        _doc(doc_id)
        _version(version)
        anchor = _anchor(anchor)
        deletion = tag == "delete"
        if deletion and not json.loads(anchor)["exact"].strip():
            raise ValueError("deletion requires selected text")
        clips = _recordings(audio, recordings)
        body = _text(body, "body", 16000, empty=bool(clips) or deletion).strip()
        if tag not in ("question", "edit", "discuss", "delete"):
            raise ValueError("invalid tag")
        # Match the original receipt for retries of pre-upgrade submissions.
        hashes = [(mime, digest) for mime, _, digest in clips]
        fingerprint = hashes if len(hashes) > 1 else hashes[0] if hashes else None
        receipt = _receipt(request_id, "comment", doc_id, version, anchor, body, tag, fingerprint)
        with self._db(write=True) as db:
            if not db.execute("SELECT 1 FROM revisions WHERE doc_id=? AND version=?",
                              (doc_id, version)).fetchone():
                raise KeyError("revision not found")
            cid = _replay(db, receipt)
            if cid is None:
                cid, now = uuid4().hex, _now()
                db.execute("""INSERT INTO comments (id,doc_id,version,anchor,body,tag,created_at)
                              VALUES (?,?,?,?,?,?,?)""", (cid, doc_id, version, anchor, body, "edit" if deletion else tag, now))
                if deletion:
                    db.execute("INSERT INTO deletion_marks VALUES (?)", (cid,))
                for clip in clips:
                    _add_audio(db, cid, *clip)
                _event(db, doc_id, version, "comment", cid, now, receipt)
            saved = _comments(db, doc_id, version, cid)
            if not saved:
                raise Conflict("comment already deleted")
            return saved[0]

    def edit_comment(self, doc_id, version, comment_id, body, expected_edit, remove, recordings, request_id):
        _doc(doc_id)
        _version(version)
        _text(comment_id, "comment ID", 128)
        body = _text(body, "body", 16000, empty=True).strip()
        if (not isinstance(remove, list) or len(remove) > MAX_CLIPS or
                not all(isinstance(a, str) for a in remove) or len(set(remove)) != len(remove)):
            raise ValueError("invalid removals")
        clips = _recordings(None, recordings)
        receipt = _receipt(request_id, "edit", doc_id, version, comment_id, expected_edit, body,
                           remove, [(mime, digest) for mime, _, digest in clips])
        with self._db(write=True) as db:
            _require_comment(db, doc_id, version, comment_id)
            current = _comments(db, doc_id, version, comment_id)[0]
            if _replay(db, receipt):
                return current
            _check_edit(db, comment_id, expected_edit)
            kept = [a for a in current["recordings"] if a["id"] not in remove]
            if len(kept) + len(remove) != len(current["recordings"]):
                raise Conflict("recording is not part of this comment")
            if len(kept) + len(clips) > MAX_CLIPS or (
                    sum(a["size"] for a in kept) + sum(len(data) for _, data, _ in clips) > MAX_AUDIO):
                raise ValueError("too much audio")
            if not (body or kept or clips or current["tag"] == "delete"):
                raise ValueError("a comment requires text or audio")
            if body == current["body"] and not remove and not clips:
                return current
            for aid in remove:
                _remove_audio(db, aid)
            for clip in clips:
                _add_audio(db, comment_id, *clip)
            db.execute("UPDATE comments SET body=? WHERE id=?", (body, comment_id))
            _event(db, doc_id, version, "edit", comment_id, _now(), receipt)
            return _comments(db, doc_id, version, comment_id)[0]

    def audio(self, audio_id):
        _text(audio_id, "audio ID", 128)
        with self._db() as db:
            row = db.execute("""SELECT a.mime,a.data,h.sha256 FROM attachments a
                                LEFT JOIN attachment_digests h ON h.audio_id=a.id
                                WHERE a.id=?""", (audio_id,)).fetchone()
            if row is None:
                raise KeyError("audio not found")
            if row["sha256"] and sha256(row["data"]).hexdigest() != row["sha256"]:
                raise ValueError("录音数据校验失败")
            return row["mime"], row["data"]

    def reply(self, doc_id, version, comment_id, body, author="agent", request_id=None, *,
              require_open=False, workspace=None, expected_last_reply=..., expected_edit=None):
        _doc(doc_id)
        _version(version)
        body = _text(body, "body", 16000).strip()
        if author not in ("agent", "user"):
            raise ValueError("invalid author")
        _text(comment_id, "comment ID", 128)
        receipt = _receipt(request_id, "reply", doc_id, version, comment_id, body, author)
        with self._db(write=True) as db:
            if workspace is not None:
                _binding(db, doc_id, workspace)
            if _require_comment(db, doc_id, version, comment_id) != "open" and require_open:
                raise Conflict("批注已解决，未自动追加回复")
            rid = _replay(db, receipt)
            if rid is not None:
                return dict(db.execute("SELECT id,author,body,created_at FROM replies WHERE id=?",
                                       (rid,)).fetchone())
            if expected_edit is not None:
                _check_edit(db, comment_id, expected_edit)
            if expected_last_reply is not ...:
                # Omitted means unconditional. Explicit None means no replies yet.
                last = db.execute("SELECT id FROM replies WHERE comment_id=? ORDER BY rowid DESC LIMIT 1",
                                  (comment_id,)).fetchone()
                if (last["id"] if last else None) != expected_last_reply:
                    raise Conflict("讨论已有新回复，未追加回答")
            rid, now = uuid4().hex, _now()
            db.execute("INSERT INTO replies (id,comment_id,author,body,created_at) VALUES (?,?,?,?,?)",
                       (rid, comment_id, author, body, now))
            _event(db, doc_id, version, "reply", rid, now, receipt)
            return dict(id=rid, author=author, body=body, created_at=now)

    def delete_comment(self, doc_id, version, comment_id, expected_last_reply, expected_edit=0):
        _doc(doc_id)
        _version(version)
        with self._db(write=True) as db:
            _require_comment(db, doc_id, version, comment_id)
            _check_edit(db, comment_id, expected_edit)
            latest = db.execute("SELECT id FROM replies WHERE comment_id=? ORDER BY rowid DESC LIMIT 1",
                                (comment_id,)).fetchone()
            if (latest["id"] if latest else None) != expected_last_reply:
                raise Conflict("discussion changed")
            for row in db.execute("SELECT id FROM attachments WHERE comment_id=?", (comment_id,)).fetchall():
                _remove_audio(db, row["id"])
            db.execute("DELETE FROM replies WHERE comment_id=?", (comment_id,))
            db.execute("DELETE FROM comments WHERE id=?", (comment_id,))
            # Retain the retry ledger so a delayed submission cannot recreate the thread.
            _event(db, doc_id, version, "delete", comment_id, _now())
            return {"id": comment_id}

    def set_tag(self, doc_id, version, comment_id, tag):
        _doc(doc_id)
        _version(version)
        if tag not in ("question", "edit", "discuss", "delete"):
            raise ValueError("invalid tag")
        with self._db(write=True) as db:
            _require_comment(db, doc_id, version, comment_id)
            item = _comments(db, doc_id, version, comment_id)[0]
            if item["tag"] != tag:
                if tag == "delete":
                    if not item["anchor"]["exact"].strip():
                        raise ValueError("deletion requires selected text")
                    db.execute("INSERT INTO deletion_marks VALUES (?)", (comment_id,))
                elif item["tag"] == "delete":
                    if not item["body"] and not item["audio"]:
                        raise ValueError("a comment requires text or audio")
                    db.execute("DELETE FROM deletion_marks WHERE comment_id=?", (comment_id,))
                db.execute("UPDATE comments SET tag=? WHERE id=?",
                           ("edit" if tag == "delete" else tag, comment_id))
                _event(db, doc_id, version, "tag", comment_id, _now())
            return {"tag": tag}

    def status(self, doc_id, version, comment_id, status):
        _doc(doc_id)
        _version(version)
        if status not in ("open", "resolved"):
            raise ValueError("invalid status")
        with self._db(write=True) as db:
            if _require_comment(db, doc_id, version, comment_id) != status:
                db.execute("UPDATE comments SET status=? WHERE id=?", (status, comment_id))
                _event(db, doc_id, version, status, comment_id, _now())
            return {"status": status}
