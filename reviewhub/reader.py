"""Build a constrained reading copy, never interpolate raw author markup."""
from base64 import b64encode
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re

_ROOT = Path(__file__).parent
_ART = {key: (_ROOT / (key + ".svg")).read_text(encoding="utf8") for key in ("guide", "topology")}
_SCRIPT = (_ROOT / "bridge.js").read_text(encoding="utf8")
_STYLE = (_ROOT / "article.css").read_text(encoding="utf8")


def _hash(text):
    return "sha256-" + b64encode(sha256(text.encode()).digest()).decode()


SCRIPT_HASH, STYLE_HASH = _hash(_SCRIPT), _hash(_STYLE)
_TAGS = set("""article section header footer aside div p span h1 h2 h3 h4 h5 h6 small b i u strong
em blockquote ul ol li dl dt dd pre code kbd br hr table caption thead tbody tr th td tfoot
details summary sub sup s mark figure figcaption img abbr cite time ins del main""".split())
_SKIP = set("head title script style iframe object template noscript svg xmp textarea".split())
_CLASSES = set("doc-hero doc-hero-kicker doc-hero-sub section-kicker callout callout-title "
               "equation eq-no eq-card eq-main eq-caption figure-card figure-caption table-wrap amber "
               "steps eyebrow network".split())


# Only presentation markup inside <math>. Never pass through embedded HTML,
# annotation-xml, links, arbitrary lengths or author styling.
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_MATH_TAGS = set("""semantics mrow mi mn mo mtext ms mspace mfrac msqrt mroot
msub msup msubsup munder mover munderover mmultiscripts mprescripts none
mtable mtr mtd mstyle mphantom""".split())
_MATH_ATTRS = {
    "display": {"inline", "block"},
    "form": {"prefix", "infix", "postfix"},
    "mathvariant": {"normal", "bold", "italic", "bold-italic", "double-struck",
                    "script", "fraktur", "sans-serif", "monospace"},
    **{name: {"true", "false"} for name in
       ("stretchy", "symmetric", "largeop", "movablelimits", "accent", "accentunder", "displaystyle")},
}


def _math_attrs(tag, attrs):
    for name, value in attrs.items():
        if value in _MATH_ATTRS.get(name, ()):
            yield f' {name}="{value}"'
        elif ((tag == "mspace" and name == "width") or
              (tag == "mo" and name in ("minsize", "maxsize"))):
            if re.fullmatch(r"(?:[0-9](?:\.[0-9]{1,4})?(?:em|ex)|[1-3]?[0-9]{1,2}%)", value or ""):
                yield f' {name}="{value}"'


class Reader(HTMLParser):
    def __init__(self, files=(), private=False):
        self.private = private
        self.files = {item['path']: (i,item) for i,item in enumerate(files)}
        super().__init__()
        self.output = []
        self.skip = []
        self.count = 0
        self.math = []
        self.block_math = False

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > 50000:
            raise ValueError("too many elements")
        # HTML allows the closing head tag to be omitted.
        if self.skip == ["head"] and (tag in _TAGS or tag in ("body", "math")):
            self.skip.clear()
        if tag in _SKIP or (self.skip and tag == self.skip[-1]):
            self.skip.append(tag)
        if self.skip:
            return
        if self.math or tag == "math":
            if self.math and tag not in _MATH_TAGS:
                if tag not in _VOID:
                    self.skip.append(tag)
                return
            data = dict(attrs)
            if tag == "math":
                self.block_math = data.get("display") == "block"
                if self.block_math:
                    self.output.append('<span class="math-block">')
            self.math.append(tag)
            self.output.append(f"<{tag}{''.join(_math_attrs(tag, data))}>")
            return
        if tag == "a":
            data = dict(attrs)
            path = data.get("href") or ""
            if "download" in data and path == "/install/reviewhub-skill.zip" and self.private:
                self.output.append('<button type="button" data-skill>↓ reviewhub-skill.zip</button> ')
            if "download" in data and path.startswith("attachments/") and path in self.files:
                index, item = self.files[path]
                self.output.append(f'<button type="button" data-download="{index}">'
                                   f'↓ {escape(path.split("/")[-1])} · {item["size"]:,} B</button> ')
        if tag not in _TAGS:
            return
        data = dict(attrs)
        attr = ""
        block = data.get("data-block-id") or data.get("id")
        if block and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", block):
            attr += f' data-block-id="{block}"'
        classes = sorted(_CLASSES.intersection((data.get("class") or "").split()))
        if classes:
            attr += ' class="' + " ".join(classes) + '"'
        if tag == "img":
            src = data.get("src") or ""
            alt = escape((data.get("alt") or "图像")[:250])
            if src.startswith("assets/") and src in self.files:
                index, _ = self.files[src]
                self.output.append(f'<img{attr} data-image="{index}" alt="{alt}">')
                return
            if not re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,[a-zA-Z0-9+/]+=*", src):
                self.output.append(f"<small>〔{alt} · 外部图片未载入〕</small>")
                return
            attr += f' src="{src}" alt="{alt}"'
        self.output.append(f"<{tag}{attr}>")
        if tag == "header" and data.get("data-illustration") in _ART and not getattr(self, "illustrated", False):
            self.illustrated = True
            self.output.append(_ART[data["data-illustration"]].strip())

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
        elif self.math:
            if tag == "math":
                # Close incomplete subexpressions before returning to HTML.
                while self.math:
                    self.output.append(f"</{self.math.pop()}>")
                if self.block_math:
                    self.output.append("</span>")
            elif tag == self.math[-1]:
                self.output.append(f"</{self.math.pop()}>")
        elif tag in _TAGS and tag not in _VOID:
            self.output.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.output.append(escape(data))


def frame(html, files=(), *, private=False):
    reader = Reader(files, private)
    try:
        reader.feed(html)
        reader.close()
        body = "".join(reader.output)
    except (ValueError, AssertionError, RecursionError):
        body = "<p>此文档结构过于复杂，无法安全预览。请简化 HTML 后发布新版本。</p>"
    csp = (f"default-src 'none'; script-src '{SCRIPT_HASH}'; style-src '{STYLE_HASH}'; "
           "img-src data: blob:; base-uri 'none'; form-action 'none'")
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
            f'<style>{_STYLE}</style><script>{_SCRIPT}</script></head>'
            f'<body>{body}</body></html>')
