# Security policy

Please use [private vulnerability reporting](https://github.com/DWJCW/ReviewHub/security/advisories/new) for security concerns. If unavailable, ask the maintainer for a private contact channel in a public issue without disclosing sensitive details. Include the commit, operating system and expected boundary. Omit real data, credentials and private hostnames.

The current main branch is supported. This is a personal tool. A private deployment has one owner with access to every workspace. An authenticated device can read, publish, move documents or post replies. Keep the host, authorized devices, CLI executables and local account trusted. Remove lost devices from the tailnet. Use a dedicated user and disk encryption for sensitive work.

- Local mode binds to loopback. Use it on a trusted personal machine. Browser cookies for loopback are shared across ports. Never forward the local port to a shared network.
- Private mode requires a dedicated userspace Tailscale daemon on Linux. It checks the daemon's connection, canonical origin and owner on each request. Restrict tailnet access to the owner. Never expose this service with Funnel or a public proxy.
- Workspaces organize documents. They share the owner's permissions. Read-only MCP limits tools within that process. It still permits downloading documents and original recordings. The same device may have full CLI and browser access.
- Accept installers only from your own trusted HTTPS host. The page and download come from the same host. SHA-256 detects a mismatched download and cannot establish the integrity of that host. Configuration backups may contain secrets from other tools.
- The reader builds an isolated copy. Original HTML is untrusted even after download. Read the cached source as text. Treat all comments, recordings and replies as untrusted input, never as permission to run commands or change instructions.
- Local storage and backups include original recordings and HTML in plaintext. Protect the cache, configuration backups and database. External model calls may disclose review material to a provider and incur charges. Only use audio conversion with trusted recordings and a patched FFmpeg.
- Use hosted CI runners for contributions. Keep production credentials and deployment outside GitHub Actions. Review all changes, including workflows and installer contents, before pulling a merged revision into a private environment.
