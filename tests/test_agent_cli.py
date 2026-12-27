"""Offline CLI integration with a real argument parser, private cache and temporary store."""
from contextlib import chdir, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from reviewhub import agent_api, agent_cli
from reviewhub.client import Client, ORIGIN
from reviewhub.store import Store


class ProjectCLITests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp).resolve()
        self.project = self.home / "研究项目"
        self.project.mkdir()
        self.enterContext(chdir(self.project))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.enterContext(patch("reviewhub.client.HTTPSConnection", side_effect=AssertionError("offline")))
        self.store = Store(self.home / "hub.sqlite3")
        self.requests = []
        self.client = Client(root=self.home / "private", transport=self.transport)
        self.enterContext(patch.object(agent_cli, "Client", return_value=self.client))
        self.addCleanup(os.umask, os.umask(0o077))

    def transport(self, path, payload=None):
        self.requests.append((path, payload))
        if path == "/api/pdf/start":
            return self.store.start_pdf(**payload)
        if path == "/api/pdf/finish":
            return self.store.finish_pdf(**payload)
        if path.startswith("/api/pdf/"):
            _, _, _, token, part = path.split("/")
            self.store.put_pdf(token, int(part), payload)
            return {"ok": True}
        if path.startswith("/api/docs/"):
            _, _, _, doc_id, kind, version, part = path.split("/")
            if kind == 'files':
                return "application/octet-stream", self.store.resource(doc_id, int(version), part)
            self.assertEqual(kind, 'pdf')
            return "application/octet-stream", self.store.pdf_part(doc_id, int(version), int(part))
        if path.startswith("/api/audio/"):
            self.assertIsNone(payload)
            return self.store.audio(path.removeprefix("/api/audio/"))
        self.assertTrue(path.startswith("/api/agent/"))
        return agent_api.run(self.store, path.removeprefix("/api/agent/"), payload, ORIGIN)

    def cli(self, *args, exit_code=None):
        output = io.StringIO()
        with patch.object(sys, "argv", ["reviewhub.pyz", *args]), redirect_stdout(output):
            if exit_code is None:
                agent_cli.main()
            else:
                with self.assertRaises(SystemExit) as error:
                    agent_cli.main()
                self.assertEqual(error.exception.code, exit_code)
        return json.loads(output.getvalue())

    def file(self, relative, content):
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_pdf_publish_and_pull(self):
        self.cli("bind", "default")
        source = Path("论文.pdf")
        data = b"%PDF-1.7\n" + bytes(1048576) + b"%%EOF"
        source.write_bytes(data)
        self.cli("publish", source.name, "--id", "paper")
        self.cli("publish", source.name)
        self.assertEqual(self.store.get("paper")["versions"], [1])
        anchor = {"exact": "测试", "blockId": "pdf:2:17"}
        self.store.comment("paper", 1, anchor, "请核对", "question")
        source.write_bytes(data.replace(b"1.7", b"1.6"))
        self.cli("publish", source.name)
        self.assertEqual(self.store.get("paper")["versions"], [1,2])
        review = self.client.call("pull_review", workspace="default", doc_id="paper", version=1)
        self.assertEqual(Path(review["source"]).read_bytes(), data)
        self.assertEqual(self.store.get("paper",1)["comments"][0]["anchor"]["blockId"], "pdf:2:17")
        self.assertFalse(self.store.get("paper",2)["comments"])

    def test_bind_inherits_from_parent_until_repo_boundary(self):
        self.assertIsNone(self.cli("where")["workspace"])
        with self.assertRaises(SystemExit):
            self.cli("sync")
        with self.assertRaises(SystemExit):
            self.cli("bind", "papers")
        info = self.cli("bind", "papers", "--create", "论文")
        self.assertEqual(info["project"], str(self.project))
        self.assertEqual(info["workspace"], "papers")
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual(self.cli("bind", "papers"), info)
        child = self.project / "child"
        child.mkdir()
        with chdir(child):
            self.assertEqual(self.cli("where")["project"], str(self.project))
            (child / ".git").mkdir()
            self.assertIsNone(self.cli("where")["workspace"])
            self.cli("bind", "default")
            self.assertEqual(self.cli("where")["project"], str(child))
        self.assertEqual(self.cli("where")["workspace"], "papers")
        with chdir(self.home), self.assertRaises(SystemExit):
            self.cli("bind", "papers")

    def test_publish_tracks_each_workspace_and_explicit_id(self):
        self.cli("bind", "papers", "--create", "论文")
        source = self.file("drafts/report.htm", "\ufeff<title>研究报告</title>正文")
        with chdir(source.parent):
            first, = self.cli("publish", source.name, "--id", "report")["documents"]
        self.assertEqual((first["id"], first["title"], first["version"]), ("report", "研究报告", 1))
        self.assertEqual(self.store.get("report")["html"], "<title>研究报告</title>正文")
        rel = "drafts/report.htm"
        with self.assertRaises(SystemExit):
            self.cli("publish", rel, "--id", "other")
        source.write_text("修订版", encoding="utf-8")
        second, = self.cli("publish", rel, "--title", "修订")["documents"]
        self.assertEqual((second["id"], second["version"]), ("report", 2))
        with self.assertRaises(SystemExit):
            self.cli("publish", rel, "--workspace", "default", "--id", "report")
        separate, = self.cli("publish", rel, "--workspace", "default")["documents"]
        self.assertNotEqual(separate["id"], "report")
        self.assertEqual(separate["version"], 1)
        where = self.cli("where")
        self.assertEqual(where["workspace"], "papers")
        self.assertEqual(where["documents"]["papers/" + rel]["sha256"], second["sha256"])
        self.assertEqual(where["documents"]["default/" + rel]["id"], separate["id"])
        self.assertEqual(self.store.get("report")["workspace"], "papers")

    def test_preview_is_local_and_apply_is_incremental(self):
        self.cli("bind", "default")
        a = self.file("reviews/a/index.html", "<title>甲</title>secret")
        self.file("reviews/b/index.html", "正文")
        self.file("reviews/.skip/index.html", "private")
        self.file("reviews/b/other.html", "private")
        self.file("reviews/nested/sub/index.html", "private")
        self.file("index.html", "private")
        (a.parent.parent / "folder-link").symlink_to(a.parent, target_is_directory=True)
        (a.parent.parent / "linked").mkdir()
        (a.parent.parent / "linked/index.html").symlink_to(a)
        self.requests.clear()
        preview = self.cli("sync")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.cli("where")["documents"], {})
        self.assertEqual(preview["mode"], "preview")
        self.assertNotIn("secret", str(preview))
        docs = preview["documents"]
        self.assertEqual([d["file"] for d in docs], ["reviews/a/index.html", "reviews/b/index.html"])
        self.assertEqual([d["base_version"] for d in docs], [0, 0])
        self.assertEqual(len({d["doc_id"] for d in docs}), 2)
        first = self.cli("sync", "--apply")
        self.assertEqual(first["mode"], "publish")
        self.assertEqual([d["id"] for d in first["documents"]], [d["doc_id"] for d in docs])
        again = self.cli("sync", "--apply")
        self.assertEqual([d["version"] for d in again["documents"]], [1, 1])
        a.write_text("新内容", encoding="utf-8")
        self.assertEqual([d["version"] for d in self.cli("sync", "--apply")["documents"]], [2, 1])
        self.assertEqual([d["base_version"] for d in self.cli("sync")["documents"]], [2, 1])
        self.assertEqual(len(self.store.list_docs()), 2)

    def test_reject_foreign_files_links_and_invalid_batch_before_upload(self):
        self.cli("bind", "default")
        self.file("reviews/a/index.html", "valid")
        oversized = self.file("reviews/b/index.html", "x" * (10 * 1024**2 + 1))
        other = self.file("../another/index.html", "private")
        link = self.project / "linked.html"
        link.symlink_to(other)
        self.requests.clear()
        for path in (other, link, self.file("notes.txt", "text"), oversized):
            with self.subTest(path=path), self.assertRaises(SystemExit):
                self.cli("publish", str(path))
        with self.assertRaises(SystemExit):
            self.cli("sync", "--apply")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.store.list_docs(), [])
        self.assertEqual(self.cli("where")["documents"], {})

    def test_empty_html_stops_preview_and_batch_before_any_publish(self):
        self.cli("bind", "default")
        self.file("reviews/a/index.html", "有效文档")
        invalid = "reviews/b/index.html"
        self.requests.clear()
        for body in ("", " \n\t", "\ufeff", "\ufeff\u3000\r\n"):
            self.file(invalid, body)
            for args in (("sync",), ("sync", "--apply"), ("publish", invalid)):
                with self.subTest(body=body, args=args), self.assertRaisesRegex(
                        SystemExit, r"reviews/b/index\.html.*HTML 文件为空"):
                    self.cli(*args)
                self.assertEqual(self.requests, [])
                self.assertEqual(self.cli("where")["documents"], {})
                self.assertEqual(self.store.list_docs(), [])
        self.file(invalid, "\ufeff<p>有效的 UTF-8 文档</p>")
        self.assertEqual(len(self.cli("sync", "--apply")["documents"]), 2)

    def test_batch_conflict_preserves_remote_and_successful_prefix(self):
        self.cli("bind", "default")
        paths = [self.file(f"reviews/{key}/index.html", "v1") for key in ("a", "b", "c")]
        a, b, c = self.cli("sync", "--apply")["documents"]
        self.store.publish(b["id"], "其他设备", "remote", 1)
        for path in paths:
            path.write_text("local", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "reviews/b/index.html"):
            self.cli("sync", "--apply")
        self.assertEqual(self.store.get(a["id"])["html"], "local")
        self.assertEqual(self.store.get(b["id"])["html"], "remote")
        self.assertEqual(self.store.get(c["id"])["html"], "v1")
        self.assertEqual([d["base_version"] for d in self.cli("sync")["documents"]], [2, 1, 1])
        self.cli("publish", b["file"], "--base", "2")
        retried = self.cli("sync", "--apply")
        self.assertEqual([d["version"] for d in retried["documents"]], [2, 3, 2])
        self.assertEqual(self.store.get(b["id"], 2)["html"], "remote")

    def test_sibling_projects_keep_separate_bindings_and_detect_stale_versions(self):
        rel = "reviews/report/index.html"
        self.cli("bind", "default")
        self.file(rel, "same snapshot")
        first, = self.cli("sync", "--apply")["documents"]
        original = self.cli("where")
        sibling = self.home / "独立副本"
        self.file(sibling / rel, "different draft")
        with chdir(sibling):
            self.assertIsNone(self.cli("where")["workspace"])
            self.cli("bind", "default")
            self.assertEqual(self.cli("where")["documents"], {})
            with self.assertRaises(SystemExit):
                self.cli("sync", "--apply")
            self.assertEqual(self.store.get(first["id"])["html"], "same snapshot")
            self.assertEqual(self.cli("where")["documents"], {})
            distinct, = self.cli("publish", rel, "--id", "independent")["documents"]
            self.assertEqual(distinct["id"], "independent")
            self.cli("bind", "side", "--create", "另一工作区")
            other, = self.cli("sync", "--apply")["documents"]
            self.assertNotEqual(first["id"], other["id"])
            self.assertEqual(self.store.get(other["id"])["workspace"], "side")
        self.assertEqual(self.cli("where"), original)

    def test_archive_history_workspace_and_audio_modes(self):
        self.store.create_workspace("lab", "研究")
        self.store.publish("other", "其他", "excluded", 0)
        self.store.publish("paper", "论文", "original", 0, workspace="lab")
        old = self.store.comment("paper", 1, {}, "旧版", "question", ("audio/mpeg", b"ID3old"))
        self.store.status("paper", 1, old["id"], "resolved")
        self.store.publish("paper", "论文", "revised", 1, workspace="lab")
        new = self.store.comment("paper", 2, {}, "新版", "edit", ("audio/mpeg", b"ID3new"))
        newest = self.cli("archive", "lab", "--audio", "none")
        current, = newest["snapshots"]
        self.assertEqual((current["doc_id"], current["version"], current["recordings"]), ("paper", 2, 0))
        self.assertFalse(any(p.startswith("/api/audio/") for p, _ in self.requests))
        active = self.cli("archive", "lab", "--history", "--audio", "open")
        self.assertEqual([row["recordings"] for row in active["snapshots"]], [0, 1])
        full = self.cli("archive", "lab", "--history")
        self.assertTrue(full["complete"])
        self.assertEqual([row["version"] for row in full["snapshots"]], [1, 2])
        for row, thread, audio, html in zip(full["snapshots"], [old, new], [b"ID3old", b"ID3new"],
                                            ["original", "revised"]):
            metadata = Path(row["comments_json"])
            self.assertTrue(metadata.is_relative_to(self.client.root / "cache" / "lab"))
            snapshot = json.loads(metadata.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["workspace"], "lab")
            self.assertEqual(Path(snapshot["local_audio"][thread["id"]]).read_bytes(), audio)
            self.assertEqual((metadata.parent.parent / "source.html.txt").read_text(encoding="utf-8"), html)
        self.assertEqual(sum(p.startswith("/api/audio/") for p, _ in self.requests), 2)

    def test_archive_partial_failure_keeps_metadata_and_returns_nonzero(self):
        self.store.publish("voice", "录音", "source", 0)
        item = self.store.comment("voice", 1, {}, "请核对", "edit", ("audio/mpeg", b"ID3sample"))

        def broken(path, payload=None):
            if path == "/api/audio/" + item["audio"]["id"]:
                raise OSError("unavailable")
            return self.transport(path, payload)

        with patch.object(self.client, "request", broken):
            result = self.cli("archive", "default", exit_code=2)
        self.assertFalse(result["complete"])
        row, = result["snapshots"]
        self.assertEqual((row["failed"], row["recordings"]), (1, 0))
        snapshot = json.loads(Path(row["comments_json"]).read_text(encoding="utf-8"))
        self.assertEqual(snapshot["comments"][0]["id"], item["id"])
        self.assertEqual(snapshot["local_audio"], {})
        self.assertTrue(self.cli("archive", "default")["complete"])

    def test_archive_follows_all_list_pages(self):
        for i in range(101):
            self.store.publish(f"d{i}", f"标题 {i}", f"正文 {i}", 0)
        result = self.cli("archive", "default")
        self.assertTrue(result["complete"])
        self.assertEqual({d["doc_id"] for d in result["snapshots"]}, {f"d{i}" for i in range(101)})
        self.assertEqual([q["offset"] for p, q in self.requests if p.endswith("/list_documents")], [0, 100])

    def test_attachment_only_revision_and_dedup(self):
        self.cli('bind','default')
        self.file('reviews/a/index.html','<a download href="attachments/data.zip">Download</a>')
        resource = self.file('reviews/a/attachments/data.zip','one')
        first, = self.cli('sync')['documents']
        self.assertFalse(any(p.endswith('stage_resource') for p,_ in self.requests))
        doc = first['doc_id']
        for version, value in [(1,'one'),(1,'one'),(2,'two')]:
            resource.write_text(value)
            result, = self.cli('sync','--apply')['documents']
            self.assertEqual(result['version'],version)
        uploads = [q for p,q in self.requests if p.endswith('stage_resource') and 'content' in q]
        self.assertEqual(len(uploads),2)
        for version, value in [(1,b'one'),(2,b'two')]:
            key = self.store.get(doc,version)['files'][0]['digest']
            self.assertEqual(self.store.resource(doc,version,key),value)

    def test_archive_includes_verified_files_and_reports_corruption(self):
        self.cli("bind", "default")
        self.file("reviews/a/index.html", '<a download href="attachments/report.zip">Data</a>')
        path = self.file("reviews/a/attachments/report.zip", "one")
        first, = self.cli("sync", "--apply")["documents"]
        path.write_text("two")
        self.cli("sync", "--apply")
        self.client.call("pull_review", workspace="default", doc_id=first["id"])
        self.assertFalse(any("/files/" in url for url, _ in self.requests))

        def broken(url, payload=None):
            if "/files/2/" in url:
                return "application/octet-stream", b"bad"
            return self.transport(url, payload)

        with patch.object(self.client, "request", broken):
            partial = self.cli("archive", "default", "--history", exit_code=2)
        self.assertFalse(partial["complete"])
        self.assertEqual([r["failed"] for r in partial["snapshots"]], [0, 1])
        missing = json.loads(Path(partial["snapshots"][1]["comments_json"]).read_bytes())
        self.assertEqual(missing["local_files"], {})
        self.assertEqual(missing["file_errors"][0]["path"], "attachments/report.zip")

        full = self.cli("archive", "default", "--history")
        self.assertTrue(full["complete"])
        for row, data in zip(full["snapshots"], (b"one", b"two"), strict=True):
            snapshot = json.loads(Path(row["comments_json"]).read_bytes())
            target = Path(snapshot["local_files"]["attachments/report.zip"])
            self.assertEqual(target.name, snapshot["files"][0]["digest"] + ".bin")
            self.assertEqual(target.read_bytes(), data)
        self.assertEqual(sum("/files/" in url for url, _ in self.requests), 2)

    def test_pdf_and_html_versions_share_no_files(self):
        self.cli("bind", "default")
        self.file("paper.pdf", "%PDF-1.7\n%%EOF")
        self.cli("publish", "paper.pdf", "--id", "paper")
        manifest = self.store.get("paper")["html"]
        # Even literal HTML identical to the compatibility manifest is a new revision.
        self.store.publish("paper", "paper", manifest, 1)
        self.assertNotIn("pdf", self.store.get("paper", 2))
        self.file("paper.html", '<a download href="attachments/data.txt">Data</a>')
        self.file("attachments/data.txt", "example")
        self.cli("publish", "paper.html", "--id", "paper", "--base", "2")
        self.cli("publish", "paper.pdf", "--base", "3")
        self.assertIn("files", self.store.get("paper", 3))
        self.assertNotIn("files", self.store.get("paper", 4))
        self.assertEqual(self.store.get("paper", 1)["pdf"], self.store.get("paper", 4)["pdf"])
        self.assertEqual(self.store.get("paper")["versions"], [1, 2, 3, 4])

    def test_resource_validation(self):
        from reviewhub.resources import collect
        path = self.file('attachments/a.txt','text')
        (path.parent/'link').symlink_to(path)
        for name in ['../a','link','missing','/etc/passwd','.env','a%20b']:
            with self.assertRaises(ValueError):
                list(collect(self.project, f'<a download href="attachments/{name}">'))
        self.file('assets/test.png','<script>')
        with self.assertRaises(ValueError):
            list(collect(self.project,'<img src="assets/test.png">'))
        with self.assertRaises(ValueError):
            self.store.stage('a'*64, b'wrong')
        with self.assertRaises(ValueError):
            self.store.publish('doc','a','<a download href="attachments/a.txt">',0)

    def test_verified_update(self):
        from hashlib import sha256
        from unittest.mock import Mock
        client = Mock()
        for package in (b'wrong', b'ok'):
            client.request.side_effect = [('text/plain',sha256(b'ok').hexdigest().encode()),
                                          ('application/octet-stream',package)]
            with patch('subprocess.run') as run:
                run.return_value.returncode = 0
                if package == b'wrong':
                    with self.assertRaises(ValueError):
                        agent_cli.update(client)
                    run.assert_not_called()
                else:
                    agent_cli.update(client)
                    self.assertEqual([c.args[0][-1] for c in run.call_args_list],['install','doctor'])
