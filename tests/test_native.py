import base64
import io
import json
import shutil
import subprocess
from unittest.mock import patch
import wave
from pathlib import Path
import tempfile
import unittest

from reviewhub.native import build_packet, _ffmpeg
from reviewhub.store import Store


class PacketTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.db")
        self.store.publish("demo", "标题", "private document", 0)
        self.store.comment("demo", 1, {}, "unrelated", "edit")

    def test_only_bound_audio_and_quoted_selection(self):
        for mime, data in [("audio/wav", b"RIFF1234WAVEtest"), ("audio/mpeg", b"ID3test")]:
            comment = self.store.comment("demo", 1, {"exact": "所选"}, '标题"\n{}', "edit", (mime, data))
            codex = build_packet(self.store, "demo", 1, comment["id"], "codex")
            agy = build_packet(self.store, "demo", 1, comment["id"], "agy")
            self.assertEqual(codex["method"], "turn/start")
            self.assertEqual(agy["method"], "session/prompt")
            text, audio = codex["params"]["input"]
            self.assertEqual(json.loads(text["text"].split("\n", 1)[1])["comment"], '标题"\n{}')
            self.assertNotIn("private document", text["text"])
            self.assertNotIn("unrelated", text["text"])
            encoded = base64.b64encode(data).decode()
            self.assertEqual(audio, {"type": "audio", "url": f"data:{mime};base64,{encoded}"})
            self.assertEqual(agy["params"]["prompt"][1],
                             {"type": "audio", "mimeType": mime, "data": encoded})

    def test_reject_missing_unsupported_or_wrong_revision(self):
        for audio in (None, ("audio/ogg", b"OggSdata")):
            cid = self.store.comment("demo", 1, {}, "text", "question", audio)["id"]
            with self.assertRaises(ValueError):
                build_packet(self.store, "demo", 1, cid, "codex")
        self.store.publish("demo", "new", "new", 1)
        with self.assertRaises(KeyError):
            build_packet(self.store, "demo", 2, cid, "agy")
        with self.assertRaises(ValueError):
            build_packet(self.store, "demo", 1, cid, "unknown")

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires local ffmpeg")
    def test_convert_browser_recordings(self):
        for fmt in ("webm", "ogg", "mp4"):
            with self.subTest(container=fmt):
                encoder = (["aac", "-movflags", "frag_keyframe+empty_moov"]
                           if fmt == "mp4" else ["libopus"])
                generated = subprocess.run(
                    [_ffmpeg(), "-v", "error", "-f", "lavfi", "-i",
                     "sine=frequency=440:duration=0.3", "-c:a", *encoder, "-f", fmt, "pipe:1"],
                    capture_output=True, timeout=10)
                if generated.returncode:
                    self.skipTest(f"ffmpeg lacks {fmt} fixture encoder")
                original = ("audio/" + fmt, generated.stdout)
                comment = self.store.comment("demo", 1, {}, "", "edit", original)
                args = (self.store, "demo", 1, comment["id"], "agy")
                with self.assertRaisesRegex(ValueError, "convert"):
                    build_packet(*args)
                block = build_packet(*args, convert=True)["params"]["prompt"][1]
                self.assertEqual(block["mimeType"], "audio/wav")
                converted = base64.b64decode(block["data"], validate=True)
                with wave.open(io.BytesIO(converted)) as wav:
                    self.assertEqual(wav.getparams()[:3], (1, 2, 16000))
                    self.assertTrue(4600 <= wav.getnframes() <= 6000)
                    samples = wav.readframes(wav.getnframes())
                    self.assertEqual(len(samples), wav.getnframes() * 2)
                    self.assertTrue(any(samples))
                self.assertEqual(self.store.audio(comment["audio"]["id"]), original)
                with patch("reviewhub.native._MAX_WAV", 1024):
                    with self.assertRaisesRegex(ValueError, "超过"):
                        build_packet(*args, convert=True)
                broken = self.store.comment("demo", 1, {}, "", "edit",
                                            (original[0], original[1][:len(original[1]) // 2]))
                with self.assertRaises(ValueError):
                    build_packet(self.store, "demo", 1, broken["id"], "codex", convert=True)

    def test_conversion_failure_is_explicit(self):
        cid = self.store.comment("demo", 1, {}, "", "edit", ("audio/ogg", b"OggSdata"))["id"]
        args = (self.store, "demo", 1, cid, "codex")
        with patch("reviewhub.native.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "ffmpeg"):
                build_packet(*args, convert=True)
        with patch("reviewhub.native.shutil.which", return_value="ffmpeg"), \
             patch("reviewhub.native.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 15)):
            with self.assertRaisesRegex(ValueError, "超时"):
                build_packet(*args, convert=True)
