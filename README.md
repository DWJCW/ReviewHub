# ReviewHub

**Review HTML documents with your AI agent.** Highlight a sentence, leave a question or a voice note, and read the reply beside the passage. When the draft changes, the discussion stays with the version you reviewed.

[Chinese guide](README.zh-CN.md) | [Private deployment](deploy/README.md) | [MIT license](LICENSE)

![ReviewHub showing a highlighted sentence, a voice note and an agent reply beside the original draft](docs/English.png)

## Try it locally

The local reader needs only Python 3.12+ on macOS or Linux and a modern browser. You can annotate documents without a model account or a build step.

```sh
git clone https://github.com/DWJCW/ReviewHub.git
cd ReviewHub
python3 -m reviewhub start
```

The first launch seeds an empty library with sample documents and opens your browser. The interface follows your browser. Use the language menu to switch between **English**, **Simplified Chinese** and **German**. Your documents and comments keep their original language.

1. Open a document and select a sentence.
2. Choose **Question**, **Discuss**, or **Suggestion**.
3. Type a comment or choose **Record** to record one. Click **Post** to save it.

Click the highlighted text to reopen the thread. On a phone, open **Comments** at the bottom of the screen.

To open the browser yourself, run `python3 -m reviewhub serve --seed --port 0` instead. Keep the terminal open and use the full activation link it prints. The link works once and expires after 10 minutes. Press Ctrl+C to stop the server.

## Publish a draft

In a second terminal, run these commands from the repository root. They create a short example directly from standard input.

```sh
printf '%s\n' '<h1>Field notes</h1><p>We counted birds at dawn.</p>' |
  python3 -m reviewhub publish field-notes - --title "Field notes"
python3 -m reviewhub list
```

Refresh the library, open **Field notes**, and highlight "birds". Leave a comment asking "Which species?" Then publish a revision.

```sh
printf '%s\n' '<h1>Field notes</h1><p>We counted six swifts at dawn.</p>' |
  python3 -m reviewhub publish field-notes - --title "Field notes" --base 1
```

Refresh the reader and switch between v1 and v2. The question belongs to v1. The `--base` value tells ReviewHub which revision you edited, so a stale draft cannot overwrite newer work.

You can replace `-` with a path to a UTF-8 HTML file up to 4 MiB. ReviewHub saves the source and renders a restricted reading copy. Use headings, tables, lists, collapsible sections, and embedded PNG, JPEG, or WebP images. The reader strips author scripts, custom styles, and external resources. [PDF support is planned in issue #1](https://github.com/DWJCW/ReviewHub/issues/1).

## Connect an agent

| Scope | How to connect | What the agent can do |
| --- | --- | --- |
| One local document | Configure your MCP client to launch `python3 -m reviewhub mcp field-notes` from the repository root. | Read versions and comments and append replies. Add `--allow-publish` to permit revisions. Audio appears as metadata. |
| A private library | Set up [private access with Tailscale](deploy/README.md), then open `/install` on your own ReviewHub host for the Skill and workspace MCP client. | Browse workspaces, find open threads across versions, fetch original recordings, reply, and publish. Choose `install --read-only` to omit remote write tools. |

Try this request with the workspace agent.

> List open questions across my workspaces. Quote each passage and tell me which version it came from. Draft replies here for my review. Leave the document and discussion unchanged.

Workspaces organize projects within one owner's library. Moving a document carries its versions and comments with it. Devices authorized for that owner can access the whole library. Use the private deployment for phone access and keep the local server on loopback.

### Optional answers in the reader

On a [configured private host](deploy/README.md#optional-question-answers), choose **Ask AI** on an open question. The host runs Codex to answer with the highlighted passage, nearby text, recent replies and any voice note. The answer appears in that thread. Document edits still require a separate publication. Model processing is external and off by default.

### Ask about one comment

For a local library, copy an open comment's ID from its thread. Replace `COMMENT_ID` below. **This command sends the selected comment to a model** through your signed-in `codex` client. You can substitute `agy` if you use that client.

```sh
python3 -m reviewhub ask field-notes 1 COMMENT_ID codex --send
```

ReviewHub sends the title, version, tag, selected text, comment, and any attached audio. Confirm you have permission to share them. The reply prints in your terminal. Adding `--post` appends it to the thread immediately.

ReviewHub stores the original recording (up to 8 MiB) without automatic transcription. WAV and MP3 can go directly to an audio-capable model. For trusted WebM, Ogg, or MP4 recordings, add `--convert` to create a WAV copy with local FFmpeg. The original stays intact.

## Keep a backup

The browser's JSON export covers one revision's comments and audio metadata. To preserve the complete SQLite library, including original HTML and recordings, choose a new file in a private directory.

```sh
python3 -m reviewhub backup "$HOME/reviewhub-backup.sqlite3"
```

Use `python3 -m reviewhub --data DIR` before the subcommand to select a different library. The directory must belong to you and have mode `0700`. Protect backups and any files cached by your agent client.

## Development

Run `python3 -m unittest discover -v` from the repository root. The optional browser test in `tests/browser.cjs` uses Playwright Core, Chromium, a temporary library, and a simulated microphone.

[Contributing](CONTRIBUTING.md) | [Security model](SECURITY.md) | [Design references](docs/references.md)
