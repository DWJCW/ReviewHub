"""Single local GPU worker for the optional web reader preview feature."""

from pathlib import Path
import subprocess
import time

from .previews import pending, process, setup
from .store import Store

MODEL_IDLE_SECONDS = 30 * 60


def decode(mime, data):
    """Limit container and codec choices and bound the output to ten minutes."""
    fmt = {
        "audio/webm": "webm",
        "audio/mp4": "mov",
        "audio/ogg": "ogg",
        "audio/wav": "wav",
        "audio/mpeg": "mp3",
    }[mime]
    limit = 600 * 32000
    args = ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-v", "warning", "-xerror",
            "-err_detect", "explode", "-protocol_whitelist", "pipe", "-codec_whitelist",
            "opus,vorbis,aac,flac,pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8,mp3,mp3float",
            "-f", fmt]
    if fmt == "mov":
        args.extend(["-enable_drefs", "0", "-use_absolute_path", "0"])
    # MediaRecorder chunks may have duplicate timestamps. Generate PCM timestamps
    # from decoded samples without discarding, stretching or injecting any audio.
    args += ["-i", "pipe:0", "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1",
             "-af", "aresample=16000,asetpts=N/SR/TB", "-f", "s16le", "-fs", str(limit+2), "pipe:1"]
    result = subprocess.run(args, input=data, capture_output=True, timeout=30, env={})
    if result.returncode or not 0 < len(result.stdout) <= limit or len(result.stdout) % 2:
        raise ValueError("Cannot decode recording")
    return result.stdout


def chunks(samples):
    """Split long clips at a quiet 50 ms interval, keeping every sample once."""
    while len(samples) > 90 * 16000:
        start = 75 * 16000
        frames = samples[start : 90 * 16000].reshape(-1, 800)
        cut = start + int((frames**2).mean(axis=1).argmin()) * 800 + 400
        yield samples[:cut]
        samples = samples[cut:]
    yield samples


class Qwen:
    def __init__(self):
        import torch
        from qwen_asr import Qwen3ASRModel

        self.model = Qwen3ASRModel.from_pretrained(
            str(Path.home() / ".local/share/reviewhub-stt/model"),
            dtype=torch.float16,
            device_map="cuda:0",
            max_inference_batch_size=1,
            max_new_tokens=2048,
        )

    def __call__(self, mime, data, hint):
        import numpy as np
        import torch

        samples = np.frombuffer(decode(mime, data), dtype="<i2").astype(np.float32) / 32768
        parts = []
        with torch.inference_mode():
            for chunk in chunks(samples):
                result = self.model.transcribe(audio=(chunk, 16000), context=hint)
                parts.append(result[0].text.strip())
        return " ".join(parts).strip(), len(samples) / 16000


def main():
    store = Store(Path.home() / ".local/share/ReviewHub/hub.sqlite3")
    setup(store)
    engine = None
    idle = time.monotonic()
    while True:
        job = pending(store, int(time.time()))
        if job:
            if engine is None:
                engine = Qwen()
            process(store, job, engine, int(time.time()))
            idle = time.monotonic()
        else:
            if engine is not None and time.monotonic() - idle >= MODEL_IDLE_SECONDS:
                import gc
                import torch

                engine = None
                gc.collect()
                torch.cuda.empty_cache()
            time.sleep(3)


if __name__ == "__main__":
    main()
