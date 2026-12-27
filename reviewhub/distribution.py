"""Deterministic, allowlisted client archive. No database, host settings or credentials."""
from functools import lru_cache
from hashlib import sha256
from html import escape
from io import BytesIO
from pathlib import Path
import zipfile

from .gateway import _HOST

BASE = Path(__file__).resolve().parent.parent
FILES = ['reviewhub/'+name+'.py' for name in ('__init__','client','agent_cli','agent_mcp',
         'resources','mcp','store','native','dispatch','setup_agent')] + ['LICENSE','skill/SKILL.md','skill/agents/openai.yaml']


def _host(origin):
    # Origin belongs to the authenticated Gateway, never a caller-provided URL.
    host = origin.removeprefix("https://")
    if origin != "https://" + host or not _HOST.fullmatch(host):
        raise ValueError("Invalid private origin")
    return host


def _render(name, host):
    return (BASE/name).read_bytes().replace(b"@REVIEWHUB_HOST@", host.encode("ascii"))


@lru_cache(maxsize=1)
def package(origin):
    host = _host(origin)
    data=BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        def add(name,source):
            entry=zipfile.ZipInfo(name, date_time=(2026,1,1,0,0,0))
            entry.external_attr=0o600 << 16
            z.writestr(entry,source,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
        add('__main__.py', '''import sys
if sys.version_info<(3,11): raise SystemExit("ReviewHub needs Python 3.11+")
from reviewhub.agent_cli import main
main()
''')
        for name in FILES:
            add(name,_render(name, host))
    return data.getvalue()


def payload(page, origin):
    host = _host(origin)
    if page == '/install/skill':
        return _render('skill/SKILL.md', host),'text/plain; charset=utf-8'
    blob=package(origin)
    if page == '/install/reviewhub-skill.zip':
        data = BytesIO()
        with zipfile.ZipFile(BytesIO(blob)) as app, zipfile.ZipFile(data, 'w') as archive:
            for name in FILES:
                if name.startswith('skill/'):
                    entry = zipfile.ZipInfo('reviewhub/' + name.removeprefix('skill/'))
                    archive.writestr(entry, app.read(name), compress_type=zipfile.ZIP_DEFLATED)
        return data.getvalue(), 'application/zip'
    if page == '/install/reviewhub.pyz':
        return blob,'application/octet-stream'
    digest=sha256(blob).hexdigest()
    if page == '/install/reviewhub.sha256':
        return digest.encode(), 'text/plain; charset=utf-8'
    command=f'''(
  set -eu
  d="$(mktemp -d)"
  file="$d/reviewhub.pyz"
  curl --noproxy {host} -fsS --max-time 45 '{origin}/install/reviewhub.pyz' -o "$file"
  python3 -I -c 'import hashlib,sys,pathlib;sys.exit(0 if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest()==sys.argv[2] else "SHA-256 mismatch")' "$file" {digest}
  python3 -I "$file" install
  python3 -I "$HOME/.local/share/reviewhub-agent/reviewhub.pyz" doctor
)'''
    source=_render('reviewhub/static/install.html', host).decode('utf-8')
    return source.replace('@HASH@',digest).replace('@COMMAND@',escape(command,quote=False)).encode(),'text/html; charset=utf-8'
