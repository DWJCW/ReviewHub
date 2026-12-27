# Private gateway diagnostics

The private gateway writes owner-only JSON Lines in `diagnostics/` under the data directory. The default location is `~/.local/share/ReviewHub/diagnostics/`. A separate user timer samples local status once a minute, including when the gateway has stopped. Install it on hosts using the [default Linux layout](README.md).

```sh
cp deploy/reviewhub-diagnostics.service deploy/reviewhub-diagnostics.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now reviewhub-diagnostics.timer
systemctl --user start reviewhub-diagnostics.service
cd ~/.local/share/ReviewHub/diagnostics
tail -n 10 network-$(date -u +%F).jsonl
```

| File prefix | Includes | UTC dates retained, including today |
| --- | --- | --- |
| access | Normal responses | 3 |
| issues | HTTP 4xx and 5xx, interrupted requests, disconnects during upload and requests taking at least 1,000 ms | 7 |
| network | Private control socket response, Tailscale state, presence of a foreground HTTPS route to loopback and local check duration | 7 |

Each stream keeps up to two 512 KiB files per UTC date. The older file ends in `.jsonl.1`. Heavy traffic can displace records sooner. Cleanup runs on the first write of the day and on each timer run, even without requests. If both stop, expired files are removed on the next run. File contents total at most 17 MiB across these windows. The timer can be stopped with `systemctl --user disable --now reviewhub-diagnostics.timer`.

## Investigating a failed page load

Compare the UTC timestamp with the nearest network samples. A false gateway or route flag points to a host-side problem. A null route means the check could not determine its state. Inspect the existing service journal for startup, transport and TLS errors.

```sh
journalctl --user --utc -u reviewhub-net -u reviewhub-private -u reviewhub-diagnostics --since '30 min ago'
```

The gateway records only method and route categories, response status if available, outcome and elapsed milliseconds. Timing ends at the ASGI send and cannot confirm delivery to the browser. The timer does not make a remote HTTPS request. If the host looks healthy and no request arrived, compare DNS, Tailscale connectivity and system proxy settings on the affected device. Short outages may fall between samples. Requests rejected before the application runs can also be absent.

These files omit hostnames, IP addresses, identities, paths, query values, headers, bodies and raw error messages. The system journal has its own retention policy and may contain identifying details. Redact it before sharing.
