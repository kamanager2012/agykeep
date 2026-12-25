[中文](SECURITY.md) | [English](SECURITY.en.md)

# 安全策略

agykeep 是**本机工具**：不提供远程服务、不代理模型请求、不上传数据。下面的边界既是设计约束，
也是安全问题定级时的判断依据。

## 信任边界

| 资产 | 位置 | 保护 |
| --- | --- | --- |
| agy 登录凭据（access/refresh token、id_token） | `~/.gemini/antigravity-cli/antigravity-oauth-token`、账号库 | 文件 `0600`；写入走临时文件 + `os.replace`；备份 `0600` |
| 账号库（多账号凭据） | `~/.config/agykeep/accounts.json` | `0600`，目录 `0700`，跨进程 `flock` |
| 本地 Web UI / API | `127.0.0.1:3799`（仅回环） | 每进程会话令牌、`Host` 白名单、`Origin` / `Sec-Fetch-Site` 校验 |
| 备份 | `~/.config/agykeep/backups/` | `0700`，保留最近 10 份；`--encrypt` 为 AES-256-GCM + PBKDF2 口令加密，默认明文 `0600` |
| 切号前快照 | `~/.config/agykeep/snapshots/` + `snapshot.key` | AES-256-GCM 加密（本机随机 256 位密钥），文件 `0600`、目录 `0700`，保留最近 30 份 |
| 日志/审计 | journald（Linux/WSL `systemd`）/ `~/.config/agykeep/logs/ui.log`（macOS `launchd`） | 动作写审计日志，不记录 token 明文 |

## 设计约束（不视为漏洞）

- 只监听回环地址；非回环绑定会被拒绝。
- 不转发、不截获、不重放 agy 的模型请求；没有代理端口。
- 不修改 agy 二进制、不注入进程、不读内存。
- 账号库与明文备份是本机明文凭据：能读这些文件的本机用户本来就能读 agy 自己的凭据。
- 自动快照使用本机随机快照密钥（`snapshot.key`，`0600`），与账号库属同一用户权限边界：能同时读取密钥与快照的本机同用户进程可以解密快照；
  加密备份的口令不落盘、不进 argv，遗失后无法找回。
- 桌面端/IDE/GCP 同步只修改本机明确的配置文件（`app_storage.json`、`credential-user-scope`、jetski/oauth_creds/`google_accounts.json`、`settings.json` 的 `gcp`/`modelProvider`），
  不写 VS Code `state.vscdb`、不启动/结束桌面进程、不访问网络。
- 本机同用户进程不在隔离边界内：页面会把会话令牌内嵌在 HTML 里，显式请求
  `/api/export?creds=1` 也能导出明文凭据（默认 `/api/export` 仅导出元数据）；
  但能调用本地 API 的同用户进程本来就能直接读 `accounts.json` / agy 凭据。因此本工具不承诺防住
  本机同用户进程，也不以进程隔离作为安全假设。
- 系统钥匙串写入统一走 stdin（macOS `security -i`、Linux `secret-tool`，绝不把凭据写入进程命令行参数 `argv`）；WSL 下不可用属已知限制（`AGYCRED=none` 可显式禁用）。

## 已做的纵深防御

- 登录只启动官方 `agy acp --login`：不在本机监听 OAuth 回调、不解析/兑换授权码；授权码原样转交官方 agy，临时 HOME 为 `0700`、凭据 `0600`，结束后清理。
- tmux pane / session 名称做格式校验，启动命令参数统一 `shlex.quote`。
- 不再直接发起任何 Google API 请求；额度由隔离 HOME 中的官方 `agy -p /usage` 子进程获取。仅版本检查访问 `api.github.com`，本机 `/api` 做会话令牌 / Host / Origin 校验并限制请求体；`/proc` 扫描只看当前 UID。
- 缓存、额度缓存、账号库 `.bak` 与 live 凭据备份统一收紧到 `0600`；`/api` 支持 HEAD 且拒绝非法 `Content-Length`。
- 纯标准库实现 AES-256-GCM 与 PBKDF2-HMAC-SHA256（已用 FIPS-197 / NIST 向量单测）：信封 AAD 绑定 format/version/alg/kdf/iter/salt，
  解密校验认证标签；PBKDF2 迭代限制 10,000–2,000,000 防恶意信封耗尽 CPU；已有快照密钥文件损坏或长度错误时拒绝覆盖。
- 切号前自动快照与手动加密备份默认加密敏感内容；口令来源优先级为 `--passphrase-file` > `AGYKEEP_PASSPHRASE` > 交互式输入，口令不写入磁盘/日志/argv。
- `preflight` 只读且不联网；`netcheck` 只做 DNS/TCP/TLS 握手（直连或经 HTTP(S) 代理 CONNECT）与本机日志特征扫描，不发 HTTP 请求、不携带 Google 凭据，
  输出中代理 URL 的用户名/密码脱敏；`use --json` 不启动 agy 且只输出脱敏字段。
- Web UI 暴露的 `GET /api/preflight`、`GET /api/netcheck`、`GET /api/snapshots`、`GET /api/backups`、`GET /api/gcp/status`、`GET /api/switch/preview`、
  `POST /api/backup`、`POST /api/snapshots/restore`、`POST /api/snapshots/prune`、`POST /api/backups/restore`、`POST /api/backups/prune`
  全部受 Host / Origin / Sec-Fetch-Site / 每进程会话令牌保护。
- 快照恢复必须显式 `force=true` 且只接受快照目录内的 `.tar.gz.enc` 文件名（拒绝路径穿越），恢复前自动安全备份。
- 备份恢复必须显式 `force=true`，只接受备份目录内非隐藏、非符号链接的普通 `.tar.gz` / `.tar.gz.enc` 文件（拒绝路径穿越与符号链接，校验内容与扩展名匹配），恢复前自动生成 `pre-restore-*.tar.gz` 安全备份；
  加密备份口令仅通过同源 JSON 请求体在内存中传递，不回显、不写日志、不落盘，审计只记文件名与是否加密，且接口不接受口令文件路径。
- `GET /api/switch/preview`、`GET /api/gcp/status`、`GET /api/backups` 均为只读（不创建快照/密钥、不改凭据或 `settings.json`）；`settings.json` 摘要只返回 `gcp` 块、`modelProvider` 与其余键数量，不回显其他键值；`/api/switch` 响应复用脱敏结果字段，不含 token / refresh_token。
- GCP/桌面端/IDE 同步对损坏 JSON 不覆盖；桌面端同步仅在目录存在时更新白名单键；`settings.json` 只改 `gcp` 与 `modelProvider=gemini`，保留其他设置。

## 报告漏洞

请**不要**公开提交包含利用细节的 issue。优先使用 GitHub 的私密漏洞报告
（Security → Advisories → "Report a vulnerability"）；若不可用，先开一个不含细节的 issue
说明「需要安全联系方式」。

报告请包含：影响版本、复现步骤、影响面（是否可被同机其他用户/本地网页利用）、修复建议。

## 支持范围

| 版本 | 支持 |
| --- | --- |
| 最新 release | ✅ |
| 更早版本 | 仅当问题也影响最新版时才处理 |

---
