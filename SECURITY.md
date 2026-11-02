# Security policy

MIA holds credentials for ad accounts, revenue platforms and app stores, and it can change ad accounts after a human approval. We take reports seriously and thank everyone who reports responsibly.

## Report a vulnerability

**Do not open a public issue, discussion or pull request for a security problem.**

Use GitHub's private vulnerability reporting: [Report a vulnerability](https://github.com/BubiApps-LTD/mia/security/advisories/new) (the repository's Security tab, "Report a vulnerability"). Please include:

- the affected version (image tag or commit) and how MIA is deployed (local, behind Caddy, Cloudflare Tunnel, Tailscale);
- the steps to reproduce, and what an attacker gains;
- a `mia doctor` report if useful: it is redacted, but check it yourself before sending. Never send a real credential, master key or customer data.

What to expect: we aim to acknowledge a report within 3 business days and to send a first assessment within 10 business days, followed by a coordinated disclosure date agreed with you once a fix is ready. We credit reporters in the advisory and the [CHANGELOG](CHANGELOG.md) unless you prefer otherwise.

## Supported versions

Before 1.0, only the newest release receives security fixes. From 1.0 on, the newest minor release of the current major version does. Upgrade instructions: [upgrade and diagnostics](docs/operations/upgrade-diagnostics.md).

## Scope

In scope, among others: authentication of the panel and MCP; the approval flow for ad-account writes (a write without a per-action human approval is a critical finding); the agent SQL sandbox; reading another project's data through a project-scoped token; credential or master key disclosure (a saved credential is never shown again, in the panel or over MCP); outbound calls outside a connector's domain allowlist; server-side request forgery; the container's runtime hardening.

Out of scope: findings that need an already compromised host or Docker daemon, a deployment that exposes port 8790 to the internet without HTTPS against the [remote access guide](docs/operations/remote-access.md), and vulnerabilities in a source's own API.

The design and its threat model: [threat model](docs/security/threat-model.md), [secrets](docs/security/secrets.md).
