"""Owner-checked question routes and bounded context. No model is called."""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from reviewhub.answers import Answers, AnswerError
from reviewhub.question import generate, excerpt
from tests import test_gateway as gateway


class QuestionTests(unittest.IsolatedAsyncioTestCase):
    setUp = gateway.GatewayTests.setUp
    call = gateway.GatewayTests.call

    async def test_question_flow(self):
        store = self.app.store
        cid = store.comment('test',1,{},'what?','question')['id']
        args = dict(workspace='default',version=1,comment_id=cid,request_id='demo')

        async def submit(headers=None, **extra):
            body=json.dumps({**args, **extra}).encode()
            return await self.call('/api/docs/test/answer','POST',(body,),headers)

        self.assertFalse(json.loads((await self.call())[-1])['answers'])
        self.assertEqual((await submit())[0],404)
        self.app.answers = Answers(store,lambda doc, item: "A short answer")
        self.assertEqual((await submit({b'origin':None}))[0],403)
        self.assertEqual((await submit({b'tailscale-user-login':None}))[0],403)
        self.assertEqual((await submit(html='reject'))[0],400)
        status, _, data = await submit()
        self.assertEqual(status,200)
        path='/api/answers/'+json.loads(data)['job_id']
        self.assertEqual((await self.call(path,headers={b'tailscale-user-login':None}))[0],403)
        for _ in range(100):
            state = json.loads((await self.call(path))[-1])['state']
            if state != 'pending':
                break
            await asyncio.sleep(.01)
        self.assertEqual(state,'done')
        self.assertEqual((await submit())[0],200)
        doc = store.get('test')
        self.assertEqual(doc['versions'],[1])
        self.assertEqual(doc['html'],'<p>private document</p>')
        thread, = doc['comments']
        self.assertEqual(thread['status'],'open')
        reply, = thread['replies']
        self.assertEqual((reply['author'],reply['body']),('agent','A short answer'))

    async def test_audio_and_context(self):
        text = excerpt('<script>secret</script><p>'+'a'*22000+'quoted</p>', 'quoted')
        self.assertIn('quoted', text)
        self.assertNotIn('secret', text)
        self.assertLessEqual(len(text),16000)
        store = self.app.store
        store.comment('test',1,{},'hidden other thread','edit')
        item=store.comment('test',1,{},'listen','question',('audio/mpeg',b'ID3demo'))
        item=store.edit_comment('test',1,item['id'],'listen',0,[],[('audio/mpeg',b'ID3more')],'more')
        files=[]
        async def check(provider, cwd, inputs, timeout, executable):
            self.assertEqual(provider,'codex')
            self.assertNotIn('hidden other thread',inputs[0]['text'])
            self.assertEqual(inputs[1]['type'],'localAudio')
            p=Path(inputs[1]['path'])
            files.append(p)
            self.assertEqual(Path(inputs[2]['path']).read_bytes(),b'ID3more')
            self.assertEqual(p.read_bytes(),b'ID3demo')
            self.assertEqual(p.stat().st_mode & 0o777,0o400)
            return 'NO_AUDIO'
        with patch('reviewhub.question._invoke',check), self.assertRaisesRegex(AnswerError,'未进行文字转写'):
            await asyncio.to_thread(generate,store,store.get('test'),item)
        self.assertFalse(files[0].exists())
