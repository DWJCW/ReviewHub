"""Optional reader-only voice previews. Never join these into review snapshots."""

import json
from html.parser import HTMLParser
import re
import subprocess

from .reader import Reader


def setup(store):
    with store._db(write=True) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS voice_previews (
            audio_id TEXT PRIMARY KEY REFERENCES attachments(id) ON DELETE CASCADE,
            transcript TEXT, seconds REAL, attempts INTEGER NOT NULL, retry_at INTEGER NOT NULL
        )"""
        )


def previews(store, doc_id, version):
    with store._db() as db:
        rows = db.execute(
            """SELECT a.id,p.transcript,p.seconds,p.attempts
            FROM comments c JOIN attachments a ON a.comment_id=c.id
            LEFT JOIN voice_previews p ON p.audio_id=a.id
            WHERE c.doc_id=? AND c.version=?""",
            (doc_id, version),
        )
        return {
            aid: ({"text": text, "seconds": seconds} if text else {"pending": (attempts or 0) < 3})
            for aid, text, seconds, attempts in rows
        }


class _Paragraphs(HTMLParser):
    """Keep DOM text offsets intact, including whitespace around inline markup."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.ends = [0]
        self.size = 0

    def handle_data(self, data):
        self.parts.append(data)
        self.size += len(data)

    def handle_starttag(self, tag, attrs):
        blocks = {"p", "li", "div", "section", "blockquote", "pre", "tr", "h1", "h2",
                  "h3", "h4", "h5", "h6", "br", "figcaption"}
        if tag in blocks and self.ends[-1] < self.size:
            self.ends.append(self.size)


    def handle_endtag(self, tag):
        self.handle_starttag(tag, ())


def _window(left, selected, right):
    # Prevent special tokens from turning article text into chat template markup.
    left, selected, right = (
        " ".join(s.split()).replace("<|", "＜|").replace("<asr_text>", "＜asr_text＞")
        for s in (left, selected, right)
    )
    if not selected:
        return ""
    if len(selected) >= 1000:
        return selected[:1000]
    room = max(0, 998 - len(selected))
    before = min(len(left), max(room // 2, room - len(right)))
    return "\n".join(filter(None, (left[-before:] if before else "", selected, right[: room - before])))


def context(html, anchor, page_text=None):
    """Prefer the selected span and its own paragraph, plus a neighbor on each side."""
    exact = anchor["exact"]
    prefix, suffix = anchor.get("prefix", ""), anchor.get("suffix", "")
    fallback = _window(prefix, exact, suffix)
    if not exact.strip() or len(exact.strip()) >= 1000:
        return fallback
    if page_text is not None:
        # PDF.js and Poppler may insert different spaces and line breaks.
        flat = re.sub(r"\s+", "", page_text)
        needle = re.sub(r"\s+", "", exact)
        pos = flat.find(needle)
        if pos < 0 or flat.find(needle, pos + 1) >= 0:
            return fallback
        offsets = [m.start() for m in re.finditer(r"\S", page_text)]
        l, r = offsets[pos], offsets[pos + len(needle) - 1] + 1
        return _window(
            "\n".join(page_text[:l].split("\n\n")[-2:]),
            exact,
            "\n".join(page_text[r:].split("\n\n")[:2]),
        )
    reader = Reader()
    try:
        reader.feed(html)
        reader.close()
        paras = _Paragraphs()
        paras.feed("".join(reader.output))
        paras.close()
    except (AssertionError, ValueError, RecursionError):
        return fallback
    text = "".join(paras.parts)
    for query, offset in ((prefix + exact + suffix, len(prefix)), (exact, 0)):
        at = text.find(query)
        if at >= 0 and text.find(query, at + 1) < 0:
            break
    else:
        return fallback
    start = at + offset
    end = start + len(exact)
    spans = [(a, b) for a, b in zip(paras.ends, paras.ends[1:] + [len(text)]) if text[a:b].strip()]
    first = next((i for i, (_, b) in enumerate(spans) if b > start), None)
    last = next((i for i, (a, _) in reversed(list(enumerate(spans))) if a < end), None)
    if first is None or last is None:
        return fallback
    # Preserve word boundaries between adjacent HTML blocks without modifying
    # the original offsets used to disambiguate the selected range.
    left = text[spans[first][0] : start]
    right = text[end : spans[last][1]]
    if first:
        a, b = spans[first - 1]
        left = text[a:b] + " " + left
    if last + 1 < len(spans):
        a, b = spans[last + 1]
        right += " " + text[a:b]
    return _window(left, exact, right)


def _pdf_page(store, doc, version, block):
    match = re.fullmatch(r"pdf:([1-9][0-9]{0,5}):[0-9]+", block)
    if not match:
        return None
    with store._db() as db:
        data = b"".join(
            row[0]
            for row in db.execute(
                """SELECT content FROM pdf_files
            JOIN pdf_parts USING(token) WHERE doc_id=? AND version=? ORDER BY part""",
                (doc, version),
            )
        )
    if not data:
        return None
    page = match[1]
    try:
        proc = subprocess.run(
            ["/usr/bin/pdftotext", "-f", page, "-l", page, "-", "-"],
            input=data,
            capture_output=True,
            timeout=12,
            env={},
        )
        return proc.stdout.decode("utf8", "replace") if not proc.returncode else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def pending(store, now):
    with store._db() as db:
        row = db.execute(
            """SELECT a.id,c.doc_id,c.version,c.anchor,r.html
            FROM attachments a JOIN comments c ON c.id=a.comment_id
            JOIN revisions r ON r.doc_id=c.doc_id AND r.version=c.version
            LEFT JOIN voice_previews p ON p.audio_id=a.id
            WHERE p.audio_id IS NULL OR (p.attempts < 3 AND p.transcript IS NULL AND p.retry_at <= ?)
            ORDER BY a.rowid DESC LIMIT 1""",
            (now,),
        ).fetchone()
    if row:
        aid, doc, version, anchor, html = row
        return aid, doc, version, json.loads(anchor), html


def process(store, job, transcribe, now):
    aid, doc, version, anchor, html = job
    try:
        page = _pdf_page(store, doc, version, anchor.get("blockId", ""))
        hint = context(html, anchor, page)
        mime, data = store.audio(aid)
        text, seconds = transcribe(mime, data, hint)
        if not text.strip() or len(text) > 32000:
            raise ValueError("Invalid preview")
    except Exception as exc:
        print("Voice preview failed:", type(exc).__name__, flush=True)
        text = seconds = None
    with store._db(write=True) as db:
        # The comment might have been deleted while the model was running.
        db.execute(
            """INSERT INTO voice_previews(audio_id,transcript,seconds,attempts,retry_at)
            SELECT id,?,?,1,? FROM attachments WHERE id=?
            ON CONFLICT(audio_id) DO UPDATE SET transcript=excluded.transcript,
            seconds=excluded.seconds, attempts=attempts+1,retry_at=excluded.retry_at
            WHERE transcript IS NULL""",
            (text, seconds, now + 60, aid),
        )
