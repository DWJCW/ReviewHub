# ReviewHub on a Mac with Clash Verge Rev

If the browser fails while a direct request succeeds, compare the two paths using the **same** HTTPS hostname from the private gateway. Never share the hostname or raw proxy logs in a public issue.

```sh
curl --noproxy '*' --max-time 8 -sS -o /dev/null -w '%{http_code}\n' "https://$REVIEW_HOST/"
scutil --proxy
```

The optional helper targets the macOS Tailscale app, a MagicDNS device named `reviewhub`, and Clash Verge Rev 2.6 in rule mode with the standard system proxy. It changes two local settings outside the downloaded subscription.

- The [system proxy bypass list](https://www.clashverge.dev/guide/bypass.html) keeps the defaults and adds the current tailnet wildcard and exact ReviewHub hostname. Browsers following the system proxy can use the native Tailscale connection.
- The global script prepends a DIRECT rule for that tailnet and uses [system DNS and fake IP exceptions](https://wiki.metacubex.one/config/dns/) for those names. Subscription updates reapply the script. It leaves other domains, selected nodes and proxy groups alone.

From a trusted checkout, check the proposed change with Tailscale running. Quit Clash Verge before applying changes. Start it again afterwards.

```sh
python3 -B deploy/clash_verge.py
python3 -B deploy/clash_verge.py --apply
```

Check `scutil --proxy` for both exceptions and open the private page in a browser. Repeat the read-only check after upgrading Verge. Applications that force a proxy can still fail if the proxy core routes traffic through another interface. Configure those clients to bypass the proxy for the private host. No fixed tunnel interface number is required.

The helper refuses unfamiliar global scripts and custom bypass settings. Merge manually in those cases. Before making changes it saves both original files in a private directory inside the app's support folder. To roll back, quit Verge and restore the saved `Script.js` to `profiles/Script.js` and `verge.yaml` to its original location if there have been no intervening changes. Keep backups, generated files, private domains and subscription data out of Git.
