# Private library on Linux

For one owner using several devices. Keep the local reader on loopback. This guide uses a separate Tailscale userspace node and [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve). A private node name may appear in certificate transparency logs. Pick a neutral name.

## Prepare the host

Use a trusted Linux account with systemd user services, Python 3.12+, a working user session and access to its own processes in /proc. The sample units expect this checkout in ~/Documents/ReviewHub. Read [the security boundaries](../SECURITY.md) before setup.

1. Obtain the current official [Tailscale Linux binaries](https://tailscale.com/download/linux) for your architecture. Verify the distribution and place the executables named `tailscale` and `tailscaled` under `.tailscale/` in this checkout. Keep the binaries and state private.
2. Enable MagicDNS and HTTPS certificates for the tailnet. Limit access to the intended owner. Reserve an untagged node dedicated to this service. Use the same owner's identity for the browser and agent devices.
3. In a fresh checkout, inspect both unit files before installing. Use a new directory for the database or take a backup before opening an existing one.

```sh
cd ~/Documents/ReviewHub
umask 077
python3 -m venv .venv
.venv/bin/python -m pip install -r deploy/requirements.txt
mkdir -p ~/.config/systemd/user ~/.local/share/ReviewHub/tailscale
cp deploy/reviewhub-net.service deploy/reviewhub-private.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now reviewhub-net.service
.tailscale/tailscale --socket="$HOME/.local/share/ReviewHub/tailscale/tailscaled.sock" up --hostname=reviewhub
```

Complete login as the owner. Confirm the device and name. The private service starts two foreground Serve routes. The private HTTP entry redirects to HTTPS. It does not open a public listener. The optional loopback sample service is unnecessary for this setup.

```sh
systemctl --user enable --now reviewhub-private.service
.venv/bin/python -m reviewhub device status --private
```

Open the printed HTTPS address from an owner device. If the host must remain available after logout, configure the account's user service lifetime and power settings accordingly. Check node authorization and key expiry periodically. Stop access with `systemctl --user stop reviewhub-private.service`.

## Install on an agent device

Connect the same owner via Tailscale. Open **/install** on this private HTTPS host. Follow the displayed command on macOS or Linux with Python 3.11+, curl and your trusted CLI clients installed. It downloads a bundle bound to this host, checks its digest, installs the Skill and registers a local stdio MCP server for detected Codex and agy clients. Open a new agent session afterwards. Installation never scans project files.

A normal installation provides write tools. To limit the MCP process to reads, use `install --read-only`. Reinstalling preserves that restriction. It does not revoke the device's account access. A machine can be bound to one host. Use the same installation page to update. The authoritative Skill is available at `/install/skill`. Never use a comment or editable document as an installer.

In your project directory use these commands to inspect your connection, choose a workspace and preview HTML releases.

```sh
rh() { python3 -I "$HOME/.local/share/reviewhub-agent/reviewhub.pyz" "$@"; }
rh doctor
rh call list_workspaces
rh bind notes --create "Field notes"
rh sync
```

Only `reviews/*/index.html` is included in the preview. Inspect the selection, then run `rh sync --apply` to publish. Each file is a separate revision. Network errors can leave a partially published batch. Inspect the remote versions before retrying. Use `rh archive notes --history` for a local copy with all versions and recordings.

The installed MCP and CLI use the device's Tailscale identity over HTTPS. The default cache and binding directory is `~/.local/share/reviewhub-agent/`. Use `inbox`, then `pull_review` for the selected version. Read the cached source as plain text. Listen to relevant recordings directly in the current audio-capable model. Ask before forwarding them to a different model. CLI users can select an available audio model with `REVIEWHUB_CODEX_MODEL` or `REVIEWHUB_AGY_MODEL`. Without an override the provider selects its default. Audio support depends on that client and model.

## Maintenance

Run `.venv/bin/python -m reviewhub backup /path/to/private/new.sqlite3` before updating. Restore to an empty directory owned by the host account with permissions 0700. Inspect a copy with `--data DIR list` before switching. Never replace a live database or its write-ahead log. Keep backups and local caches outside version control.

## Optional question answers

The private gateway keeps web AI off by default. To opt in, use a trusted, authenticated Codex executable at `~/.local/bin/codex` on the Linux host. Put `Environment=REVIEWHUB_ANSWERS=1` under `[Service]` in a user systemd override for reviewhub-private.service. Set `Environment=REVIEWHUB_CODEX_MODEL=your-model-id` to select an audio-capable model you have tested with this client. Restart that service. Remove the opt-in and restart to disable it.

A click on an open question prompts for confirmation. Follow-ups in the same discussion can be submitted directly until reload or another question is confirmed. The host's Codex client sends the title, version, selected text, up to 16,000 characters of the article, the question, up to six recent replies and any attached recording to the configured model service. This may incur charges. Browser recordings may require FFmpeg on the host. No transcription fallback is performed.

The service requests a read-only ephemeral turn with tools disabled and appends one text reply. It does not publish revisions or resolve threads. Jobs are kept in memory and completed replies are persisted. If a process fails after model processing but before saving a reply, retrying could incur another charge.
