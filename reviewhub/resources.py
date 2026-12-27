"""Explicit publication roots. Never crawl the project or unpack attachments."""
from hashlib import sha256
from html.parser import HTMLParser
import re

MAX_FILE = 16 * 1024**2
MAX_TOTAL = 100 * 1024**2
MAX_COUNT = 200


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = {}

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == 'img':
            path, root = data.get('src'), 'assets/'
        elif tag == 'a' and 'download' in data:
            path, root = data.get('href'), 'attachments/'
        else:
            return
        if not path or not path.startswith(root):
            return
        if (len(path.encode()) > 512 or len(self.paths) >= MAX_COUNT and path not in self.paths
                or any(not re.fullmatch(r'[\w -][\w .()-]*', part) or part.endswith((' ', '.'))
                       for part in path.split('/'))):
            raise ValueError(f'Invalid resource path or too many files: {path[:100]}')
        self.paths[path] = None


def references(html):
    parser = References()
    parser.feed(html)
    parser.close()
    return list(parser.paths)


def image_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'RIFF') and data[8:16] in (b'WEBPVP8 ', b'WEBPVP8L', b'WEBPVP8X'):
        return 'image/webp'
    raise ValueError('Expected PNG, JPEG or WebP')


def collect(directory, html):
    total = 0
    for name in references(html):
        path = directory
        for part in name.split('/'):
            path = path / part
            if path.is_symlink():
                raise ValueError(f'不支持符号链接：{name}')
        if not path.is_file():
            raise ValueError(f'缺少资源：{name}')
        with path.open('rb') as stream:
            data = stream.read(MAX_FILE + 1)
        total += len(data)
        if not 0 < len(data) <= MAX_FILE or total > MAX_TOTAL:
            raise ValueError(f'资源不能为空，单个限 16 MiB，合计限 100 MiB：{name}')
        if name.startswith('assets/'):
            image_type(data)
        yield name, sha256(data).hexdigest(), data
