"""Real pipes and child processes, simulated providers only. No credentials or network."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from reviewhub.dispatch import dispatch
from reviewhub.store import Store, Conflict


_FAKE = r'''
import sys, json, time, os, pathlib, base64
def send(**kw):
    print(json.dumps(kw), flush=True)
mode = pathlib.Path(__file__).stem
pathlib.Path(__file__).with_suffix(".state").write_text(os.getcwd()+"\n"+str(os.getpid()))
assert "SECRET_FOR_TEST" not in os.environ
for line in sys.stdin:
    req=json.loads(line)
    method=req["method"]
    params=req["params"]
    if method=="initialized": continue
    rid=req["id"]
    result={}
    if method=="initialize":
        if mode=="stall": time.sleep(20)
        result={"agentCapabilities":{"promptCapabilities":{"audio":mode!="unsupported"}}}
    if method=="thread/start":
        assert params["ephemeral"] and params["sandbox"]=="read-only"
        assert params["approvalPolicy"]=="never"
        result={"thread":{"id":"t"}}
    if method=="session/new":
        assert params["mcpServers"]==[] and params["cwd"]==os.getcwd()
        result={"sessionId":"t"}
    if method in ("turn/start","session/prompt"):
        blocks=params.get("input",params.get("prompt"))
        encoded=json.dumps(blocks)
        assert "secret" not in encoded and "selection_text" in encoded
        if mode=="permission":
            send(id=42,method="session/request_permission",params={"secret":"hidden"})
            continue
        if mode=="bad":
            send(id=rid,error={"message":"secret"})
            continue
        if mode=="audio":
            if method=="turn/start":
                audio=pathlib.Path(blocks[1]["path"])
                assert audio.parent==pathlib.Path.cwd() and audio.stat().st_mode & 0o777==0o400
                data=audio.read_bytes()
            else:
                data=base64.b64decode(blocks[1]["data"])
            assert data==b"ID3test"
        else:
            assert len(blocks)==1
        text="NO_AUDIO" if mode=="noaudio" else "已补充"
        if method=="turn/start":
            send(id=rid,result={"turn":{"id":"turn"}})
            item={"type":"commandExecution"} if mode=="tool" else {"type":"agentMessage","text":text}
            send(method="item/completed",params={"threadId":"t","item":item})
            send(method="turn/completed",params={"threadId":"t","turn":{"status":"completed"}})
            continue
        for chunk in text:
            update={"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":chunk}}
            send(method="session/update",params={"sessionId":"t","update":update})
        result={"stopReason":"end_turn"}
    send(id=rid,result=result)
'''


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "db")
        self.store.publish("d", "title", "secret document", 0)
        self.store.comment("d", 1, {}, "secret comment", "edit")
        anchor = {"exact": "selection_text", "prefix": "secret"}
        self.text = self.store.comment("d", 1, anchor, "body", "question")["id"]
        self.audio = self.store.comment("d", 1, anchor, "", "edit", ("audio/mpeg", b"ID3test"))["id"]

    def simulate(self, mode, provider, **kwargs):
        binary = self.root / mode
        binary.write_text("#!" + sys.executable + " -B\n" + _FAKE)
        binary.chmod(0o700)
        cid = self.audio if mode in ("audio", "unsupported") else self.text
        with patch.dict(os.environ, SECRET_FOR_TEST="secret"), \
                patch("reviewhub.dispatch.shutil.which", return_value=str(binary)):
            return dispatch(self.store, "d", 1, cid, provider, **kwargs)

    def test_both_clients_draft_by_default(self):
        for provider in ("codex", "agy"):
            for mode in ("audio", "text"):
                with self.subTest(provider=provider, mode=mode):
                    result = self.simulate(mode, provider)
                    self.assertEqual(result["body"], "已补充")
                    self.assertNotIn("reply", result)
                    cwd, pid = (self.root / (mode + ".state")).read_text().splitlines()
                    self.assertFalse(Path(cwd).exists())
        self.assertFalse(any(c["replies"] for c in self.store.get("d")["comments"]))

    def test_post_idempotent_and_open_only(self):
        one = self.simulate("text", "codex", post=True)
        two = self.simulate("text", "codex", post=True)
        self.assertEqual(one["reply"]["id"], two["reply"]["id"])
        self.assertEqual(one["reply"]["author"], "agent")
        self.store.status("d", 1, self.text, "resolved")
        with self.assertRaises((Conflict, ValueError)):
            self.simulate("text", "agy", post=True)

    def test_resolved_during_request(self):
        async def resolve(*args):
            self.store.status("d", 1, self.text, "resolved")
            return "late reply"
        with patch("reviewhub.dispatch._invoke", resolve), self.assertRaises(Conflict):
            dispatch(self.store, "d", 1, self.text, "codex", post=True)
        self.assertFalse(any(c["replies"] for c in self.store.get("d")["comments"]))

    def test_fail_closed(self):
        for mode, provider in [("tool","codex"), ("permission","agy"), ("bad","agy"),
                               ("noaudio","codex"), ("unsupported","agy")]:
            with self.subTest(mode=mode), self.assertRaises(ValueError) as caught:
                self.simulate(mode, provider, post=True)
            self.assertNotIn("secret", str(caught.exception))
        self.assertFalse(any(c["replies"] for c in self.store.get("d")["comments"]))

    def test_timeout_stops_local_process(self):
        with self.assertRaisesRegex(ValueError, "超时"):
            self.simulate("stall", "agy", timeout=0.5)
        cwd, pid = (self.root / "stall.state").read_text().splitlines()
        self.assertFalse(Path(cwd).exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)
