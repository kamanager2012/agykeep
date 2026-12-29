<div align="center">

# agykeep

**A no-proxy Antigravity CLI account keeper (formerly `agy-baton` / `agy-switch`): it only swaps the local login state (≈ how you would switch accounts yourself), then switches and resumes the conversation in one action, with quota and usage visible read-only.**

[![GitHub release](https://img.shields.io/github/v/release/kamanager2012/agykeep?color=blue&label=release)](https://github.com/kamanager2012/agykeep/releases)
[![CI](https://github.com/kamanager2012/agykeep/actions/workflows/ci.yml/badge.svg)](https://github.com/kamanager2012/agykeep/actions/workflows/ci.yml)
[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/license-CC%20BY--NC--SA%204.0-lightgrey.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Tests: 510](https://img.shields.io/badge/tests-510%20passing-brightgreen.svg)](#development--tests)
[![Platform: Linux | macOS | WSL](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20WSL-informational.svg)](#compatibility--limits)

[Why it is safe](#why-risk-is-low) · [Screenshots](#screenshots) · [Quick start](#quick-start) · [Features](#features) · [FAQ](#faq) · [Common commands](#common-commands) · [中文](README.md) · [Changelog](CHANGELOG.md)

</div>

A local manager for multiple [Antigravity CLI](https://antigravity.google) (`agy`) accounts. Unlike
proxy / relay setups, it **never touches model requests** — it only replaces this machine's agy login
credential, automating the same "log out → log in again" step you would do by hand, then combining
account switching with conversation resume in one action, with plan quota and token usage shown
read-only.

- **Low risk** — no reverse proxy, no forwarding or intercepting of agy requests; it atomically
  replaces the local credential file (equivalent to switching accounts manually). No account
  sharing, no relay.
- **Compliant by design** — login and quota are delegated to the official `agy` (`agy acp --login` /
  `agy -p /usage`); no Google-internal endpoints, no self-built OAuth, no automated account rotation;
  no telemetry, no cloud; the Web UI is loopback-only with a per-process session token; files are `0600`.
- **Convenient** — switching resumes the conversation; encrypted pre-switch snapshots and preflight;
  quota, per-request logs and token usage are shown read-only; MCP, parallel profiles, desktop/IDE
  and GCP project-mode sync, terminal TUI picker, desktop window, and `380×540` mini switcher.
- **Lightweight** — a multi-file Python package (standard library only, no third-party runtime deps);
  after install it is one launcher plus one app directory.
- Non-commercial project, CC BY-NC-SA 4.0. Not affiliated with Google.

![Dashboard](docs/screenshots/en/dashboard.png)

## Screenshots

All 6 screenshots below (hero dashboard above + Accounts, Request Logs, Usage, Settings, and Mini Quick-Switcher) are generated from synthetic data by `python3 tools/screenshots.py` without real accounts; Chinese UI is under [docs/screenshots/zh](docs/screenshots/zh).

<table>
<tr>
<td align="center" width="50%"><img src="docs/screenshots/en/accounts.png" alt="Accounts: card / list views, groups and tags, sorting and pagination, switching and details" width="430"><br>Accounts: card / list views, sort &amp; pagination</td>
<td align="center" width="50%"><img src="docs/screenshots/en/requests.png" alt="Request log: per-request ledger with filters and estimated account attribution" width="430"><br>Request logs: per-request ledger</td>
</tr>
<tr>
<td align="center"><img src="docs/screenshots/en/usage.png" alt="Usage: trends, model share, project ranking" width="430"><br>Usage analytics</td>
<td align="center"><img src="docs/screenshots/en/settings.png" alt="Settings: language, official agy login and quota, parallel profiles, backup and self-check" width="430"><br>Settings &amp; ops</td>
</tr>
<tr>
<td colspan="2" align="center"><img src="docs/screenshots/en/mini.png" alt="Quick-switcher mini window: compact 380×540 popup showing Gemini/Claude 5h bars, best-switch and session restart" width="300"><br>Quick-switcher mini window (<code>agykeep app --mini</code> / <code>380×540</code>)</td>
</tr>
</table>

## The problem

Antigravity CLI stores exactly one Google login at a time, in a plain local file:
`~/.gemini/antigravity-cli/antigravity-oauth-token-unified` (with its 0-byte `antigravity-oauth-token-unified-session` marker
for `agy 1.6.1+`) or legacy `antigravity-oauth-token`. Switching accounts usually means logging out,
going through the browser again, and losing the running session — which happens many times a day
when you juggle accounts or run out of quota.

`agykeep` makes these trade-offs:

1. Keep a local account library; replace the credential file atomically
   (`os.replace` + `flock` + backup) and read it back to verify.
2. A running `agy` process caches its credentials in memory and is **not** hot-swapped. So switching
   means starting the *next* process with the new account in the *same* conversation: after a
   verified switch, the current terminal is `exec`'d into `agy --continue`
   (or `agy --conversation <ID>`).
3. Already-running windows keep the old account — that is expected. Use `--restart` for an explicit
   take-over (it interrupts the current turn).
4. Writes touch only credential files and the account library: no process injection, no proxying.

## Why risk is low

Think of it as a **manual account switcher, automated**: every time `agy` starts it reads the local
`~/.gemini/antigravity-cli/antigravity-oauth-token-unified` (with `-session` marker) or legacy `antigravity-oauth-token`;
this tool only atomically replaces that credential with another logged-in account (and removes any stale file of the other format), and the next `agy` process reads it through its normal
startup path — **exactly equivalent** to logging out and logging in again by hand.

What it explicitly does not do: forward or intercept model requests, modify request headers or the
protocol, share or relay accounts, or upload data.

| Dimension | agykeep | Proxy / relay setups |
| --- | --- | --- |
| Model request path | Does not pass through this tool; agy talks to Google directly | Forwarded through a local proxy, protocol / requests may be rewritten |
| Credentials & accounts | Swaps the local login state only, no sharing | Often shared accounts, account pools, relay services |
| Data | No telemetry, no cloud; logs parsed locally, read-only | May depend on proxy logs or cloud services |
| Extra risk | Only the terms / risk checks that apply to multi-account use | Proxy fingerprints, shared-account risk, etc. |

**Boundary, stated plainly:** multiple accounts are still subject to Google's terms of service and
account risk checks. This tool removes the extra risk introduced by proxying / interception /
sharing and brings the risk down to the same level as switching accounts manually — it cannot
promise an account will never be flagged.

Quota and usage are **read-only**: quota runs the official `agy -p /usage` in an isolated HOME,
usage is parsed from agy's local conversation logs and store on this machine; nothing is uploaded or
written back to the service.

## Features

| Capability | What you get |
| --- | --- |
| **Switch + resume** | `use` swaps the credential and then `exec`s `agy --continue` — one action; `--restart` takes over old windows; recaptures the old token and takes an encrypted pre-switch snapshot first |
| **Account library** | Adopt / add via official `agy acp --login` / import from cc-switch and Antigravity-Manager / groups & tags / export & restore |
| **Quota & usage** | Official `agy -p /usage` 5-hour + weekly pools, reset countdowns, per-request ledger and token usage |
| **Ledger & monitoring** | Per-request log, token usage, cost estimates, usage analytics, single-line status |
| **Conversation reader** | Fold local conversations by round (messages / tools / changed files / failures), outline, All / Chat / Changes views, message filter, grouping by time or project with search, copy / export Markdown (CLI `conv --md`) |
| **Multi-target & GCP** | `--target desktop/ide/all` syncs desktop state and IDE-compatible credentials; GCP pay-as-you-go project mode syncs `settings.json` |
| **Preflight / diagnostics / TUI** | `preflight` read-only checks, `netcheck` DNS/TCP/TLS-handshake-only diagnostics (plus environment override check), `pick` terminal picker, `use --json` for scripts |
| **Integrations** | MCP tools, parallel instances, desktop client window (no auto-switching) |
| **Extensions** | Manage agy MCP servers (stdio / Streamable HTTP) and global prompt presets: import / templates / enable-disable / edit / delete; syncs to agy's `mcp_config.json` and `AGENTS.md` with pre-write backups and reversible restore (unmanaged entries untouched) |
| **Navigation & layout** | Whole page centered at a 1440px max width (side gutters, never pinned to the screen edge on wide monitors); desktop left sidebar grouped into Overview / Analytics / Configure with icons, collapsible to a 68px icon rail with remembered state; ≤900px switches to a top hamburger button + slide-out drawer (backdrop / Esc / auto-close on navigation); header shows the current page and light/dark toggle, while Mini switcher / Restart sessions live in the sidebar footer; CN/EN and light/dark themes |
| **Risk & security** | No proxy / no sharing / no telemetry, loopback-only listener + session token, AES-256-GCM encrypted snapshots/backups, backup / rollback, CN/EN UI |

- **One-command switching** — CLI (`agykeep use`), local Web UI, and desktop client window
  (card / list views).
- **Desktop client** — `agykeep app` opens a standalone window via browser `--app` mode
  (no address bar, taskbar icon, Alt-Tab); `agykeep app --mini` (or the sidebar "Mini switcher" button)
  opens a compact `380×540` quick-switcher. `agykeep app --install` installs `~/Applications/agykeep.app`
  on macOS, a `.desktop` launcher (with Mini action) on Linux, and Windows desktop / Start-Menu shortcuts on WSL.
- **Account library** — import the current `agy` login, add accounts via the official
  `agy acp --login`, batch-import from [cc-switch] / Antigravity-Manager, paste credential JSON,
  full export/restore; groups, tags, manual ordering, filters, preset / clickable-header sorting,
  and auto-pagination (`> 12`).
- **Quota monitoring** — runs the official `agy -p /usage` and displays 5-hour / weekly pools
  (Gemini and Claude/GPT) plus reset countdowns, read-only. Refreshes run in the background
  (8 workers by default, adjustable with `AGYKEEP_QUOTA_WORKERS=1..16`): the request returns
  immediately, the UI polls every 650ms and updates each account as it completes, and refresh
  buttons switch to "Refreshing…". Per-account latency is still dominated by official CLI startup.
  Successful refreshes clear stale re-login flags; transient upstream failures retry once and keep
  the last good quota marked stale/failed, and the batch end reports the actual failure count.
- **Refresh / re-login** — the official agy refreshes its own token; when login is required the UI
  tells you to run official `agy acp --login` instead of refreshing on your behalf.
- **Usage ledger** — real token usage (input / output / cached / thoughts) parsed from the agy
  conversation store (`gen_metadata`), costs estimated from the built-in price table.
- **Custom pricing** — the Pricing button on the Usage page lets you maintain per-million-token
  prices (input / output / cache read / cache write, USD) by model ID or prefix, stored locally in
  `<config dir>/pricing.json` (`0600`); import official Google / Anthropic / OpenAI prices from the
  public **models.dev** catalog with checkboxes (only the fixed public JSON is fetched on explicit
  click; no local data or credentials are uploaded). Lookup prefers an exact model ID, then strips
  `-high` / `-tiered` / `-orchestrator`-style suffixes to the base model, then the longest prefix;
  `.` / `_` / `-` are equivalent. After a price change, historical costs in Usage, the heatmap,
  Request Logs and exports are recalculated automatically.
- **Request log** — a per-request ledger shaped like cc-switch's usage page: tabs for
  Request Logs / Providers / Models, columns for time / app / provider / model / cost / new input /
  output / cache hit / cache write / hit rate / speed / TTFT / duration / status code / account,
  filterable by model, window, status and account, paginated; click a row for request details (with a
  link back to the conversation), and pick visible columns from the Columns menu (status and account
  are hidden by default). The account column is an **estimate** derived from this tool's switch
  history by time window (the session log has no account field, so switches made elsewhere cannot be
  attributed).
- **Annual usage heatmap** — a permanent 365-day (53 weeks × 7 days) heatmap on the Usage page with
  month labels, 5 levels and hover tooltips; click a day to expand its tokens / requests / cost /
  cache hit rate, 24-hour trend and model breakdown; click one day and **Shift-click** another to
  select a date range and filter the whole Usage page (one-click clear in the header). Request counts
  come from the request log when available and fall back to generations with a notice; dates beyond
  detail retention show a daily summary only. The selected range also applies to exports.
- **Usage export** — the Export button on the Usage and Request Logs pages downloads **CSV**
  (request log only, UTF-8 with BOM) or **Excel `.xlsx`** (Overview / Request Log / Providers /
  Models / Daily Stats, generated with the standard library and no new dependencies), scoped to the
  current filter or all history (the Usage page includes the heatmap date range; the Request Logs
  page includes its time / model / status / account filters). Exports are generated locally and
  contain no credentials, prompts, or conversation content; CSV cells starting with `= + - @` are
  guarded against formula injection.
  Tokens and timestamps come from the agy session log `transcript_full.jsonl`; models and
  millisecond first-token / streaming durations come from the conversation store (`steps` +
  `gen_metadata`) — the same source cc-switch uses for agy (see NOTICE). agy does not record cache
  writes (—), costs come from a public price table, and speed / TTFT / duration are session-log
  data rather than proxy measurements, so they carry ≈.
- **Restart session picker** — "Restart agy sessions" first lists the running herdr / tmux / bare-terminal
  sessions (working directory, inferred conversation, pid) and lets you restart only the checked ones;
  it also searches saved conversations and resumes one with `agy --conversation <ID>` in a new window
  under the current account, instead of gambling on which conversation `agy -c` picks.
- **Conversation reader** — local conversations fold into rounds (each prompt plus its tool calls / replies,
  with message, tool-call, changed-file and failure counts; failed steps are red), with an outline panel,
  All / Chat / Changes views, message filtering, expand / collapse all, and older-message loading. The
  conversation list groups by time or project (workspace) with search; any conversation can be copied or
  exported as Markdown (`.md`), and the CLI offers `agykeep conv <ID> --md`. Parsing is local and read-only:
  no agy conversation file is modified, and there is no delete-conversation action.
- **Manual switching** — switch to any account and resume the conversation in one action; no
  automated rotation or background quota-based switching (the official terms and CLI maintainer
  forbid automated account rotation).
- **Pre-switch safety net** — every switch first recaptures the old account's latest token, then
  takes an **AES-256-GCM encrypted snapshot** with a local random key before writing the new
  credential (`~/.config/agykeep/snapshots/`, newest 30 kept); `agykeep snapshots` lists / restores /
  prunes them. `agykeep backup --encrypt` creates passphrase-encrypted backups
  (PBKDF2-HMAC-SHA256 + AES-256-GCM); `restore` auto-detects plain or encrypted backups.
- **Multi-target & GCP project mode** — `use --target desktop` syncs Antigravity desktop state per
  the `app_storage.json` contract and removes `credential-user-scope`; `--target ide` writes
  jetski / oauth_creds / `google_accounts.json` (merging and keeping `old` history); `--target all`
  does all three. GCP pay-as-you-go accounts (top-level `auth_method="gcp"` + `project_id`) sync
  `settings.json`'s `gcp: {project, location}` block (consumer accounts clear `gcp` and stale
  `modelProvider="gemini"`); a consumer and different GCP-project accounts for the same email coexist.
- **Preflight, diagnostics & terminal UX** — `agykeep preflight [account]` is a read-only check of
  running sessions / keyring / sync targets / writable credentials; `agykeep netcheck` only performs
  DNS, TCP and TLS handshakes plus local log scanning (**no HTTP requests, no credentials**) and a
  read-only check for environment variables that override agy config (`AGY_LLM_GATEWAY_*`, legacy
  `GEMINI_API_KEY` / `GOOGLE_GEMINI_BASE_URL`, from the current process and shell startup files;
  values are masked and only `unset` / manual-edit advice is shown — rc files are never modified);
  `doctor` reports it too;
  `agykeep pick` is a pure-stdlib terminal TUI picker; `agykeep use <account> --json` emits redacted
  JSON for scripts (without launching agy). The Web UI's Settings → General → Security & diagnostics
  panel provides preflight, network diagnostics, encrypted snapshots and backup management; account cards,
  the list view and account details let you pick `cli|desktop|ide|all` next to the switch button, and the
  pre-switch confirmation shows the upcoming snapshot, sync targets, `settings.json` action and preflight,
  with a post-switch result summary (snapshot / sync / warnings). Cards and rows show a GCP badge; account
  details and Settings → Account show the current mode and a read-only `settings.json` preview, and GCP
  imports / official login additions show an explicit notice.
- **Status line** — `agykeep statusline` can feed agy's statusLine.
- **MCP** — expose account lookup, recommendation and quota queries to orchestrators such as
  Claude Code or Codex; no switching tool (switching is manual only). Not a proxy.
- **Extensions (MCP servers / global prompts)** — the Web UI "Extensions" page manages agy's
  `~/.gemini/config/mcp_config.json` (stdio / Streamable HTTP, templates fetch / time / memory /
  sequential-thinking / context7, import unmanaged entries, toggle via `disabled: true`, delete)
  and `~/.gemini/config/AGENTS.md` (prompt presets, one active at a time; the original content is
  auto-saved as a “Raw prompt” with a baseline before the first enable, disabling restores it;
  external edits are collected back into the active preset). Local files only, no network; every
  overwrite is backed up to `<config dir>/backups/extensions/`, the library `extensions.json` is
  `0600`, and MCP env / headers stay local and never enter logs or audit records.
- **Parallel instances** — `agykeep run <account>` + `agykeep profile` run another account in
  an isolated `--gemini_dir`.
- **Operations** — `doctor`, `backup` / `restore` (plaintext `0600 tar.gz` or passphrase-encrypted
  with `--encrypt`), `snapshots` management, `/healthz`, audit log, upgrade with automatic rollback;
  the Web UI auto-checks GitHub Releases (notice only, no self-update) and surfaces connection loss /
  page script errors.
- **Security** — loopback only, per-process session token, Host / Origin / Sec-Fetch-Site checks,
  `0600` files and `0700` directories; snapshots use AES-256-GCM with a local random 256-bit key and
  encrypted backups use PBKDF2-HMAC-SHA256 + AES-256-GCM.
- **Bilingual** — Web UI and CLI help in Chinese and English (`--lang en`).

### What it does not do

- **No reverse proxy** (no forwarding or intercepting of `agy` model requests) — avoids abuse
  detection and account bans.
- **No automated account rotation / background switching**; switching is manual only.
- No Google-internal quota/eligibility endpoints, no forged User-Agent, no self-built OAuth.
- No binary patching, no request-path hooks, no TTFT / payload capture.
- No writes to the VS Code `state.vscdb` SQLite database (`--target ide` only writes compatible JSON
  files); desktop sync only updates local state files and never starts or stops the desktop app.
- No data upload; no account sharing, no relay service.

## Quick start

> **Seamless upgrade from `agy-baton` / `agy-switch`**: `v1.5.1` settles on the **`agykeep`** name. Running `./install.sh --upgrade` (or re-running `./install.sh`) atomically migrates `~/.config/agy-baton/` or `~/.config/agy-switch/` stores to `~/.config/agykeep/`, replaces legacy `agy-baton-ui` / `agy-switch-ui` and `com.agy-baton.ui` / `com.agy-switch.ui` services with `agykeep-ui`, and keeps `agy-baton` / `agy-switch` as compatible CLI aliases. A plain `uv tool` / `pipx` reinstall keeps reading the legacy directory but does not copy it; run `./install.sh --upgrade` first if you want the migration.

**Requirements:** Linux, macOS, or WSL, Python 3.9+, `agy` installed and logged in at least once.

Option 1 (`uv` / `pipx`, zero third-party dependencies):

```bash
uv tool install git+https://github.com/kamanager2012/agykeep
# or: pipx install git+https://github.com/kamanager2012/agykeep
agykeep doctor && agykeep import
agykeep service install    # configures systemd --user (Linux/WSL) or launchd (macOS)
```

Option 2 (git clone + installer, shortest path):

```bash
git clone https://github.com/kamanager2012/agykeep.git && cd agykeep
./install.sh --all
agykeep doctor && agykeep import
```

| Install option | Command | What you get |
| --- | --- | --- |
| CLI only | `./install.sh` or `./install.sh --no-service` | `~/.local/bin/agykeep` (`AGYKEEP_NO_SERVICE=1` skips service setup) |
| CLI + Web UI service | `./install.sh --service` (`--systemd` alias) | `127.0.0.1:3799`, auto-start (`systemd --user` or macOS `launchd`) |
| CLI + service + launcher | `./install.sh --desktop` / `--all` | Desktop / `.app` / Start-Menu icons |
| Upgrade | `./install.sh --upgrade` | Backup old app dir/launcher → atomic swap → restart → version-checked health check; auto-rollback on failure (`uv tool install agykeep` / `pipx install agykeep` when installed that way) |
| Rollback | `./install.sh --rollback` | Restore the previous app dir and launcher (also supports rolling back a migrated 1.2.x single-file install) |
| Uninstall | `./install.sh --uninstall` | Remove CLI, service, launchers and app dir, keep data (`--purge --yes` deletes data) |

The installer supports `--sha256 <digest>`: get the release tree digest from `python3 tools/release_digest.py`, then verify on install.

First run:

```bash
agykeep doctor            # environment check (agy, credentials, logs, permissions, lock)
agykeep import            # adopt the current agy login
agykeep add               # add a second account via official `agy acp --login`
agykeep list              # accounts + quota
agykeep use 2             # switch to account #2 and resume the latest conversation
```

## Common commands

| Command | Description |
| --- | --- |
| `agykeep status` | Current account, quota, running agy sessions |
| `agykeep list` / `ls` | Accounts (quota, credential expiry, re-login flags) |
| `agykeep use <index\|email\|id>` | Switch + resume the latest conversation (interactive default) |
| `agykeep use --best` | Pick the best account by combined remaining quota |
| `agykeep use 2 --conversation <ID>` | Switch and resume a specific conversation |
| `agykeep use 2 --switch-only` | Switch only, do not launch agy (scripts) |
| `agykeep use 2 --restart` | Take over: stop old sessions, restart and resume in place |
| `agykeep use 2 --verify` | Run `agy models` after switching |
| `agykeep use 2 --target desktop --target ide` | Sync desktop state / IDE-compatible files (`--target all` for both; `cli` is always written) |
| `agykeep use 2 --switch-only --json` | Switch only and print redacted JSON (no agy launch, no tokens/credentials) |
| `agykeep preflight [account]` | Read-only checks: disabled/scope/credential writability/running sessions/keyring/sync targets (`--json`) |
| `agykeep netcheck` | DNS/TCP/TLS handshake + local log diagnosis + environment override check (`--no-connect` for local checks only; no HTTP requests) |
| `agykeep pick` | Terminal TUI account picker and switch (↑/↓ or j/k, Enter, q; stdlib only) |
| `agykeep snapshots [list\|restore <file> --force\|prune --keep N]` | List / restore / prune encrypted pre-switch snapshots (`--json`) |
| `agykeep conversations` | List local conversations (`conversation_summaries.db`) |
| `agykeep conv [ID] [--limit N] [--md] [--json]` | Read a conversation; `--md` prints Markdown for copying / archiving |
| `agykeep refresh [account]` | Run the official agy `/usage` once so it refreshes the token |
| `agykeep quota` | Official `agy -p /usage` pools (`models` is retired) |
| `agykeep usage --days 7` | Token ledger (`--md` exports Markdown) |
| `agykeep watch` | Read-only log watch with notices; never switches |
| `agykeep statusline` | Single-line status (for agy statusLine) |
| `agykeep app` / `app --mini` / `app --install` | Desktop window / `380×540` mini switcher / install OS launcher (`.app` / `.desktop` / Win shortcuts) |
| `agykeep service status\|install\|restart\|uninstall` | Cross-platform background UI service (`systemd --user` or macOS `launchd`) |
| `agykeep serve --open` | Open the local Web UI (browser tab) |
| `agykeep mcp` | MCP stdio server (`--print-config` prints client config) |
| `agykeep run <account> -- <agy args>` | Run another account in an isolated config dir |
| `agykeep profile list\|start\|stop\|clone-config` | Manage parallel instances |
| `agykeep backup [--encrypt]` / `restore <backup> --force` | Back up / restore the library and quota history (`--encrypt` = AES-256-GCM passphrase encryption; restore auto-detects) |
| `agykeep import-am` / `import-ccswitch` | Import accounts from AM / cc-switch |
| `agykeep dedupe` / `remove` | Merge duplicates / remove an account |
| `agykeep doctor` | Full self-check |

See `agykeep <command> --help` for every flag.

### Pre-switch safety, multi-target sync & GCP mode

- **Pre-switch snapshot**: the order is "recapture the old token → encrypted snapshot → write new live credential → read-back verification → sync targets / GCP settings".
  Snapshots are encrypted with `<CONFIG_DIR>/snapshot.key` (`0600`, random key) into `snapshots/YYYYmmdd-HHMMSS-pre-switch.tar.gz.enc`;
  the newest 30 are kept automatically and a snapshot failure only warns without blocking the switch.
  `agykeep snapshots restore <name> --force` backs up current data first.
- **`--target` semantics**: `cli` is always written; `desktop` / `ide` are optional additional targets (repeatable), `all` means all three;
  the legacy `--full-sync` still works and is equivalent to adding `ide`.
  - Desktop: Linux `~/.config/Antigravity` and `~/.config/antigravity`, macOS `~/Library/Application Support/Antigravity`, Windows `%APPDATA%/Antigravity`
    (`AGY_DESKTOP_HOME` overrides). Only when the directory exists it removes `credential-user-scope` and updates the last-login email and GCP flag
    in `app_storage.json`; corrupt JSON is skipped with a warning.
  - IDE: writes `jetski-standalone-oauth-token`, `oauth_creds.json` and `google_accounts.json` (merging and preserving `old` history; corrupt files are not overwritten); never writes `state.vscdb`.
- **GCP pay-as-you-go**: an account is GCP when the credential has `auth_method == "gcp"` and a `project_id`; `region` defaults to `global`.
  After each switch it sets `settings.json`'s `gcp` block to `{project, location}` (creating the file if needed); consumer accounts clear the `gcp` block;
  both remove a conflicting `modelProvider == "gemini"` while preserving all other settings.
  Identities are keyed by `(sub/email, project)`, so a consumer and different GCP-project accounts for the same email coexist in the library.
- **Guards & force**: `disabled` accounts, or credentials whose recorded OAuth scopes lack `aicode`, are blocked unless `--force` is given (which adds a warning);
  `requires_reauth` still blocks; `ineligible_reason` only warns. `preflight` is read-only and offline: run `agykeep preflight <account>` first.
- **Scripts & diagnostics**: `use --json` prints redacted output only (no agy launch, no tokens/credentials); `netcheck` only performs DNS/TCP/TLS handshakes
  and local log scanning — no HTTP requests, no Google credentials — and masks proxy URL credentials.

## How switching and resuming work

| Fact | Consequence |
| --- | --- |
| agy reads `antigravity-oauth-token` on every start | After the swap, **new** processes use the new account |
| A running agy caches its refresh token in memory | Open windows do not hot-swap, and may write stale credentials back |
| Conversation history is account-independent (`conversations/<ID>.db`) | Switching does not lose history; `agy --continue` resumes it |
| `use` execs into `agy -c` in an interactive terminal | Switching + resuming become one command, one action |

Three common situations:

| Symptom | Cause | Handling |
| --- | --- | --- |
| A new agy uses the new account | Normal | File written and verified |
| An open window still uses the old account | In-memory credentials are not hot-swapped | Run `agykeep use <account>` in a new terminal; exiting the old window is enough |
| It reverts to the old account later | The old session wrote its credentials back | The UI flags "switch reverted"; use `--restart` for an immediate take-over |

## Desktop client & Web UI

The Web UI is a local service (`agykeep serve`, loopback only). The desktop client wraps the same
interface in a standalone application window:

```bash
agykeep app                 # start the service and open the app window (browser --app mode)
agykeep app --mini          # open a compact 380×540 quick-switcher (/#/mini)
agykeep app --install       # install OS launchers (macOS .app / Linux .desktop / WSL Win shortcuts)
agykeep app --install --run # install, then open immediately
agykeep app --browser edge --size 1360,940   # pick browser / window size
agykeep serve --open        # or just open a browser tab
```

- **macOS**: `app --install` builds `~/Applications/agykeep.app` for Spotlight / Dock; natively supports Terminal.app / iTerm2, `security -i` Keychain, and Notification Center.
- **Windows (WSL)**: `app --install` creates desktop and Start-Menu shortcuts; double-click to open, with no console window, starting the WSL service on demand.
- **Linux desktops**: installs a `.desktop` launcher into the application menu (including a Mini quick-switcher action).
- The window is only a shell around the Web UI: the backend is still the `127.0.0.1:3799` local service, and the security model is unchanged. Use the sidebar "Mini switcher" button anytime to open `#/mini`.

| Page | Contents |
| --- | --- |
| Dashboard | Account health ring, quota family cards, best-account picks (Gemini / Claude / balanced), current-account quota, conversation resume |
| Accounts | Groups / tags / filters, card or list view, `⋯` & clickable-header sorting, >12 auto-pagination, target picker (cli / desktop / ide / all) + pre-switch confirmation and result summary, details (GCP mode / settings.json preview / preflight) |
| Request Logs | Per-request ledger (Request Logs / Providers / Models tabs): time / app / provider / model / cost / new input / output / cache hit / cache write / hit rate / speed / TTFT / duration / status code; filter by model, window and status, paginated, click a row for request details and a link back to the conversation, toggle columns; Export button for CSV / Excel (current filter or all history) |
| Usage | Annual heatmap (53 weeks × 7 days; click a day for tokens / requests / cost / cache hit rate / hourly trend / models; Shift-select a range to filter), custom pricing (manual overrides + choose from official models.dev prices, history recalculates), trends, 24-hour distribution, model share, per-model throughput, cost, project ranking, quota snapshots; Export button for CSV (request log only) or Excel (Overview, Request Log, Providers, Models, Daily Stats) |
| Extensions | MCP servers: add via form / template, toggle, edit, delete, import unmanaged entries from `mcp_config.json`, out-of-sync notice and resync; Prompts: CRUD presets, one active at a time, reversible enable/disable (original saved as “Raw prompt”, restored on disable), import current `AGENTS.md`, notice for other global rule files |
| Settings | General / Account / Advanced / About: language, official agy login & quota notes, account mode & settings.json preview, parallel instances, backup management / restore / prune and self-check |

The page sits in a centered container up to 1440px wide (with side gutters instead of touching the screen edges); on desktop the app uses a grouped left sidebar (collapsible to an icon rail); narrow screens switch to a top menu button plus slide-out drawer. The top-right theme button toggles light/dark, the sidebar footer hosts the Mini quick-switcher and (when agy is running) Restart agy sessions, and Chinese/English is changed in Settings → General. In the light theme, form inputs, off-state toggles, toasts and dialogs use white surfaces instead of leftover dark blocks.

Service operations (cross-platform `agykeep service`):

```bash
curl -fsS http://127.0.0.1:3799/healthz                 # health (loopback, no auth)
agykeep service status                               # inspect platform service (systemd / launchd)
agykeep service restart                              # restart service (or install / uninstall)
# Linux/WSL logs: journalctl --user -u agykeep-ui.service -f
# macOS LaunchAgent logs: ~/.config/agykeep/logs/ui.log
```

## Why there is no auto-switch

`agykeep` deliberately does **not** offer automated account rotation or background quota switching:

- Google's [Antigravity Terms](https://antigravity.google/terms) prohibit using Antigravity OAuth
  tokens in third-party software, repurposing the service as a raw model proxy, or sharing/pooling accounts;
- the Antigravity CLI maintainers explicitly forbid automated account rotation and background
  orchestrators in [antigravity-cli#1493](https://github.com/google/antigravity-cli/issues/1493);
- automated rotation upgrades the risk of manual switching into account-risk territory, which
  conflicts with this project's boundary of "no proxy, no sharing, no extra risk".

So `agykeep watch` only reads the agy log and prints a notice that an account may be low on quota;
it never changes credentials. You switch manually through the CLI / Web UI (`agykeep use`). This is a
product boundary, not an omission.

## Data and file layout

| Path | Contents |
| --- | --- |
| `~/.config/agykeep/accounts.json` | Account library (credentials, groups/tags, settings, active account; `0600`) |
| `~/.config/agykeep/quota_cache.json` | Quota cache |
| `~/.config/agykeep/quota_history.jsonl` | Quota snapshots (usage trend) |
| `~/.config/agykeep/usage-cache.json` | Token-ledger disk cache |
| `~/.config/agykeep/backups/` | Manual / upgrade backups (plaintext or passphrase-encrypted, newest 10 kept) |
| `~/.config/agykeep/snapshots/` | Encrypted pre-switch snapshots (AES-256-GCM, newest 30 kept) |
| `~/.config/agykeep/snapshot.key` | Local snapshot key (32 random bytes, `0600`; override with `AGYKEEP_SNAPSHOT_KEY_FILE`) |
| `~/.config/agykeep/profiles/` | Parallel-instance config directories |
| `~/.gemini/antigravity-cli/antigravity-oauth-token-unified` (+ `-session`) / `antigravity-oauth-token` | Current agy credential (supports both unified and legacy formats; atomically replaced with stale-format cleanup) |
| `~/.gemini/antigravity-cli/settings.json` | agy CLI settings; GCP switches set/clear the `gcp` block and clean stale `modelProvider=gemini` (other keys kept, `0600`) |
| `~/.config/Antigravity/app_storage.json` (platform path above) | Optional `--target desktop` sync target for last-login email / GCP flag; `credential-user-scope` is also removed |
| `~/.gemini/google_accounts.json` | Optional `--target ide` / `--full-sync` compatible active-account record (merges and keeps `old` history) |
| `~/.gemini/antigravity-cli/log/cli-*.log` | Call counts, account attribution and failure diagnostics for dashboard/settings |
| `~/.gemini/antigravity-cli/conversations/*.db` | Conversations and token usage (read-only) |
| `~/.gemini/antigravity-cli/conversation_summaries.db` | Conversation list (read-only) |

Isolation overrides: `AGYKEEP_HOME`, `AGY_GEMINI_DIR`, `AGYKEEP_LIVE`, `AGY_LOG_DIR`,
`AGY_CONVERSATIONS_DIR`, `AGY_CONVERSATION_DB`, `AGYKEEP_CACHE`, `AGY_DESKTOP_HOME`.
Encryption-related: `AGYKEEP_SNAPSHOT_KEY_FILE` (override snapshot key location), `AGYKEEP_PASSPHRASE`
(passphrase for encrypted backups, avoiding interactive prompts).

## Security model

- **Loopback only**: non-loopback binds are rejected; the systemd user service is optional.
- A random per-process session token is embedded in the page; unauthorized requests get 401/403.
- `Host` allowlist (anti-DNS-rebinding), `Origin` check, and `Sec-Fetch-Site` check (page navigation
  allows `same-site`; APIs allow only `same-origin/none`).
- Credential files are `0600`, config/backup directories `0700`; writes go through temp files +
  `os.replace`; cross-process `flock`.
- Backups before writes (plaintext safety backup + AES-256-GCM encrypted snapshot), read-back verification after switches, automatic rollback on failed
  upgrades, restorable backups.
- Encryption: automatic snapshots use a local random 256-bit key + AES-256-GCM; `backup --encrypt` derives a key with PBKDF2-HMAC-SHA256 (210,000 iterations, capped at 2,000,000) + AES-256-GCM with header fields bound by AAD; passphrases never touch disk or `argv`; an existing corrupt key file is never overwritten.
- Read-only preflight and diagnostics: `preflight` makes no network calls and does not modify the library; `netcheck` only performs DNS/TCP/TLS handshakes and local log scanning, sends no HTTP requests and no Google credentials, and masks proxy credentials.
- GCP/desktop/IDE sync only touches local config: `settings.json` changes only `gcp` / `modelProvider=gemini` and corrupt files are left untouched; no `state.vscdb` writes, no desktop process launch/kill.
- No telemetry, no proxy port, no binary patching; `--lang` / settings stay local.

See [SECURITY.en.md](SECURITY.en.md) for the threat model and vulnerability reporting.

## Compatibility & limits

- Linux, macOS, and WSL; Python 3.9+ (standard library only; optional Pillow for icon export; macOS is verified on `macos-latest` CI and mocked unit tests rather than physical Mac GUI hardware).
- agy changes over time: the `agy -p /usage` output, log format, and credential structure may change.
  Run `agykeep doctor` after upgrading agy. A conversation file that fails to parse is skipped and
  counted (shown at the top of the request log and in `doctor`), so one bad file cannot break a page.
- System keyring writes use stdin on macOS (`security -i`) and Linux (`secret-tool`) — never via `argv`, and `AGYCRED=none` disables them; keyring is unavailable under WSL, where agy itself falls back to file credentials so switching still works.
- Already-running agy processes are never hot-swapped; use `--restart` when you need it immediately.
- `--target ide` only writes compatible JSON files (jetski / oauth_creds / google_accounts) and never modifies the VS Code `state.vscdb`; `--target desktop` only updates local state files and does not restart Antigravity Desktop.
- Snapshot keys live under the same user permissions as the account library: a same-user local process that can read `snapshot.key` and `snapshots/` can decrypt snapshots (same threat model as the plaintext account library).
- Windows must be used through WSL (the desktop launcher depends on the WSL environment).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `agykeep: command not found` | Is `~/.local/bin` on `PATH`? Re-run `./install.sh` |
| New sessions still use the old account | `agykeep list` shows "file changed by X"; use `--restart` |
| Switch was refused | `agykeep preflight <account>` shows disabled / missing `aicode` scope / re-login required; `--force` overrides the first two (re-login still needs official authorization) |
| Network / region / proxy errors | Run `agykeep netcheck` for proxy TCP, DNS, Google endpoint TLS handshakes and local log hits (`UNSUPPORTED_LOCATION` / 429 / stream idle timeout) |
| Switched to the wrong account | `agykeep snapshots` lists pre-switch snapshots; `agykeep snapshots restore <name> --force` (backs up current data first) |
| Forgot encrypted-backup passphrase / missing snapshot key | Passphrases are never stored and cannot be recovered; the snapshot key is `~/.config/agykeep/snapshot.key` (without it old snapshots cannot be decrypted) |
| Quota stuck at "unknown" | Trigger a refresh in the UI or run `agykeep quota` (official `agy -p /usage`); if it still fails, `agykeep refresh` lets the official agy renew the token |
| Web UI unreachable / 401 | Is the service running on port 3799? A restart invalidates the token — reload the page |
| Empty request log | Correct `AGY_CONVERSATIONS_DIR`? Does the conversation store contain `gen_metadata` rows? |
| Empty usage stats | Correct conversation-store path, or no generation records yet |
| Upgrade failed | `./install.sh --rollback`; check `/healthz` and the journal |

More investigation notes: [docs/audit](docs/audit).

## FAQ

**How risky is it? Why "low risk"?**

Because it works like a manual account switcher: no reverse proxy, no forwarding, no request
interception. The only thing it changes is the local agy credential file, and the next process reads
it through the normal startup path — identical to logging out and logging in again by hand. Login and
quota are performed by the official agy itself; there is no account sharing and no relay service, so
it does not introduce proxy fingerprints or request rewriting. Boundary: multiple accounts are still
subject to Google's terms and account risk checks; automated rotation is especially risky, which is
why this tool is manual-only and cannot promise an account will never be flagged. See
[Why risk is low](#why-risk-is-low) and [Why there is no auto-switch](#why-there-is-no-auto-switch).

**How does this relate to cc-switch / Antigravity-Manager?**

It is an independent project with no code dependency. You can adopt their account libraries via
`import-ccswitch` / `import-am`. They focus on multi-tool configuration switching or protocol
proxying; this tool only does agy account switching + conversation resume, and explicitly avoids
reverse proxying (third-party attribution in [NOTICE.md](NOTICE.md)).

**Does switching lose the current conversation?**

No. Conversation history is not bound to an account; in an interactive terminal `agykeep use`
directly `exec`s `agy --continue`, resuming the most recent conversation by default, and
`--conversation <ID>` picks a specific one. Already-running windows keep their old account until restarted.

**Windows / macOS?**

Linux, macOS, and Windows (via WSL) are supported: macOS integrates natively with `security -i` Keychain, Notification Center, Terminal.app / iTerm2, `launchd`, and `~/Applications/agykeep.app` (verified on GitHub Actions `macos-latest` CI); Windows runs through WSL with desktop and Start-Menu shortcuts.

**Any data collection or upload?**

None. No telemetry, no cloud; credentials are used only on this machine by the official `agy`;
the Web UI listens on loopback only.

**Are the cost and account columns in the request log accurate?**

Tokens and latency come from agy's local conversation logs; costs are estimated at public API
prices; the account column is estimated from this tool's switch history (session logs do not record
accounts, and external switches cannot be attributed). These are observations, not proxy
measurements — marked with ≈ in the UI.

**Can I run several accounts at the same time?**

Yes. `agykeep run <account> -- <agy args>` together with `agykeep profile` runs parallel
instances in isolated `--gemini_dir`s; switching the default account does not affect them.

**What if quota / logs stop working after an agy upgrade?**

Quota APIs, log formats and the credential shape are reverse-engineered. Run `agykeep doctor`
after upgrading agy; unparseable conversation files are skipped and counted instead of breaking the
page, and updates may be needed.

## Development & tests

```bash
./check.sh        # local gate: compileall + bash -n + web JS node --check + ruff + unittest
AGYCRED=none python3 -m unittest discover -s tests -v    # 510 tests
```

- Package layout: `agykeep/` (modules split by responsibility + `web/` assets), launcher `bin/agykeep`, tests in `tests/`.
- Install layout: app package in `~/.local/share/agykeep/app`, launcher in `~/.local/bin/agykeep`; upgrades swap the app
  directory atomically and keep `app.bak` for `--rollback`.
- CI: GitHub Actions (`ubuntu-22.04` Python 3.9/3.12 + `macos-latest` Python 3.12, syntax checks, ruff, full test suite, and isolated install/service/app/uninstall smoke checks).
- Documentation screenshots are reproducible: `python3 tools/screenshots.py` generates Chinese and
  English sets from synthetic data (see [tools/demo_env.py](tools/demo_env.py)).
- Contribution workflow: [CONTRIBUTING.en.md](CONTRIBUTING.en.md).

## Documentation

| Document | Contents |
| --- | --- |
| [README.md](README.md) | 中文 README |
| [CONTRIBUTING.en.md](CONTRIBUTING.en.md) · [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution and release workflow (English / 中文) |
| [SECURITY.en.md](SECURITY.en.md) · [SECURITY.md](SECURITY.md) | Security model and reporting (English / 中文) |
| [CHANGELOG.md](CHANGELOG.md) | Version history |
| [docs/](docs/README.md) | Design, audit, and screenshot index |
| [docs/design/](docs/design/) | Design notes: credentials, early endpoint research, competitors (incl. removed capabilities), v1.6.0 competitor adoption |
| [tools/](tools/) | Synthetic demo data and screenshot generators |
| [docs/audit/](docs/audit/) | Production-readiness audits |
| [NOTICE.md](NOTICE.md) | Third-party attribution and license boundaries |

## License & credits

- Released under **CC BY-NC-SA 4.0** — non-commercial use only, attribution required, share-alike.
- UI patterns and switching behaviour reference
  [Antigravity-Manager](https://github.com/lbjlaq/Antigravity-Manager) (CC BY-NC-SA 4.0);
  session-log parsing for the request log references [cc-switch] (MIT); the
  token-ledger approach comes from the author's own TokDash project (relicensed with consent).
- Icons: lucide (MIT).
- Not affiliated with Google. "Antigravity" is a trademark of Google LLC.

See [NOTICE.md](NOTICE.md) for the full attribution list.

[cc-switch]: https://github.com/farion1231/cc-switch
