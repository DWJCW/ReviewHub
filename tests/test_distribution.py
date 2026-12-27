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
