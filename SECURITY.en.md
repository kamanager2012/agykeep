[中文](SECURITY.md) | [English](SECURITY.en.md)

# Security Policy

agykeep is a **local tool**: it exposes no remote service, proxies no model traffic, and uploads
nothing. The boundaries below are both design constraints and the basis for severity triage.

## Trust boundaries

| Asset | Location | Protection |
| --- | --- | --- |
| agy credentials (access/refresh token, id_token) | `~/.gemini/antigravity-cli/antigravity-oauth-token`, account library | `0600` files; temp-file + `os.replace` writes; `0600` backups |
| Account library (multi-account credentials) | `~/.config/agykeep/accounts.json` | `0600` file, `0700` dir, cross-process `flock` |
| Local Web UI / API | `127.0.0.1:3799` (loopback only) | Per-process session token, `Host` allowlist, `Origin` / `Sec-Fetch-Site` checks |
| Backups | `~/.config/agykeep/backups/` | `0700`, newest 10 kept; `--encrypt` uses AES-256-GCM + PBKDF2, default plaintext files are `0600` |
| Pre-switch snapshots | `~/.config/agykeep/snapshots/` + `snapshot.key` | AES-256-GCM with a local random 256-bit key; `0600` files, `0700` dir, newest 30 kept |
| Logs / audit | journald (Linux/WSL `systemd`) / `~/.config/agykeep/logs/ui.log` (macOS `launchd`) | Actions are audited; no plaintext tokens |

## Design constraints (not vulnerabilities)

- Loopback only; non-loopback binds are rejected.
- No forwarding, interception, or replay of agy model requests; no proxy port.
- No binary patching, no process injection, no memory reads.
- The account library and plaintext backups are credentials on this machine: a local user who can
  read them could already read agy's own credential file.
- Automatic snapshots use a local random snapshot key (`snapshot.key`, `0600`) under the same
  user-permission boundary as the account library: a same-user local process that can read both the
  key and the snapshots can decrypt them. Encrypted-backup passphrases are never stored or passed in
  `argv`, and cannot be recovered if lost.
- Desktop/IDE/GCP sync only modifies explicit local config files (`app_storage.json`,
  `credential-user-scope`, jetski/oauth_creds/`google_accounts.json`, and the `gcp`/`modelProvider`
  keys in `settings.json`); it never writes VS Code `state.vscdb`, never starts/stops the desktop
  app, and makes no network calls.
- Same-user local processes are outside the isolation boundary: the page embeds the session token in
  its HTML and explicitly requesting `/api/export?creds=1` can export plaintext credentials (the
  default `/api/export` returns metadata only); but a same-user process able to call the local API
  could already read `accounts.json` / agy's credential file directly. The tool therefore does not
  promise protection against same-user local processes, and process isolation is not a security
  assumption.
- System keyring writes use stdin only (`security -i` on macOS and `secret-tool` on Linux, never passing tokens in process `argv`); missing system keyring under WSL is a known limitation (`AGYCRED=none` disables keyring calls).

## Defense in depth

- Login only starts the official `agy acp --login`: no local OAuth callback listener and no code exchange; the authorization code is passed through to official agy, the temporary HOME is `0700`, credentials are `0600`, and it is removed afterwards.
- tmux pane/session names are validated and launch arguments are `shlex.quote`d.
- No Google API requests are made directly; quota comes from official `agy -p /usage` in an isolated HOME. Only the update check calls `api.github.com`; the local `/api` enforces the session token / Host / Origin and request-size limits; `/proc` scans are UID-scoped.
- Cache, quota cache, `accounts.json.bak`, and live-credential backups are tightened to `0600`; `/api` supports HEAD and rejects malformed `Content-Length`.
- Pure-stdlib AES-256-GCM and PBKDF2-HMAC-SHA256 (unit-tested against FIPS-197 / NIST vectors): envelope AAD binds format/version/alg/kdf/iter/salt, decryption verifies the authentication tag, PBKDF2 iterations are capped to 10,000–2,000,000 to prevent malicious-envelope CPU exhaustion, and an existing corrupt/wrong-length snapshot key file is never overwritten.
- Automatic pre-switch snapshots and manual encrypted backups encrypt sensitive contents; passphrase precedence is `--passphrase-file` > `AGYKEEP_PASSPHRASE` > interactive prompt, and passphrases never touch disk, logs, or `argv`.
- `preflight` is read-only and offline; `netcheck` only performs DNS/TCP/TLS handshakes (direct or via HTTP(S) proxy CONNECT) and local log-pattern scanning, sends no HTTP requests and no Google credentials, and masks proxy URL credentials; `use --json` does not launch agy and prints redacted fields only.
- Web UI endpoints `GET /api/preflight`, `GET /api/netcheck`, `GET /api/snapshots`, `GET /api/backups`, `GET /api/gcp/status`, `GET /api/switch/preview`, `POST /api/backup`, `POST /api/snapshots/restore`, `POST /api/snapshots/prune`, `POST /api/backups/restore`, and `POST /api/backups/prune` are protected by the existing Host / Origin / Sec-Fetch-Site / per-process session token checks.
- Snapshot restore requires an explicit `force=true` and only accepts `.tar.gz.enc` file names inside the snapshot directory (path traversal rejected), making a safety backup first.
- Backup restore requires an explicit `force=true` and only accepts non-hidden, non-symlink regular `.tar.gz` / `.tar.gz.enc` files inside the backup directory (path traversal and symlinks rejected, content checked against the extension), creating a `pre-restore-*.tar.gz` safety backup first. Encrypted-backup passphrases travel only in same-origin JSON request bodies in memory, are never echoed/logged/stored, audit records only the file name and encryption flag, and the endpoint accepts no passphrase-file path.
- `GET /api/switch/preview`, `GET /api/gcp/status`, and `GET /api/backups` are read-only (no snapshots/keys created, no credentials or `settings.json` changes); the `settings.json` summary exposes only the `gcp` block, `modelProvider` and the count of other keys (never other key values), and `/api/switch` reuses redacted result fields with no token / refresh_token.
- GCP/desktop/IDE sync never overwrites corrupt JSON; desktop sync updates whitelisted keys only when directories exist; `settings.json` changes only `gcp` and `modelProvider=gemini` and preserves other settings.

## Reporting a vulnerability

Please do **not** open a public issue with exploit details. Prefer GitHub private vulnerability
reporting (Security → Advisories → "Report a vulnerability"); if unavailable, open a detail-free
issue requesting a security contact.

Include: affected version, reproduction steps, impact (can another local user or a local web page
exploit it?), and suggested fixes.

## Supported versions

| Version | Supported |
| --- | --- |
| Latest release | ✅ |
| Older versions | Only if the issue also affects the latest release |
