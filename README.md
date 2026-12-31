# ReviewHub

**Publish a draft from your laptop. Leave a voice note on your phone. Let your agent reply beside the sentence you meant.**

ReviewHub is a self-hosted HTML and PDF reader for people who write with AI agents. One private library keeps each draft, the passages you highlighted and the conversations that followed.

[Try it locally](#try-it-locally) | [Connect your devices](#connect-your-devices-with-tailscale) | [Agent setup](#3-give-an-agent-access) | [Chinese guide](README.zh-CN.md) | [MIT license](LICENSE)

- **One address across devices.** Sign in to Tailscale on your devices and bookmark one private HTTPS URL. Your writing computer can go offline while the library host stays up.
- **Feedback in your own voice.** Highlight a passage and record a question. An audio-capable model can hear your emphasis and pauses directly. ReviewHub keeps the original recording.
- **An inbox for your agent.** With the Model Context Protocol (MCP) and a companion Skill, your agent can find unanswered comments across drafts, pull the relevant files and post replies.
- **A history you can revisit.** Organize documents by workspace. Publish a revision and the original discussion stays attached to the exact version you read.
- **An answer without an edit.** Optionally ask Codex about one open question. Its reply goes into the discussion. You decide when to publish changes.

![English ReviewHub reader with a highlighted sentence, an attached voice note and an agent reply in the margin](docs/English.png)

## A review across three devices

Imagine a draft that says "We counted birds at dawn."

| Where you are | What you do | What follows |
| --- | --- | --- |
| At your writing desk | Ask your agent to publish the field notes in the Research workspace. | You get a private link to version 1. |
| On your phone | Open the link, highlight "birds" and record "Which species, and how many?" | The quote, voice note and question stay together on v1. |
| On another laptop | Ask the agent to check the Research inbox, listen to the note and verify the field log. | It can reply "Six swifts" on the original thread. |
| Back on your phone | Refresh the discussion. After you approve a revision, switch to v2. | Read the revised sentence or return to v1 to see what prompted the change. |

The Linux host stores the shared library. Each agent runs on its own computer and fetches the material it needs. Only files you publish enter the library. Reading and reviewing work without a model account.

## Try it locally

On macOS or Linux, use Python 3.12+ and a modern browser. The local reader uses the Python standard library and needs no build step.

```sh
git clone https://github.com/DWJCW/ReviewHub.git
cd ReviewHub
python3 -m reviewhub start
```

The first launch opens a browser with two sample documents in an empty library. Select a sentence, choose **Question**, **Discuss** or **Suggestion**, then type or click **Record**. Press **Post**. Click the highlight to reopen the conversation.

The interface follows your browser language. Switch between **English**, **Simplified Chinese** and **German** at any time. Documents and comments keep their original language.

Local mode is for one computer. Keep the terminal open and press Ctrl+C to stop. For a manual launch, run `python3 -m reviewhub serve --seed --port 0` and use the one-time link within ten minutes. This local library is separate from the private host described below.

## Connect your devices with Tailscale

### 1. Set up one library host

Choose a Linux machine that stays awake. Follow the [private deployment guide](deploy/README.md) to configure the dedicated Tailscale node and HTTPS service. On the host, print the private URL from the repository directory.

```sh
.venv/bin/python -m reviewhub device status --private
```

Use the exact HTTPS URL it prints. There is no need to forward a router port. Keep Funnel disabled and restrict tailnet access to your account.

### 2. Read on a phone, tablet or laptop

Install [Tailscale](https://tailscale.com/download) on each device and connect with the same owner account. Open the private URL in the system browser and bookmark it. The gateway checks your Tailscale identity on every request. There is no separate ReviewHub password or pairing code for this mode.

Open a workspace, pick a document and tap **Comments**. Grant microphone access to record a note. Refresh on another device to see the saved thread. A phone needs only Tailscale and a browser.

### 3. Give an agent access

On each writing computer, connect to Tailscale and open **Connect agent** or append `/install` to the private URL. Copy the invitation into a trusted agent, or review and run the command yourself. The installer needs macOS or Linux, Python 3.11+ and curl. It registers a local stdio MCP server with detected Codex and agy clients and installs the Skill. Start a new agent session.

> List my ReviewHub workspaces. Bind this project to Research, then preview the drafts I could publish. Wait for my approval before uploading.

The same installation page provides updates. Installation alone uploads no project files. Every owner device can access the entire library. Workspaces organize documents within that account. Use `install --read-only` to hide remote write tools from one MCP process. The device retains its browser and CLI permissions. See the [security model](SECURITY.md).

## Publish and revise

### From a project on a connected computer

Use the installed client from your project root. This example creates the Research workspace and previews the HTML files under `reviews/*/index.html`.

```sh
rh() { python3 -I "$HOME/.local/share/reviewhub-agent/reviewhub.pyz" "$@"; }
rh doctor
rh bind research --create "Research"
rh sync
```

Check the preview before running `rh sync --apply`. For one file, use `rh publish draft.html --title "Field notes"`. Reuse the same file path to publish a revision. Each file is saved separately, so check remote versions after an interrupted upload.

### In the local demo

Run these commands from the checkout in a second terminal. Leave a question on the first draft before publishing the second.

```sh
printf '%s\n' '<h1>Field notes</h1><p>We counted birds at dawn.</p>' |
  python3 -m reviewhub publish field-notes - --title "Field notes"

printf '%s\n' '<h1>Field notes</h1><p>We counted six swifts at dawn.</p>' |
  python3 -m reviewhub publish field-notes - --title "Field notes" --base 1
```

The base version protects newer work from stale edits. Upload a self-contained UTF-8 HTML file up to 10 MiB. ReviewHub stores the source and shows a restricted reading copy with headings, lists, tables, collapsible sections, inline and display MathML, and embedded PNG, JPEG or WebP images. Author scripts, custom styles and external resources are excluded from the reader.

Prefer separate PNG, JPEG and WebP images in `assets/` alongside the HTML. Put downloads in `attachments/`. Only explicitly referenced files are collected. Use plain filenames without traversal or symlinks. Each file may be up to 16 MiB, with 200 files and 100 MiB total per revision.

```html
<img src="assets/chart.png" alt="Experiment results">
<a href="attachments/example.zip" download>Sample files</a>
```

Preview with `rh sync` or use `rh publish reviews/report/index.html`. The client skips known SHA-256 digests. Changing a file creates a new revision. Treat downloads as untrusted. The private install page offers an official standalone Skill ZIP. Run `rh update` to refresh the client and Skill, or rerun the installation command on older clients.

Select text in HTML or PDF to open a floating menu. **Question**, **Discuss** and **Suggestion** open the composer. **Delete** immediately marks the passage with a strikethrough, preserving the original file. Resolve the comment to hide the line or reopen it to restore it. To permanently remove a comment, use the trash button on its card and confirm. This also removes its replies and attached recording.

Select a workspace and use **Upload PDF** to upload an unencrypted PDF up to **200 MiB**, or run `rh publish paper.pdf --id paper` in a bound project with the updated private client. PDFs load on demand in 128 KiB byte ranges (the existing 1 MiB upload/storage chunks stay unchanged). Slow reads display a loading indicator and retry transient failures. Generic reader assets use compressed, versioned browser caching; document ranges and comments are not persisted in the browser cache. Scroll continuously, enter a page number or open **Contents** for embedded bookmarks. Only pages near the viewport render. Select text within one page to comment and click a quote to return to its page. Image-only scans need a text layer for selection. Upload a revision with **Upload revision** to preserve earlier discussions. PDF.js 6.5.438 is served locally (see [license](reviewhub/static/pdfjs/LICENSE)).

## Work through feedback

| Goal | Workspace MCP tools |
| --- | --- |
| Find open discussions, including older revisions | `list_workspaces`, `list_documents`, `inbox` |
| Read passages, pull original source, comments and audio | `get_document`, `list_comments`, `pull_review`, `fetch_audio` |
| Organize drafts and respond | `create_workspace`, `move_document`, `reply_comment`, `publish_document` |

For a local demo with one document, launch `python3 -m reviewhub mcp field-notes` from your MCP client in the checkout. This smaller server can read versions and comments and post replies. Add `--allow-publish` for revisions. It returns audio metadata.

### Voice notes and optional AI answers

ReviewHub keeps the original recording up to 8 MiB without automatic transcription. Use an audio-capable client and model. WAV and MP3 can be sent directly. Trusted WebM, Ogg and MP4 recordings may need local FFmpeg conversion to WAV.

On an [opted-in private host](deploy/README.md#optional-question-answers), click **Ask AI** on an open question. The host runs Codex and sends the question, any attached audio, selected text, a document excerpt and recent replies to the model provider. Review the first confirmation for each thread. Follow-ups in that thread can be sent with one click. Answers are appended to the conversation.

For one question in the local demo, replace `COMMENT_ID` with the ID copied from the thread. This command sends the selection, title, comment and any audio to your signed-in model client and prints a draft. Add `--post` to append it, or use `agy` in place of `codex`.

```sh
python3 -m reviewhub ask field-notes 1 COMMENT_ID codex --send
```

Share only material you are authorized to send. Provider charges may apply.

## Backups and development

- Use `rh archive research --history` for a local project copy including original recordings, images and downloads. The archive saves verified resources by digest. Each revision’s `comments.json` maps original names to cache paths in `local_files`.
- On the host, run `python3 -m reviewhub backup "$HOME/reviewhub-backup.sqlite3"` with a new destination for a full database backup. Browser JSON export contains one revision's comments and attachment metadata. Protect your database, backups and client cache.
- Run `python3 -m unittest discover -v` to test the project. See [Contributing](CONTRIBUTING.md) for browser tests and the pull request workflow.

[Security policy](SECURITY.md) | [Design references](docs/references.md) | [Roadmap](https://github.com/DWJCW/ReviewHub/issues)
