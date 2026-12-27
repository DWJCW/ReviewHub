from hashlib import sha256
import io
import unittest
import zipfile

from reviewhub import distribution
from tests import test_gateway as gateway


class InstallRoutes(unittest.IsolatedAsyncioTestCase):
    setUp = gateway.GatewayTests.setUp
    call = gateway.GatewayTests.call

    async def test_instance_bound_installer(self):
        status, _, blob = await self.call('/install/reviewhub.pyz')
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(blob)) as app:
            self.assertEqual(set(app.namelist()), {*distribution.FILES, '__main__.py'})
            self.assertIn(gateway.HOST.encode(), app.read('reviewhub/client.py'))
            skill = app.read('skill/SKILL.md')
            self.assertEqual((await self.call('/install/skill'))[-1], skill)
            self.assertIn(gateway.HOST.encode(), skill)
        page = (await self.call('/install'))[-1]
        self.assertIn(sha256(blob).hexdigest().encode(), page)
        self.assertNotIn(b'@REVIEWHUB_HOST@', page)
        self.assertIn(self.app.origin.encode(), page)
        self.assertEqual(blob, distribution.package(self.app.origin))
        self.assertNotEqual(blob, distribution.package("https://test.example.ts.net"))
        for path in ('/install','/install/skill','/install/reviewhub.pyz'):
            self.assertEqual((await self.call(path, headers={b'tailscale-user-login': None}))[0],403)

    def test_validated_origin(self):
        for origin in ('http://test.example.ts.net','https://other.net','https://test.example.ts.net/',
                       'https://test.example.ts.net:443','https://a.b.ts.net\n'):
            with self.assertRaises(ValueError):
                distribution.package(origin)

    async def test_skill_zip_matches_installer_and_requires_owner(self):
        path = '/install/reviewhub-skill.zip'
        status, headers, blob = await self.call(path)
        self.assertEqual(status, 200)
        self.assertEqual(headers[b'content-type'], b'application/zip')
        self.assertIn(b'attachment', headers[b'content-disposition'])
        self.assertIn(path.encode(), (await self.call('/install'))[-1])
        app = distribution.package(self.app.origin)
        self.assertEqual((await self.call('/install/reviewhub.sha256'))[-1], sha256(app).hexdigest().encode())
        with zipfile.ZipFile(io.BytesIO(blob)) as skill, zipfile.ZipFile(io.BytesIO(app)) as installer:
            self.assertEqual(set(skill.namelist()), {'reviewhub/SKILL.md','reviewhub/agents/openai.yaml'})
            for name in skill.namelist():
                self.assertEqual(skill.read(name), installer.read(name.replace('reviewhub/', 'skill/')))
        self.assertEqual((await self.call(path, headers={b'tailscale-user-login':None}))[0], 403)

    def test_only_fixed_private_skill_download(self):
        from reviewhub.reader import frame
        link = '<a download href="/install/reviewhub-skill.zip">Skill</a>'
        self.assertIn('<button type="button" data-skill>', frame(link, private=True))
        for unsafe in (link.replace('/install','https://example.org/install'),link.replace('download','')):
            self.assertNotIn('<button type="button" data-skill>', frame(unsafe, private=True))
        self.assertNotIn('<button type="button" data-skill>', frame(link))

    async def test_version_scoped_download(self):
        store = self.app.store
        body = b'<script>unsafe</script>'
        digest = sha256(body).hexdigest()
        store.stage(digest, body)
        path = '/api/docs/test/files/{}/' + digest
        self.assertEqual((await self.call(path.format(1)))[0], 404)
        store.publish('test','test','<a download href="attachments/test.html">Test</a>',1,
                      files={'attachments/test.html':digest})
        status, headers, result = await self.call(path.format(2))
        self.assertEqual((status,result),(200,body))
        self.assertEqual(headers[b'content-disposition'],b'attachment')
        self.assertEqual(headers[b'content-type'],b'application/octet-stream')
        self.assertEqual((await self.call(path.format(1)))[0],404)
        self.assertEqual((await self.call(path.format(2),headers={b'tailscale-user-login':None}))[0],403)
