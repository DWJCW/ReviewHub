import base64
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from reviewhub.reader import frame
from reviewhub.server import Hub
from reviewhub.store import Store


class TestHub(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.store = Store(cls.data / 'hub.sqlite3')
        cls.store.publish("hello", "安全阅读", "<p>hello</p>", 0)
        cls.hub = Hub(cls.store, 0)
        cls.thread = threading.Thread(target=cls.hub.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = "rh_local_%d=%s" % (cls.hub.server_port, cls.hub.sessions.redeem(
            cls.hub.origin, cls.hub.sessions.issue(cls.hub.origin)))

    @classmethod
    def tearDownClass(cls):
        cls.hub.shutdown()
        cls.hub.server_close()
        cls.thread.join()
        cls.tmp.cleanup()

    def request(self, path="/api/docs", payload=None, **headers):
        conn = http.client.HTTPConnection(self.hub.host, timeout=5)
        h = {"Cookie":self.cookie, **headers}
        if payload is None:
            conn.request("GET", path, headers=h)
        else:
            h.setdefault("Origin", self.hub.origin)
            h.setdefault("Content-Type", "application/json")
            conn.request("POST", path, body=payload if isinstance(payload,bytes) else json.dumps(payload), headers=h)
        response = conn.getresponse()
        content = response.read()
        if response.getheader("Content-Type").startswith("application/json"):
            content = json.loads(content)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
        conn.close()
        return response.status, content

    def test_pdf_parts_and_limits(self):
        start = "/api/pdf/start"
        for size in (0, -1, True, 200*1024**2+1):
            self.assertEqual(self.request(start, {"size":size})[0], 400)
        self.assertEqual(self.request(start, {"size":200*1024**2})[0], 200)
        data = b"%PDF-1.7\n%%EOF"
        token = self.request(start, {"size":len(data)})[1]["token"]
        part = "/api/pdf/" + token + "/0"
        headers = {"Content-Type":"application/octet-stream"}
        job = dict(token=token, title="PDF", workspace="default", doc_id="pdf-test", base_version=0)
        finish = "/api/pdf/finish"
        self.assertEqual(self.request(part, bytes(len(data)), **headers)[0], 400)
        self.assertEqual(self.request(finish, job)[0], 400)
        self.assertEqual(self.request(part, data, **headers)[0], 200)
        self.assertEqual(self.request(finish, job)[0], 200)
        self.assertEqual(self.request(part, data, **headers)[0], 404)
        self.assertEqual(self.request("/api/docs/pdf-test/pdf/1/0"), (200, data))
        self.assertEqual(self.request("/api/docs/pdf-test/pdf/2/0")[0], 404)
        self.assertEqual(self.request("/api/docs/pdf-test/pdf/1/0", Cookie="")[0], 401)
        next_token = self.request(start, {"size":len(data)})[1]["token"]
        self.request("/api/pdf/"+next_token+"/0", data, **headers)
        self.assertEqual(self.request(finish, dict(job,token=next_token,title="v2"))[0], 409)

    def cli(self, *args, expect=0):
        run = subprocess.run([sys.executable, "-m", "reviewhub", "--data", str(self.data),
                              *map(str,args)], capture_output=True, timeout=20)
        self.assertEqual(run.returncode, expect, run.stderr)
        return run.stdout

    def test_access_boundaries(self):
        self.assertEqual(self.hub.server_address[0], "127.0.0.1")
        self.assertEqual(self.request(Cookie="")[0], 401)
        self.assertEqual(self.request(Host="other.invalid")[0], 403)
        self.assertEqual(self.request(Origin="null")[0], 403)
        self.assertEqual(self.request(**{"Sec-Fetch-Site":"cross-site"})[0], 403)
        self.assertEqual(self.request('/api/docs/hello/comments', {}, Origin="null")[0], 403)
        for path in ("/api/ask-ai", "/api/publish", "/../reviewhub/store.py", "/api/docs/hello/../../", "/api/docs/hello?version=0"):
            self.assertEqual(self.request(path)[0], 404)
        self.assertNotIn(self.cookie.encode(), self.request("/",Cookie="")[1])
        self.assertNotIn("html",self.request("/api/docs/hello")[1])

    def test_activation_replay_and_revoke(self):
        code = self.hub.sessions.issue(self.hub.origin)
        auth = {"Authorization": "Bearer " + code, "Cookie": ""}
        self.assertEqual(self.request("/api/session", {}, **auth)[0], 200)
        self.assertEqual(self.request("/api/session", {}, **auth)[0], 401)
        self.assertEqual(self.request(**auth)[0], 401)
        fresh = self.hub.sessions.redeem(self.hub.origin, self.hub.sessions.issue(self.hub.origin))
        cookie = "rh_local_%d=%s" % (self.hub.server_port, fresh)
        self.assertEqual(self.request(Cookie=cookie)[0], 200)
        self.assertEqual(self.request("/api/logout", {}, Cookie=cookie)[0], 200)
        self.assertEqual(self.request(Cookie=cookie)[0], 401)

    def test_reject_malformed(self):
        path = "/api/docs/hello/comments"
        data = dict(version=1, body="question", tag="question", request_id="a")
        for invalid in ([],{},{"version":True},dict(data,audio={"mime":"audio/wav","data":"!!!"}),
                        dict(data,anchor={"path":"/"}),dict(data, request_id=None)):
            self.assertEqual(self.request(path,invalid)[0],400)
        self.assertEqual(self.request(path,data,**{"Content-Type":"text/plain"})[0],400)

    def test_edit_recordings_in_place(self):
        root = "/api/docs/hello/"
        def clip(value):
            return {"mime": "audio/ogg", "data": base64.b64encode(b"OggS"+value).decode()}

        post = dict(version=1, tag="question", body="a", request_id="multi",
                    recordings=[clip(b"1"), clip(b"2")])
        code, item = self.request(root+"comments", post)
        self.assertEqual(code, 200)
        first, second = item["recordings"]
        self.assertEqual(item["audio"], first)
        ref = dict(version=1, comment_id=item["id"])
        edit = dict(ref, request_id="change", body="  b  ", expected_edit=0,
                    remove=[first["id"]], recordings=[clip(b"3")])
        self.assertEqual(self.request(root+"edit", edit, Cookie="")[0], 401)
        self.assertEqual(self.request(root+"edit", edit, Origin="null")[0], 403)
        self.assertEqual(self.request(root+"edit", dict(edit, version=2))[0], 404)
        for bad in (dict(edit, tag="edit"), dict(edit, expected_edit=False), dict(edit, remove=None),
                    dict(edit, recordings=[{}]), dict(edit, recordings=None), dict(edit, request_id="")):
            self.assertEqual(self.request(root+"edit", bad)[0], 400)
        self.assertEqual(self.request(root+"edit", dict(edit, remove=["foreign"]))[0], 409)
        self.assertEqual(self.request("/api/audio/"+first["id"])[0], 200)
        status, result = self.request(root+"edit", edit)
        self.assertEqual(status, 200)
        self.assertEqual(self.request(root+"edit", edit), (200, result))
        self.assertEqual(self.request(root+"edit", dict(edit, body="another"))[0], 409)
        self.assertEqual(self.request(root+"edit", dict(edit, request_id="stale"))[0], 409)
        self.assertEqual((result["id"], result["body"], result["audio"]), (item["id"], "b", second))
        self.assertEqual(self.request("/api/audio/"+first["id"])[0], 404)
        self.assertEqual([self.store.audio(a["id"])[1] for a in result["recordings"]],
                         [b"OggS2", b"OggS3"])
        delete = dict(ref, expected_last_reply=None)
        self.assertEqual(self.request(root+"delete", delete)[0], 409)
        self.assertEqual(self.request(root+"delete", dict(delete, expected_edit=result["edit_id"]))[0], 200)
        for a in result["recordings"]:
            self.assertEqual(self.request("/api/audio/"+a["id"])[0], 404)

    def test_voice_and_thread_and_consistent_snapshot(self):
        root = "/api/docs/hello/"
        data = "UklGRgAAAABXQVZF"
        obj = dict(version=1, tag="question", anchor={"exact":"hello"}, request_id="http1",
                   audio={"mime":"audio/wav","data":data})
        code, item = self.request(root+"comments",obj)
        self.assertEqual(code,200)
        self.assertEqual(item,self.request(root+"comments",obj)[1])
        self.assertEqual(self.request(root+"comments",dict(obj,body="changed"))[0],409)
        audio = "/api/audio/"+item["audio"]["id"]
        self.assertEqual(self.request(audio,Cookie="")[0],401)
        self.assertEqual(self.request(audio),(200,base64.b64decode(data)))
        ref = dict(version=1,comment_id=item["id"])
        _, reply = self.request(root+"replies",dict(ref,author="agent",body="OK",request_id="http2"))
        self.assertEqual(reply["author"],"user")
        self.assertEqual(self.request(root+"status",dict(ref,status="resolved"))[1]["status"],"resolved")
        self.assertEqual(self.request("/api/docs/hello?version=1")[1]["comments"][0]["status"],"resolved")
        self.assertEqual(self.request(root+"tag",dict(ref,tag="unknown"))[0],400)
        for tag in ("discuss", "delete", "edit", "question"):
            self.assertEqual(self.request(root+"tag",dict(ref,tag=tag)),(200,{"tag":tag}))
            saved = self.request("/api/docs/hello?version=1")[1]["comments"][0]
            self.assertEqual((saved["tag"],saved["status"],saved["replies"]), (tag,"resolved",[reply]))
        target = self.data/"snapshot.db"
        self.cli("backup",target)
        self.cli("backup",target,expect=1)
        self.assertEqual(target.stat().st_mode & 0o077,0)
        copy = Store(target)
        self.assertEqual(copy.get("hello"),self.store.get("hello"))
        self.assertEqual(copy.audio(item["audio"]["id"]),self.store.audio(item["audio"]["id"]))
        file = self.data/"pkt.json"
        self.cli("packet","hello",1,item["id"],"agy",file)
        self.assertEqual(json.loads(file.read_text())["params"]["prompt"][1]["data"],data)
        self.cli("packet","hello",1,item["id"],"agy",file,expect=1)
        self.assertEqual(file.stat().st_mode & 0o077,0)

        remove = dict(ref, expected_last_reply=reply["id"])
        self.assertEqual(self.request(root+"delete",remove,Cookie="")[0],401)
        self.assertEqual(self.request(root+"delete",remove,Origin="null")[0],403)
        self.assertEqual(self.request(root+"delete",ref)[0],400)
        self.assertEqual(self.request(root+"delete",dict(remove,version=2))[0],404)
        self.assertEqual(self.request(root+"delete",dict(remove,expected_last_reply=None))[0],409)
        self.assertEqual(self.request(audio)[0],200)
        self.assertEqual(self.request(root+"delete",remove),(200,{"id":item["id"]}))
        self.assertEqual(self.request(audio)[0],404)
        self.assertEqual(self.request(root+"comments",obj)[0],409)
        self.assertEqual(self.store.get("hello")["comments"],[])


class ReaderTests(unittest.TestCase):
    def test_rebuild_inert_document(self):
        body = frame('''<head><meta http-equiv="refresh" content="0;url=bad"><title>BAD</title></head>
          <p data-block-id="s1" onclick="BAD">可见</p><script>BAD</script><style>BAD</style>
          <iframe src="BAD"></iframe><svg><foreignObject>BAD</foreignObject></svg>
          <form action="BAD"><input value="BAD"></form><img src="file:///BAD">
          <a href="BAD">保留文字</a>&lt;script&gt;字面量''')
        self.assertNotIn("BAD",body)
        self.assertEqual(body.count("<script>"),1)
        self.assertIn("保留文字",body)
        self.assertIn('&lt;script&gt;', body)
        self.assertIn('data-block-id="s1"', body)
        self.assertIn("default-src 'none'",body)

    def test_mathml_inline_and_numbered_display(self):
        body = frame('''<head><meta charset="utf-8"><math display="inline"><mi>x</mi></math>
          <div class="equation" id="eq-1"><math display="block"><semantics><mrow>
          <msub><mi mathvariant="normal">a</mi><mn>1</mn></msub><mo>=</mo>
          <mfrac><mi>x</mi><msqrt><mi>y</mi></msqrt></mfrac><mspace width="0.167em"/>
          <mo stretchy="true" minsize="120%">)</mo></mrow>
          <annotation encoding="application/x-tex">duplicate</annotation>
          </semantics></math><span class="eq-no">(1)</span></div>''')
        self.assertIn('<math display="inline"><mi>x</mi></math>', body)
        self.assertIn('<div data-block-id="eq-1" class="equation"><span class="math-block">'
                      '<math display="block"><semantics><mrow>', body)
        self.assertIn('<msub><mi mathvariant="normal">a</mi><mn>1</mn></msub>', body)
        self.assertIn('<mfrac><mi>x</mi><msqrt><mi>y</mi></msqrt></mfrac>', body)
        self.assertIn('<mspace width="0.167em"></mspace>', body)
        self.assertIn('<mo stretchy="true" minsize="120%">)</mo>', body)
        self.assertNotIn('duplicate', body)
        self.assertIn('</math></span><span class="eq-no">(1)</span>', body)

    def test_mathml_isolated_from_html(self):
        body = frame('''<mi>outside</mi><math xmlns="BAD" display="BAD" onclick="BAD">
          <semantics><mi href="BAD" xlink:href="BAD" style="BAD">&lt;x&gt;</mi>
          <annotation-xml encoding="text/html"><div>BAD</div><math><mi>BAD</mi></math>
          </annotation-xml></semantics><mtext><img src="BAD"><span>BAD</span></mtext>
          <a href="/install/reviewhub-skill.zip" download>BAD</a>
          <script>BAD</script><svg><title>BAD</title></svg>
          <mspace width="999em"/><mo stretchy='true" onclick="BAD'>+</mo>
          <mrow><mi>z</math><p>after</p>''', private=True).split("<body>")[1]
        self.assertNotIn('<button', body)
        self.assertNotIn('BAD', body)
        self.assertNotIn('<mi>outside', body)
        self.assertIn('<mi>&lt;x&gt;</mi>', body)
        self.assertIn('<mspace></mspace><mo>+</mo>', body)
        self.assertIn('<mrow><mi>z</mi></mrow></math><p>after</p>', body)

    def test_optional_head_close(self):
        self.assertIn("<p>content</p>", frame("<head><title>title</title><body><p>content</p>"))
        self.assertIn("<p>body", frame("<head><meta charset=utf-8><p>body"))

    def test_truncated_bom(self):
        from reviewhub.__main__ import read_html
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"too-big.html"
            path.write_bytes(b"\xef\xbb\xbf"+b"x"*(10*1024**2))
            with self.assertRaises(ValueError):
                read_html(path)


class BootstrapTests(unittest.TestCase):
    def test_start_seeds_only_empty_library(self):
        from unittest.mock import patch
        from reviewhub.__main__ import main
        with tempfile.TemporaryDirectory() as d, patch("reviewhub.server.run") as run, \
                patch.object(sys, "argv", ["reviewhub", "--data", d, "start"]):
            main()
            run.assert_called_once()
            self.assertEqual(run.call_args.kwargs, {"launch":True})
            store = run.call_args.args[0]
            self.assertEqual({x["id"] for x in store.list_docs()}, {"architecture","first-review"})
            self.assertIn('class="network"',frame(store.get("architecture")["html"]))
            store.publish("first-review", "我的修改", "<p>新版</p>", 1)
            main()
            self.assertEqual(store.get("first-review")["version"],2)
