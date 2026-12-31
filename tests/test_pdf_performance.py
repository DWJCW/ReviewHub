"""Small PDF reads and static assets must preserve the original byte/identity contract."""
import gzip
import http.client
import json
from hashlib import sha256
from pathlib import Path
import re
import tempfile
import zipfile
from unittest.mock import patch
import threading
import unittest

from reviewhub import server
from reviewhub.server import Hub, ROOT
from reviewhub.store import Store, PDF_CHUNK


class PDFPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = Store(Path(cls.temp.name) / "hub.db")
        cls.pdf = b"%PDF-1.7\n" + bytes(range(256)) * (PDF_CHUNK // 256 + 2) + b"\n%%EOF"
        cls.hub = Hub(cls.store, 0)
        cls.thread = threading.Thread(target=cls.hub.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = "rh_local_%d=%s" % (cls.hub.server_port, cls.hub.sessions.redeem(
            cls.hub.origin, cls.hub.sessions.issue(cls.hub.origin)))
        for version, data in enumerate((cls.pdf, cls.pdf.replace(b"%PDF-1.7", b"%PDF-1.6", 1)), 1):
            token = cls.store.start_pdf(len(data))["token"]
            for i in range(0, len(data), PDF_CHUNK):
                cls.store.put_pdf(token, i // PDF_CHUNK, data[i:i + PDF_CHUNK])
            cls.store.finish_pdf(token, "PDF " + str(version), "default", "pdf", version - 1)
        cls.store.comment("pdf", 1, {"blockId":"pdf:1:0", "exact":"abc"}, "old note", "edit")

    @classmethod
    def tearDownClass(cls):
        cls.hub.shutdown()
        cls.hub.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def request(self, path, headers=None):
        conn = http.client.HTTPConnection(self.hub.host, timeout=5)
        try:
            conn.request("GET", path, headers={"Cookie": self.cookie, **(headers or {})})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def test_small_reads_cross_storage_boundary_and_keep_versions(self):
        path = "/api/docs/pdf/pdf/1/content"
        for start, end in ((0, 131071), (PDF_CHUNK - 10, PDF_CHUNK + 29),
                           (len(self.pdf)-10, len(self.pdf)+100)):
            status, headers, data = self.request(path, {"Range": f"bytes={start}-{end}", "Accept-Encoding": "gzip"})
            stop = min(end + 1, len(self.pdf))
            self.assertEqual(status, 206)
            self.assertEqual(headers["content-range"], f"bytes {start}-{stop-1}/{len(self.pdf)}")
            self.assertEqual(headers["accept-ranges"], "bytes")
            self.assertEqual(headers["etag"], '"' + sha256(self.pdf).hexdigest() + '"')
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertNotIn("content-encoding", headers)
            self.assertEqual(int(headers["content-length"]), len(data))
            self.assertEqual(data, self.pdf[start:stop])
        self.assertEqual(self.request("/api/docs/pdf/pdf/2/content", {"Range":"bytes=0-7"})[2], b"%PDF-1.6")
        self.assertEqual(self.request("/api/docs/pdf/pdf/1/0")[2], self.pdf[:PDF_CHUNK])
        old = json.loads(self.request("/api/docs/pdf?version=1")[2])
        self.assertEqual(old["pdf"]["chunk"], PDF_CHUNK)
        self.assertEqual(old["pdf"]["sha256"], sha256(self.pdf).hexdigest())
        self.assertEqual(len(old["comments"]), 1)
        self.assertEqual(self.request("/api/docs/pdf/pdf/99/content", {"Range":"bytes=0-7"})[0],404)
        self.assertEqual(self.request(path, {"Range":"bytes=0-7", "Cookie":""})[0],401)
        self.assertEqual(self.request(path, {"Range":"bytes=0-7", "Sec-Fetch-Site":"cross-site"})[0],403)

    def test_range_limits(self):
        path = "/api/docs/pdf/pdf/1/content"
        for value in ("", "bytes=0-", "bytes=-5", "bytes=0-1,4-5", "items=0-1", "bytes=-1-2", "bytes=0-9999999999999"):
            self.assertEqual(self.request(path, {"Range":value})[0],400, value)
        for value in (f"bytes={len(self.pdf)}-{len(self.pdf)+1}", "bytes=5-3", f"bytes=0-{PDF_CHUNK}"):
            status, h, _ = self.request(path, {"Range":value})
            self.assertEqual(status,416,value)
            self.assertEqual(h["content-range"], f"bytes */{len(self.pdf)}")

    def test_versioned_static_assets_only_cache_and_negotiate_gzip(self):
        status, h, index = self.request("/", {"Accept-Encoding":"gzip"})
        self.assertEqual(status,200)
        self.assertEqual(h["cache-control"],"no-store")
        self.assertEqual(h["content-encoding"],"gzip")
        index = gzip.decompress(index)
        match = re.search(rb'src="(/assets/[0-9a-f]{16}/app\.js)"',index)
        self.assertIsNotNone(match)
        app_path = match[1].decode()
        for path, file in ((app_path,"app.js"), (app_path.replace("app.js","pdfjs/pdf.worker.min.mjs"),"pdfjs/pdf.worker.min.mjs")):
            status, h, z = self.request(path, {"Accept-Encoding":"br, gzip;q=1"})
            self.assertEqual(status,200)
            self.assertEqual(h["cache-control"],"private, max-age=31536000, immutable")
            self.assertEqual(h["vary"],"Accept-Encoding")
            self.assertEqual(h["content-encoding"],"gzip")
            raw = (ROOT/file).read_bytes()
            self.assertEqual(gzip.decompress(z),raw)
            self.assertLess(len(z), len(raw)//2)
            status, h, b = self.request(path, {"Accept-Encoding":"gzip;q=0, *;q=1"})
            self.assertEqual(status,200)
            self.assertNotIn("content-encoding",h)
            self.assertEqual(h["vary"],"Accept-Encoding")
            self.assertEqual(b, raw)
        for path in ("/app.js","/api/docs","/api/docs/pdf","/api/docs/pdf/pdf/1/0"):
            self.assertEqual(self.request(path)[1]["cache-control"],"no-store")
        self.assertEqual(self.request("/assets/"+"0"*16+"/app.js")[0],404)
        self.assertEqual(self.request(app_path.replace("app.js","../api/docs/pdf"))[0],404)

    def test_immutable_build_survives_files_changing_before_first_request(self):
        # Deployment may fast-forward the checkout before restarting the old
        # process. A previously advertised URL must never serve newer bytes.
        _, _, index = self.request("/")
        prefix = re.search(rb'src="(/assets/[0-9a-f]{16})/app\.js"', index)[1].decode()
        original = (ROOT/"pdf.js").read_bytes()
        with zipfile.ZipFile(ROOT/"pdfjs/resources.zip") as resources:
            name = next(name for name in resources.namelist() if name.endswith(".bcmap"))
            cmap = resources.read(name)
        with tempfile.TemporaryDirectory() as folder:
            new_root = Path(folder)
            (new_root/"pdfjs").mkdir()
            (new_root/"pdf.js").write_bytes(b"// newer asset")
            with zipfile.ZipFile(new_root/"pdfjs/resources.zip","w") as resources:
                resources.writestr(name,b"new resource")
            server._static_payload.cache_clear()
            try:
                with patch.object(server,"ROOT",new_root):
                    status, _, body = self.request(prefix+"/pdf.js")
                    self.assertEqual((status, body),(200,original))
                    status, _, body = self.request(prefix+"/pdfjs/"+name)
                    self.assertEqual((status, body),(200,cmap))
            finally:
                server._static_payload.cache_clear()
