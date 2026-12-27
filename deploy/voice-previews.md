# Optional local voice previews

The private reader can display three lines of an automatic transcript under each recording. Expand it to read the rest. Audio remains playable throughout. ReviewHub exports, agent tools, replies and AI answer inputs do not include this text. The extra web endpoint rejects the agent client header. Anyone with full owner browser access or database access can still read previews.

The worker uses Qwen3-ASR-1.7B locally on one CUDA GPU, one recording at a time. It uses up to 1,000 characters from the selection and adjacent paragraphs of the **original revision**. PDF context is limited to the selected page. Ambiguous selections fall back to the saved quote and anchor context. Whole-document recordings have no prompt. The worker processes old and new recordings, including resolved threads. It retries twice after failures. The first job loads the model on demand. Each completed job resets the 30-minute idle timer. When the timer expires, the worker releases the model weights. Clips over ten minutes retain playback only.

## Enable on a Linux private host

Use a separate Python 3.12 virtual environment at `~/.local/share/reviewhub-stt/.venv`. Install a compatible CUDA build of PyTorch and `qwen-asr==0.0.6` there. The tested combination is PyTorch 2.7.1+cu118 and FP16. Install FFmpeg at `/usr/bin/ffmpeg` and optionally Poppler at `/usr/bin/pdftotext` for PDF context. Place a complete [Qwen3-ASR-1.7B checkpoint](https://huggingface.co/Qwen/Qwen3-ASR-1.7B/tree/7278e1e70fe206f11671096ffdd38061171dd6e5) in `~/.local/share/reviewhub-stt/model`. The worker has no Internet sockets and cannot download missing files.

Back up the private library first. Installing the worker starts the backfill. In the project root run

```sh
install -m 600 deploy/reviewhub-stt.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now reviewhub-stt.service
```

Set `Environment=REVIEWHUB_PREVIEWS=1` under `[Service]` in a user override for `reviewhub-private.service`, restart the private service and reload the reader. Remove that override and stop and disable the worker to turn the feature off. Cached text remains in the SQLite table `voice_previews` and database backups. Deleting a recording's comment also deletes its live preview.
