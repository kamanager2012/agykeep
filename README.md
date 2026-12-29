<div align="center">

# agykeep

**不反代、不改请求的 Antigravity CLI 安全账号管家（原 `agy-baton` / `agy-switch`）：只换本机登录态（与手动换号等价），切号 + 续接对话一个动作，额度和用量只读可见。**

[![GitHub release](https://img.shields.io/github/v/release/kamanager2012/agykeep?color=blue&label=release)](https://github.com/kamanager2012/agykeep/releases)
[![CI](https://github.com/kamanager2012/agykeep/actions/workflows/ci.yml/badge.svg)](https://github.com/kamanager2012/agykeep/actions/workflows/ci.yml)
[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/license-CC%20BY--NC--SA%204.0-lightgrey.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Tests: 510](https://img.shields.io/badge/tests-510%20passing-brightgreen.svg)](#开发与测试)
[![Platform: Linux | macOS | WSL](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20WSL-informational.svg)](#兼容性与限制)

[为什么安全](#为什么风险低) · [界面预览](#界面预览) · [快速开始](#快速开始) · [功能特性](#功能特性) · [常见问题](#常见问题) · [全部命令](#常用命令) · [English](README.en.md) · [更新日志](CHANGELOG.md)

</div>

多账号管理 [Antigravity CLI](https://antigravity.google)（`agy`）的本地工具。和「反代 / 中转」型方案不同，
它**不碰模型请求**，只替换本机 agy 的登录凭据，再把切号和续接对话合成为一个动作；登录与额度查询都调用官方
`agy`（`agy acp --login` / `agy -p /usage`），同时只读展示套餐额度与 token 用量。

- **风险低**：不反代、不转发、不截获 agy 请求，只原子替换本地凭据文件（与手动换号等价）；无账号共享、无中转站。
- **安全合规**：登录与额度都交给官方 `agy`（`agy acp --login` / `agy -p /usage`），不接触 Google 内部接口、不自建 OAuth、不自动化账号轮换；无遥测、无云端；Web UI 仅回环 + 每进程会话令牌；文件 `0600`。
- **省事**：切号即续接对话；切号前自动加密快照 + 预检；额度、逐请求日志、token 用量只读展示；MCP、并行实例、桌面/IDE 与 GCP 项目模式同步、终端 TUI 选号、桌面窗口与 `380×540` 速切小窗。
- **轻**：多文件 Python 包（纯标准库，无第三方运行时依赖），安装后是「一个启动器 + 一个应用目录」。
- 非商业项目，CC BY-NC-SA 4.0，与 Google 无关联。

![仪表盘](docs/screenshots/zh/dashboard.png)

## 界面预览

以下 6 张截图（上方全幅仪表盘 + 账号、请求日志、用量统计、设置与速切小窗）均由 `python3 tools/screenshots.py` 用合成演示数据生成，不含真实账号；英文界面见 [docs/screenshots/en](docs/screenshots/en)。

<table>
<tr>
<td align="center" width="50%"><img src="docs/screenshots/zh/accounts.png" alt="账号页：卡片 / 列表双视图、分组标签、排序分页与切换详情" width="430"><br>账号：卡片 / 列表双视图与排序分页</td>
<td align="center" width="50%"><img src="docs/screenshots/zh/requests.png" alt="请求日志：逐请求账本、筛选与账号归属估算" width="430"><br>请求日志：逐请求账本</td>
</tr>
<tr>
<td align="center"><img src="docs/screenshots/zh/usage.png" alt="用量统计：趋势、模型占比、项目排行" width="430"><br>用量统计：趋势与模型占比</td>
<td align="center"><img src="docs/screenshots/zh/settings.png" alt="设置：语言、官方 agy 登录与额度、并行实例、备份与自检" width="430"><br>设置与运维</td>
</tr>
<tr>
<td colspan="2" align="center"><img src="docs/screenshots/zh/mini.png" alt="速切小窗：380×540 独立轻量弹窗，展示 Gemini/Claude 5H 余量并支持切到最优与重开会话" width="300"><br>速切小窗（<code>agykeep app --mini</code> / <code>380×540</code>）</td>
</tr>
</table>

## 它解决什么问题

Antigravity CLI 一次只登录**一个** Google 账号，凭据是本地文件
`~/.gemini/antigravity-cli/antigravity-oauth-token-unified`（配 0 字节 `antigravity-oauth-token-unified-session` 标记，
`agy 1.6.1+`）或旧版 `antigravity-oauth-token`。换号通常意味着退出、浏览器重新登录、
丢掉当前会话；而在多账号 / 额度耗尽场景下，这每天要发生很多次。

`agykeep` 的取舍：

1. 维护本地账号库，原子替换凭据文件（`os.replace` + `flock` + 备份），并在写完后读回核对。
2. 运行中的 `agy` 进程在内存里缓存旧凭据，**不会**热更新 —— 所以切号不是去改进程，而是让**下一个进程**
   用新账号启动，并落到同一段对话：切号成功后当前终端直接 `exec` 成 `agy --continue`
   （或 `agy --conversation <ID>`）。
3. 已开着的窗口继续用旧账号是正常现象；需要立即生效时用 `--restart`（显式抢占，会中断当前回合）。
4. 所有写操作只碰凭据文件与账号库，不注入进程、不代理请求。

## 为什么风险低

把它理解成一个**官方换号器**：agy 每次启动都会读取本机的
`~/.gemini/antigravity-cli/antigravity-oauth-token-unified`（含 `-session` 标记）或旧版 `antigravity-oauth-token`；
本工具做的只是把这份凭据原子替换成另一个已登录账号（并清理另一种格式的残留文件），
下一个 agy 进程仍按正常启动流程读取它 —— 和你手动退出、在浏览器里重新登录**完全等价**。

它明确不做这些事：不转发 / 不截获模型请求、不修改请求头或协议、不共享或中转账号、不上传数据。

| 维度 | agykeep | 反代 / 中转类方案 |
| --- | --- | --- |
| 模型请求路径 | 不经过本工具，agy 直连 Google | 经本地代理转发，可能改写协议 / 请求 |
| 凭据与账号 | 只换本机登录态，不共享 | 常见共享账号、账号池、中转站 |
| 数据去向 | 无遥测、无云端；日志只在本机只读解析 | 可能依赖代理日志或云端服务 |
| 额外风险 | 仅多账号本身的条款 / 风控风险 | 代理特征、共享账号等额外风险 |

**边界也要说清楚**：多账号本身仍受 Google 服务条款与账号风控约束。本工具消除的是「代理 / 拦截 / 共享」
引入的额外风险，把风险降到和手动换号同一量级，但不承诺账号一定不被风控。

额度和用量都是**只读**的：额度由官方 `agy -p /usage` 在隔离 HOME 中查询，用量来自 agy 本地会话日志与会话库，
只在本机解析展示，不上传、不回写服务端。

## 功能特性

| 能力 | 说明 |
| --- | --- |
| **切号 + 续接** | `use` 切号后直接 `exec agy --continue`，一个动作完成；`--restart` 可抢占旧窗口；切号前自动回采旧 token 并做加密快照 |
| **账号库** | 收录 / 官方 `agy acp --login` 添加 / 从 cc-switch、Antigravity-Manager 导入 / 分组标签 / 导出恢复 |
| **额度与用量** | 官方 `agy -p /usage` 的 5 小时 + 周额度池、重置倒计时、逐请求账本与 token 用量；刷新在后台并行执行（默认 8 并发），接口立即返回，界面逐账号更新进度 |
| **账本与监控** | 逐请求日志、token 用量、成本估算、用量统计、单行状态 |
| **会话阅读** | 本地对话按轮次折叠（消息 / 工具 / 改动文件 / 失败计数）、对话大纲、全部 / 对话 / 改动视图、消息过滤、按时间或项目分组与搜索、复制 / 导出 Markdown（CLI 支持 `conv --md`） |
| **多端与 GCP** | `--target desktop/ide/all` 同步桌面端状态与 IDE 兼容凭据；GCP pay-as-you-go 项目模式自动同步 `settings.json` |
| **预检 / 诊断 / TUI** | `preflight` 只读预检、`netcheck` 只做 DNS/TCP/TLS 握手的网络诊断（含环境变量覆盖检测）、`pick` 终端选号、`use --json` 脚本输出 |
| **集成** | MCP 工具、并行实例、桌面客户端窗口（均不涉及自动切号） |
| **扩展管理** | MCP 服务器（stdio / Streamable HTTP）与全局提示词预设：导入 / 模板 / 开关 / 编辑 / 删除；同步到 agy 的 `mcp_config.json` 与 `AGENTS.md`，写前备份、可逆恢复（不覆盖未纳管条目） |
| **界面与导航** | 页面整体最大宽度 1440px 居中（左右留白，宽屏不贴屏幕边缘）；桌面端左侧分组侧栏（总览 / 分析 / 配置，带图标，可折叠为 68px 图标栏并记住状态）；≤900px 自动切换为顶部汉堡按钮 + 侧滑抽屉（遮罩 / Esc / 点击导航自动收起）；顶栏显示当前页面与明暗主题切换，速切小窗 / 重启会话固定在侧栏底部；支持中英文与浅 / 深主题 |
| **风险与安全** | 不反代 / 不共享 / 无遥测、回环监听 + 会话令牌、AES-256-GCM 加密快照/备份、备份 / 回滚、中英双语 |

- **一键切换**：CLI（`agykeep use`）、本地 Web UI 与桌面客户端窗口（卡片 / 列表双视图）。
- **桌面客户端**：`agykeep app` 用浏览器 `--app` 模式开独立窗口（无地址栏、任务栏图标、Alt-Tab），
  `agykeep app --mini`（或侧栏底部「速切小窗」）打开 `380×540` 轻量速切面板；
  `agykeep app --install` 按平台安装 macOS `~/Applications/agykeep.app`、Linux `.desktop`（含 Mini 快捷动作）或 WSL Windows 桌面/开始菜单快捷方式。
- **账号库**：收录当前 agy 登录、用官方 `agy acp --login` 授权添加、从 [cc-switch] / Antigravity-Manager 批量导入、
  粘贴 JSON、完整导出/恢复；支持分组、标签、手动排序、Toolbar `⋯` / 表头点击排序与超过 12 个自动分页。
- **额度监控**：运行官方 `agy -p /usage`，只读展示 5 小时 / 每周额度池（Gemini 与 Claude/GPT）与重置倒计时。
  额度刷新在后台并行执行（默认 8 并发，可用 `AGYKEEP_QUOTA_WORKERS=1..16` 调整）：点击刷新后接口立即返回，
  页面每 650ms 轮询进度，账号完成一个更新一个，按钮显示「刷新中…」；单账号耗时仍取决于官方 CLI 启动。
  成功刷新会清除过期的「需重新登录」标记；瞬时上游失败自动重试一次并保留上次成功额度（标注失败/过期），
  批次结束时按实际失败数提示。
- **续期与重新登录**：token 由官方 agy 自己刷新；需要重新登录时提示你走官方 `agy acp --login`，本工具不代刷。
- **用量账本**：从 agy 会话库 `gen_metadata` 逆向解析真实 token 用量（输入 / 输出 / 缓存 / 思考），
  成本按内置价目表估算。
- **自定义定价**：用量统计页右上「定价」可维护模型 ID / 前缀的每百万 Token 单价（输入 / 输出 / 缓存读 / 缓存写，
  USD），保存在本机 `<配置目录>/pricing.json`（`0600`）；支持从公开价目目录 **models.dev** 拉取
  Google / Anthropic / OpenAI 官方价格并勾选导入（只在用户点击时访问固定的公开 JSON，不上传本机数据或凭据）。
  匹配时优先精确模型 ID，再去掉 `-high` / `-tiered` / `-orchestrator` 等后缀回退基础模型，最后按最长前缀；
  `.` / `_` / `-` 视为等价。改价后用量统计、热力图、请求日志与导出中的历史成本自动按新价重算。
- **请求日志**：按 cc-switch 用量页的形态做的逐请求账本——顶部「请求日志 / 供应商 / 模型」三个页签，
  表列：时间 / 应用 / 供应商 / 模型 / 成本 / 新增输入 / 输出 / 缓存命中 / 缓存写入 / 命中率 / 速度 / 首字 /
  总耗时 / 状态码 / 账号，可按模型、时间范围、状态码和账号筛选、分页；点一行弹出请求详情（可再跳回该会话），
  「显示的列」可自己开关（状态码、账号默认关闭）。账号列按本工具切号历史的时间区间**估算**归属
  （会话日志不记录账号，外部切换无法归属），只作观察用。
  token 与时间来自 agy 会话日志 `transcript_full.jsonl`，模型和毫秒级首字 / 流式耗时来自会话库
  `steps` + `gen_metadata`，与 cc-switch 的 agy 导入同源（见 NOTICE）。缓存写入 agy 不记录（—），
  成本按公开价目表折算；速度 / 首字 / 总耗时不是代理实测，统一标 ≈。
- **全年用量热力图**：用量统计页常驻近 365 天（53 周 × 7 天）热力图，含月份标签、5 级色阶与悬停提示；
  点击某天展开当天 Token / 请求 / 成本 / 缓存命中率、24 小时趋势与模型分布；先点一天再按住 **Shift**
  点击另一天可选日期区间并直接筛选整个用量页（标题栏可一键清除）。请求数优先来自请求日志，缺失时回退为
  生成次数并提示；超过明细保留期的日期只显示按天汇总。区间筛选也可用于导出。
- **用量导出**：用量统计 / 请求日志页右上「导出」可下载 **CSV**（仅请求日志，UTF-8 带 BOM）或
  **Excel `.xlsx`**（总览 / 请求日志 / 供应商 / 模型 / 每日统计，标准库生成、无新依赖），可选
  「当前筛选」或「全部历史」（用量页支持热力图所选日期区间，请求日志页会带上时间 / 模型 / 状态码 / 账号筛选）。
  导出只在本机生成，不含登录凭据、提示词或对话正文；CSV 对 `= + - @` 开头的文本做防公式注入处理。
- **重启会话选择器**：点「重启 agy 会话」先列出正在运行的 herdr / tmux / 裸终端会话（目录、推断的对话、
  pid），可只重启勾选的窗口；也能搜索历史会话，按 `agy --conversation <ID>` 在新窗口用当前账号续接，
  不用再赌 `agy -c` 会接哪一条。
- **会话阅读增强**：本地会话按轮次折叠（一次提问 + 后续工具调用 / 回复收成摘要，显示消息数、工具调用、
  显式编辑工具改动文件数与失败数，失败步骤标红）；右侧对话大纲点击跳转；支持「全部 / 对话 / 改动」视图切换、
  消息过滤、展开 / 折叠全部与加载更早消息；会话列表可按时间或项目（工作区）分组并搜索；当前会话可复制或导出
  Markdown（`.md`），CLI 也可 `agykeep conv <ID> --md`。纯本地只读解析，不改 agy 会话文件，不提供删除会话。
- **手动切号**：一键切到任意账号并续接对话；不提供自动轮换 / 后台盯额度切号（官方条款与 CLI 维护者明确禁止自动化账号轮换）。
- **切号前安全网**：每次切号先回采当前旧账号的最新 token，再在写入新凭据前用本机随机密钥做 **AES-256-GCM 加密快照**
  （`~/.config/agykeep/snapshots/`，默认保留 30 份）；`agykeep snapshots` 可列表 / 恢复 / 清理。
  `agykeep backup --encrypt` 提供口令加密备份（PBKDF2-HMAC-SHA256 + AES-256-GCM），`restore` 自动识别明文或加密备份。
- **多端与 GCP 项目模式**：`use --target desktop` 按 `app_storage.json` 契约同步 Antigravity 桌面端状态并清理
  `credential-user-scope`；`--target ide` 写 jetski / oauth_creds / `google_accounts.json`（合并保留 `old` 历史）；
  `--target all` 三者全做。GCP pay-as-you-go 账号（凭据顶层 `auth_method="gcp"` + `project_id`）会同步
  `settings.json` 的 `gcp: {project, location}`（consumer 则清理 `gcp` 块与 `modelProvider="gemini"` 残留），
  同一邮箱的 consumer 与不同 GCP 项目账号可并存。
- **预检、诊断与终端体验**：`agykeep preflight [账号]` 只读预检运行会话 / 钥匙串 / 同步目标 / 凭据可写性；
  `agykeep netcheck` 只做 DNS、TCP 与 TLS 握手和本机日志扫描，**不发 HTTP 请求、不带凭据**；
  同时只读检查会压过 agy 配置的 `AGY_LLM_GATEWAY_*` / 旧版 `GEMINI_API_KEY` / `GOOGLE_GEMINI_BASE_URL`
  （当前进程 + shell 启动文件，值脱敏，只给出 `unset` / 手改建议，不改任何 rc 文件）；`doctor` 也会提示；
  `agykeep pick` 是纯标准库终端 TUI 选号；`agykeep use <账号> --json` 输出脱敏 JSON 供脚本使用（不启动 agy）。
  Web UI 的「设置 → 通用 → 安全与诊断」内置预检、网络诊断、加密快照与备份管理；账号卡片 / 列表 / 详情可在切换按钮旁直接选择 `cli|desktop|ide|all`，
  切号前确认框展示本次加密快照、同步目标、`settings.json` 动作与预检，切号后展示快照 / 同步 / 警告明细。卡片 / 列表显示 GCP 徽标，
  账号详情与「设置 → 账号」展示当前模式与 `settings.json` 只读预览，导入 / 登录添加 GCP 凭据时给出明确提示。
- **单行状态**：`agykeep statusline` 可接到 agy 的 statusLine。
- **MCP**：给 Claude Code / Codex 之类的编排器提供查号、推荐和额度查询工具；不提供切号工具（切号必须人工执行）。
- **扩展管理（MCP 服务器 / 全局提示词）**：Web UI「扩展」页统一管理 agy 的
  `~/.gemini/config/mcp_config.json`（stdio / Streamable HTTP，模板 fetch / time / memory / sequential-thinking / context7，
  可导入未纳管条目、开关写 `disabled: true`、删除）与 `~/.gemini/config/AGENTS.md`（提示词预设库，同时只启用一条；
  首次启用自动把原有内容存为「原始提示词」并记录基线，停用恢复原样；外部编辑自动收回启用中的预设）。
  只读写本机文件、不联网；每次覆盖前把旧文件备份到 `<配置目录>/backups/extensions/`，库文件 `extensions.json` 为 `0600`；
  MCP 的 env / headers 只保存在本机、不进日志或审计。
- **并行实例**：`agykeep run <账号>` + `agykeep profile` 用独立 `--gemini_dir`
  再跑一个账号，互不影响。
- **运维**：`doctor` 自检、`backup` / `restore`（明文 `0600 tar.gz` 或 `--encrypt` 口令加密）、`snapshots` 快照管理、
  `/healthz`、审计日志、升级自动回滚；Web UI 启动后自动检查 GitHub Releases 新版本（只提示、不自动升级），
  服务断连和页面脚本异常会直接提示。
- **安全**：回环地址 + 每进程会话令牌 + Host / Origin / Sec-Fetch-Site 校验；文件 `0600`、目录 `0700`；
  快照使用本机随机 256 位密钥的 AES-256-GCM，加密备份使用 PBKDF2-HMAC-SHA256 派生密钥 + AES-256-GCM。
- **中英双语**：Web UI 与 CLI 帮助支持中文 / English（`--lang en`）。

### 不做的事

- **不做反向代理**（不转发、不截获 agy 的模型请求），避免触发风控与封号风险。
- **不做自动账号轮换 / 后台切号**；只提供手动一键切换。
- 不代调 Google 内部额度 / 资格接口，不伪造 User-Agent，不自建 OAuth。
- 不修改 agy 二进制、不注入请求路径、不做 TTFT / payload 抓取。
- 不写 VS Code `state.vscdb` SQLite 数据库（`--target ide` 只写兼容 JSON 文件）；桌面端同步只改本地状态文件，不启动/不结束桌面进程。
- 不上传任何数据；没有账号共享、没有中转站。

## 快速开始

> **从旧版 `agy-baton` / `agy-switch` 无感升级**：`v1.5.1` 正式定名 **`agykeep`（账号管家）**。运行 `./install.sh --upgrade`（或重新运行 `./install.sh`）会把 `~/.config/agy-baton/` 或 `~/.config/agy-switch/` 账号库原子迁移到 `~/.config/agykeep/`，并将旧 `agy-baton-ui` / `agy-switch-ui` 与 `com.agy-baton.ui` / `com.agy-switch.ui` 服务替换为 `agykeep-ui`，`agy-baton` / `agy-switch` 兼容命令继续可用。若只用 `uv tool` / `pipx` 重装，程序会继续兼容读取旧目录，但不会自动复制到新目录；建议先跑 `./install.sh --upgrade` 完成迁移。

**要求**：Linux、macOS 或 WSL，Python 3.9+，已安装并登录过 `agy`。

方式一（`uv` / `pipx` 零依赖安装，推荐快速试用）：

```bash
uv tool install git+https://github.com/kamanager2012/agykeep
# 或：pipx install git+https://github.com/kamanager2012/agykeep
agykeep doctor && agykeep import
agykeep service install    # 按平台自动安装 systemd --user 或 macOS launchd 服务
```

方式二（源码克隆 + 安装脚本，最短路径）：

```bash
git clone https://github.com/kamanager2012/agykeep.git && cd agykeep
./install.sh --all
agykeep doctor && agykeep import
```

| 安装方式 | 命令 | 得到什么 |
| --- | --- | --- |
| 只要命令行 | `./install.sh` 或 `./install.sh --no-service` | `~/.local/bin/agykeep`（可用 `AGYKEEP_NO_SERVICE=1` 跳过后台服务） |
| 命令行 + Web UI 服务 | `./install.sh --service`（兼容 `--systemd`） | 额外 `127.0.0.1:3799`，登录/开机自启（Linux/WSL `systemd`，macOS `launchd`） |
| 命令行 + 服务 + 桌面启动器 | `./install.sh --desktop` / `--all` | 桌面 / `.app` / 开始菜单图标 |
| 升级 | `./install.sh --upgrade` | 备份旧应用目录/启动器 → 原子替换 → 重启 → 健康检查，失败自动回滚（`uv tool` / `pipx` 安装请用对应 `upgrade`） |
| 回滚 | `./install.sh --rollback` | 回到上一版应用目录与启动器；跨品牌升级会恢复旧启动器/服务并移除新应用（旧应用目录保留） |
| 卸载 | `./install.sh --uninstall` | 移除工具、后台服务与启动器，保留数据（`--purge --yes` 连数据一起删） |

安装脚本支持 `--sha256 <digest>`：先用 `python3 tools/release_digest.py` 得到发行树摘要，再校验安装。

首次使用：

```bash
agykeep doctor            # 环境自检（agy、凭据、日志、权限、锁）
agykeep import            # 收录 agy 当前登录的账号
agykeep add               # 用官方 agy acp --login 添加第二个账号
agykeep list              # 账号 + 额度
agykeep use 2             # 切到第 2 个号，并在当前终端续接最近的对话
```

## 常用命令

| 命令 | 说明 |
| --- | --- |
| `agykeep status` | 当前账号、额度、运行中的 agy 会话 |
| `agykeep list` / `ls` | 账号列表（含额度、凭据倒计时、重新登录标记） |
| `agykeep use <序号\|邮箱\|id>` | 一键切号 + 续接最近对话（交互终端默认如此） |
| `agykeep use --best` | 按综合余量自动挑最优账号 |
| `agykeep use 2 --conversation <ID>` | 切号并续接指定对话 |
| `agykeep use 2 --switch-only` | 只切号，不拉起 agy（脚本/自动化） |
| `agykeep use 2 --restart` | 抢占：结束旧会话并在原窗口重启续接（会中断当前回合） |
| `agykeep use 2 --verify` | 切换后跑一次 `agy models` 验证 |
| `agykeep use 2 --target desktop --target ide` | 同步桌面端状态 / IDE 兼容文件（`--target all` 全做；`cli` 始终写入） |
| `agykeep use 2 --switch-only --json` | 只切号并输出脱敏 JSON（不启动 agy，不含 token/凭据） |
| `agykeep preflight [账号]` | 只读预检：禁用/scope/凭据可写/运行会话/钥匙串/同步目标（`--json`） |
| `agykeep netcheck` | DNS/TCP/TLS 握手 + 本机日志诊断 + 环境变量覆盖检测（`--no-connect` 只做本地检查；不发 HTTP 请求） |
| `agykeep pick` | 终端 TUI 选号并切换（↑/↓ 或 j/k、Enter、q；纯标准库） |
| `agykeep snapshots [list\|restore <文件> --force\|prune --keep N]` | 切号前加密快照列表 / 恢复 / 清理（`--json`） |
| `agykeep conversations` | 列出本地对话（`conversation_summaries.db`） |
| `agykeep conv [ID] [--limit N] [--md] [--json]` | 阅读某段对话内容；`--md` 输出 Markdown（便于复制 / 归档） |
| `agykeep refresh [账号]` | 通过官方 agy 跑一次 `/usage` 触发续期（不自行换 token） |
| `agykeep quota` | 官方 `agy -p /usage` 的额度池（`models` 已停用） |
| `agykeep usage --days 7` | token 账本（`--md` 导出 Markdown） |
| `agykeep watch` | 只读盯 agy 日志并提示，不自动切号 |
| `agykeep statusline` | 单行状态（可接 agy statusLine） |
| `agykeep app` / `app --mini` / `app --install` | 桌面独立窗口 / `380×540` 速切小窗 / 安装系统启动器（`.app` / `.desktop` / Windows 快捷方式） |
| `agykeep service status\|install\|restart\|uninstall` | 跨平台管理 Web UI 后台服务（`systemd --user` 或 macOS `launchd`） |
| `agykeep serve --open` | 打开本地 Web UI（浏览器标签页） |
| `agykeep mcp` | MCP stdio 服务（`--print-config` 打印客户端配置） |
| `agykeep run <账号> -- <agy 参数>` | 用独立配置目录并行跑另一个账号 |
| `agykeep profile list\|start\|stop\|clone-config` | 管理并行实例 |
| `agykeep backup [--encrypt]` / `restore <备份> --force` | 备份 / 恢复账号库与额度历史（`--encrypt` 为 AES-256-GCM 口令加密，恢复自动识别） |
| `agykeep import-am` / `import-ccswitch` | 从 AM / cc-switch 导入账号 |
| `agykeep dedupe` / `remove` | 合并重复账号 / 删除账号 |
| `agykeep doctor` | 全量自检 |

完整参数见 `agykeep <命令> --help`，或 `agykeep --lang en --help`。

### 切号安全网、多端同步与 GCP 模式

- **切号前快照**：切号顺序为「回采旧 token → 加密快照 → 写新 live 凭据 → 读回核对 → 同步目标 / GCP settings」。
  快照使用 `<CONFIG_DIR>/snapshot.key`（`0600` 随机密钥）加密为 `snapshots/YYYYmmdd-HHMMSS-pre-switch.tar.gz.enc`；
  新切号自动保留最近 30 份，快照失败只告警不阻断切换。`agykeep snapshots restore <文件名> --force` 恢复前会自动再备份当前数据。
- **`--target` 语义**：`cli` 始终写入；`desktop` / `ide` 是额外同步目标，可重复传入，`all` 等于三者全部；旧 `--full-sync` 仍可用，等价于追加 `ide`。
  - 桌面端：Linux `~/.config/Antigravity` 与 `~/.config/antigravity`、macOS `~/Library/Application Support/Antigravity`、Windows `%APPDATA%/Antigravity`
    （`AGY_DESKTOP_HOME` 可覆盖）。仅在目录存在时删除 `credential-user-scope` 并更新 `app_storage.json` 的上次登录邮箱与 GCP 标记；
    损坏 JSON 跳过并告警。
  - IDE：写 `jetski-standalone-oauth-token`、`oauth_creds.json` 与 `google_accounts.json`（合并保留 `old` 历史，损坏不覆盖）；不写 `state.vscdb`。
- **GCP pay-as-you-go**：凭据 `auth_method == "gcp"` 且带 `project_id` 时视为 GCP 账号，`region` 缺省 `global`。
  切号后自动把 `~/.gemini/antigravity-cli/settings.json` 的 `gcp` 块设为 `{project, location}`（文件不存在则创建）；
  consumer 账号则清理 `gcp` 块；两者都会清理与当前模式冲突的 `modelProvider == "gemini"`，其余设置原样保留。
  身份按 `(sub/email, project)` 区分，同邮箱的 consumer 与不同 GCP 项目账号可同时在账号库中。
- **守卫与强制**：`disabled` 账号、或凭据记录了 OAuth scope 但缺少 `aicode` scope 时默认拒绝切换，加 `--force` 可强制并产生警告；
  `requires_reauth` 仍直接拒绝；`ineligible_reason` 只警告不拦截。`preflight` 只读、不联网，可先看 `agykeep preflight <账号>`。
- **脚本与诊断**：`use --json` 只输出脱敏结果（不启动 agy、不含 token/凭据）；`netcheck` 只做 DNS/TCP/TLS 握手与本机日志扫描，
  不发 HTTP 请求、不带 Google 凭据；代理 URL 中的账号密码只脱敏显示。

## 切号与续接的原理

| 事实 | 后果 |
| --- | --- |
| agy 每次启动读取 `antigravity-oauth-token` | 切文件后**新进程**用新账号 |
| 运行中的 agy 在内存缓存 refresh token | 已开窗口不会热更新，且可能把旧凭据写回文件 |
| 对话历史与账号无关（`conversations/<ID>.db`） | 换账号不丢历史，`agy --continue` 可续接 |
| `use` 在交互终端里 `exec` 成 `agy -c` | 切号 + 续接成为一条命令、一个动作 |

三种常见现象：

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 新开的 agy 是新账号 | 正常 | 文件已写 + 读回核对 |
| 已开着的窗口仍是旧账号 | 进程内存凭据不热更新 | 新终端 `agykeep use <账号>`；旧窗口退出即可，不必杀 |
| 过一会儿又被改回旧账号 | 旧会话刷新时写回了自己的凭据 | UI 会提示「切换已被旧会话撤销」；需要立即生效用 `--restart` |

## 桌面客户端与 Web UI

Web UI 是本地服务（`agykeep serve`，仅回环地址）；桌面客户端是把同一个界面装进独立应用窗口：

```bash
agykeep app                 # 后台起服务并打开独立窗口（浏览器 --app 模式）
agykeep app --mini          # 打开 380×540 轻量速切小窗（/#/mini）
agykeep app --install       # 安装系统应用启动器（macOS .app / Linux .desktop / WSL Win 快捷方式）
agykeep app --install --run # 装完立刻打开
agykeep app --browser edge --size 1360,940   # 指定浏览器/窗口尺寸
agykeep serve --open        # 或者只开浏览器标签页
```

- **macOS**：`app --install` 会在 `~/Applications/agykeep.app` 生成可执行应用包，Spotlight / Dock 可直接启动；原生支持 Terminal.app / iTerm2、`security -i` 钥匙串与 Notification Center。
- **Windows（WSL）**：`app --install` 会在 Windows 桌面与开始菜单创建快捷方式，双击即开；控制台窗口隐藏，WSL 服务没起来时自动拉起。
- **Linux 桌面**：安装 `.desktop` 启动器到应用菜单（含「速切小窗 (Mini)」右键动作）。
- 窗口只是 Web UI 的壳：后端仍是 `127.0.0.1:3799` 的本地服务，安全模型不变；侧栏底部也可点击「速切小窗」随时切换。

| 页面 | 内容 |
| --- | --- |
| 仪表盘 | 账号健康环、额度族卡、最佳账号推荐（Gemini / Claude / 均衡）、当前账号额度、对话续接 |
| 账号 | 分组 / 标签 / 筛选、卡片或列表、`⋯` 与点击表头排序、>12 自动分页、目标选择（cli / desktop / ide / all）+ 切号前确认与结果明细、详情（GCP 模式 / settings.json 预览 / 预检） |
| 请求日志 | 逐请求账本（请求日志 / 供应商 / 模型三个页签）：时间 / 应用 / 供应商 / 模型 / 成本 / 新增输入 / 输出 / 缓存命中 / 缓存写入 / 命中率 / 速度 / 首字 / 总耗时 / 状态码；按模型、时间、状态码筛选，分页，点行看请求详情并回会话，列可开关；右上可导出 CSV / Excel（当前筛选或全部历史） |
| 用量统计 | 全年热力图（53 周 × 7 天，点某天看 Token / 请求 / 成本 / 缓存命中率 / 小时趋势 / 模型分布，Shift 选区间并应用到筛选）、自定义定价（手动覆盖 + models.dev 官方价目勾选导入，改价后历史自动重算）、趋势、24 小时分布、模型占比、分模型吞吐、成本、项目排行、额度快照；右上可导出 CSV（仅请求日志）/ Excel（总览、请求日志、供应商、模型、每日统计） |
| 扩展 | MCP 服务器：表单 / 模板添加、开关、编辑、删除、从 `mcp_config.json` 导入未纳管条目、不一致提醒与重新同步；提示词：预设增删改、同时只启用一条、可逆启停（先存「原始提示词」再覆盖，停用恢复原文件）、导入当前 `AGENTS.md`、其他全局规则文件提示 |
| 设置 | 通用 / 账号 / 高级 / 关于；语言、官方 agy 登录与额度说明、账号模式与 settings.json 预览、并行实例、备份管理 / 恢复 / 清理与自检 |

页面整体为最大 1440px 的居中容器（宽屏不贴边）；桌面端使用左侧分组导航（可折叠为图标栏），窄屏自动切换为顶部菜单按钮 + 侧滑抽屉；右上角主题按钮切换明暗主题，侧栏底部提供「速切小窗」，检测到 agy 在跑时可一键「重启 agy 会话」，中英文在「设置 → 通用」切换。浅色主题下表单输入框、关闭态开关、toast 提示与对话框统一为白底，不再出现黑色底块。

服务运维（跨平台 `agykeep service`）：

```bash
curl -fsS http://127.0.0.1:3799/healthz                 # 健康检查（回环、无需鉴权）
agykeep service status                               # 查看平台与服务状态（systemd / launchd）
agykeep service restart                              # 重启服务（或 install / uninstall）
# Linux/WSL 日志：journalctl --user -u agykeep-ui.service -f
# macOS LaunchAgent 日志：~/.config/agykeep/logs/ui.log
```

## 为什么没有自动切号

`agykeep` 明确**不提供**自动切号 / 账号轮换 / 后台盯额度切换：

- Google 的 [Antigravity Terms](https://antigravity.google/terms) 禁止把 Antigravity OAuth 令牌用于第三方软件、
  把服务改造成模型代理或共享/池化账号；
- Antigravity CLI 维护者在 [antigravity-cli#1493](https://github.com/google/antigravity-cli/issues/1493)
  中明确禁止自动化账号轮换和后台编排器；
- 自动化轮换会把「手动换号」的风险升级为账号风控风险，和本项目「不反代、不共享、不带来额外风险」的边界冲突。

因此 `agykeep watch` 只读 agy 日志并提示「哪个账号额度可能见底」，**不会**改任何凭据；切号必须由你在
CLI / Web UI 里手动点击或执行 `agykeep use`。这是产品边界，不是遗漏。

## 数据与文件布局

| 路径 | 内容 |
| --- | --- |
| `~/.config/agykeep/accounts.json` | 账号库（凭据、分组标签、设置、当前账号；`0600`） |
| `~/.config/agykeep/quota_cache.json` | 额度缓存 |
| `~/.config/agykeep/quota_history.jsonl` | 额度快照（用量趋势） |
| `~/.config/agykeep/usage-cache.json` | token 账本磁盘缓存 |
| `~/.config/agykeep/backups/` | 手动/升级备份（明文或口令加密，保留最近 10 份） |
| `~/.config/agykeep/snapshots/` | 切号前自动加密快照（AES-256-GCM，保留最近 30 份） |
| `~/.config/agykeep/snapshot.key` | 本机快照密钥（32 字节随机值，`0600`；可用 `AGYKEEP_SNAPSHOT_KEY_FILE` 覆盖） |
| `~/.config/agykeep/profiles/` | 并行实例配置目录 |
| `~/.gemini/antigravity-cli/antigravity-oauth-token-unified` (+ `-session`) / `antigravity-oauth-token` | agy 当前登录凭据（兼容 unified / legacy 双格式，本工具原子替换并清理冲突残留） |
| `~/.gemini/antigravity-cli/settings.json` | agy CLI 设置；GCP 切号写入/清理 `gcp` 块并清理 `modelProvider=gemini` 残留（其余键保留，`0600`） |
| `~/.config/Antigravity/app_storage.json`（平台路径见上） | 可选 `--target desktop` 同步的上次登录邮箱 / GCP 标记；同时清理 `credential-user-scope` |
| `~/.gemini/google_accounts.json` | 可选 `--target ide` / `--full-sync` 同步的兼容账号活跃记录（合并保留 `old` 历史） |
| `~/.gemini/antigravity-cli/log/cli-*.log` | 仪表盘/设置里的调用次数、账号归属与失败诊断 |
| `~/.gemini/antigravity-cli/conversations/*.db` | 对话与 token 用量来源（只读） |
| `~/.gemini/antigravity-cli/conversation_summaries.db` | 对话列表（只读） |

可用环境变量隔离：`AGYKEEP_HOME`、`AGY_GEMINI_DIR`、`AGYKEEP_LIVE`、`AGY_LOG_DIR`、
`AGY_CONVERSATIONS_DIR`、`AGY_CONVERSATION_DB`、`AGYKEEP_CACHE`、`AGY_DESKTOP_HOME`。
加密相关：`AGYKEEP_SNAPSHOT_KEY_FILE`（覆盖快照密钥位置）、`AGYKEEP_PASSPHRASE`（加密备份口令，避免交互输入）。

## 安全模型

- **只监听回环地址**，拒绝非回环绑定；可选 systemd 用户服务。
- 每个服务进程随机生成会话令牌，页面自动携带；未授权请求返回 401/403。
- `Host` 白名单（防 DNS rebinding）、`Origin` 校验、`Sec-Fetch-Site` 校验（页面导航放行
  `same-site`，API 只允许 `same-origin/none`）。
- 凭据文件 `0600`、配置与备份目录 `0700`；写入走临时文件 + `os.replace`；跨进程 `flock`。
- 切换前备份（明文安全备份 + AES-256-GCM 加密快照）、切换后读回核对；升级失败自动回滚；备份可恢复。
- 加密：自动快照用本机随机 256 位密钥 + AES-256-GCM；`backup --encrypt` 用 PBKDF2-HMAC-SHA256（210,000 次迭代，上限 2,000,000）派生密钥 + AES-256-GCM，信封头字段由 AAD 认证；口令不落盘、不进 argv；已有密钥文件损坏时拒绝覆盖。
- 只读预检与诊断：`preflight` 不联网、不改账号库；`netcheck` 只做 DNS/TCP/TLS 握手与本机日志扫描，不发 HTTP 请求、不带 Google 凭据，代理凭据脱敏输出。
- GCP/桌面/IDE 同步只写本地配置：`settings.json` 只改 `gcp` / `modelProvider=gemini`，损坏文件不覆盖；不写 `state.vscdb`，不启动/不结束桌面进程。
- 无遥测、无代理端口、不修改 agy 二进制；`--lang` / 设置只影响本机。

安全策略与漏洞报告见 [SECURITY.md](SECURITY.md)（[English](SECURITY.en.md)）。

## 兼容性与限制

- Linux、macOS 与 WSL；Python 3.9+（仅标准库，可选 Pillow 用于图标导出；macOS 由 CI `macos-latest` 与 mock 单测共同验证，真实 Mac 桌面 GUI 仍以实际环境为准）。
- agy 版本会变：`agy -p /usage` 的输出格式、日志格式、凭据结构都可能变化，升级 agy 后请先跑 `agykeep doctor`。
  单份会话文件解析失败时会跳过并计数（请求日志顶部提示、`doctor` 里的用量解析失败数），不会拖垮整页。
- 系统钥匙串支持 macOS `security -i` 与 Linux `secret-tool`（均通过 stdin 传入，不暴露在 `argv`），可用 `AGYCRED=none` 关闭；WSL 下钥匙串不可用，agy 本身也会回退到文件凭据，不影响切号。
- 已开着的 agy 进程不会热更新账号；需要即时生效请用 `--restart`。
- `--target ide` 只写兼容 JSON 文件（jetski / oauth_creds / google_accounts），不修改 VS Code `state.vscdb`；`--target desktop` 只更新本地状态文件，不会重启 Antigravity 桌面应用。
- 快照密钥与账号库在同一用户权限内：能读 `snapshot.key` 与 `snapshots/` 的本机同用户进程也能解密快照（与明文账号库同一威胁模型）。
- Windows 需通过 WSL 使用（桌面启动器依赖 WSL 环境）。

## 排错

| 现象 | 排查 |
| --- | --- |
| `agykeep: command not found` | `~/.local/bin` 是否在 `PATH`；重跑 `./install.sh` |
| 切号后新会话还是旧账号 | `agykeep list` 看「文件被改成 X」；`--restart` 抢占 |
| 切号被拒绝 | `agykeep preflight <账号>` 看是否被禁用 / 缺少 `aicode` scope / 需重新登录；确认后可 `--force` 强制（需重登仍须重新授权） |
| 网络/地区/代理报错 | `agykeep netcheck` 看代理 TCP、DNS、Google 端点 TLS 握手与本机日志里的 `UNSUPPORTED_LOCATION` / 429 / stream idle timeout |
| 切错了想回到上一个账号 | `agykeep snapshots` 看切号前快照，`agykeep snapshots restore <文件名> --force`（恢复前自动再备份） |
| 加密备份忘记口令 / 找不到快照密钥 | 口令不保存无法找回；快照密钥在 `~/.config/agykeep/snapshot.key`（缺失时无法解密历史快照） |
| 额度一直「未知」 | 点 Web UI 的刷新，或跑 `agykeep quota`；它会调用官方 `agy -p /usage`。仍失败时用 `agykeep refresh` 让官方 agy 续期 |
| Web UI 打不开 / 401 | 服务是否在跑、端口是否 3799；重启后令牌失效需刷新页面 |
| 请求日志为空 | `AGY_CONVERSATIONS_DIR` 是否正确；`<根>/brain/<会话>/.system_generated/logs/transcript_full.jsonl` 是否存在 |
| 用量统计为空 | `AGY_CONVERSATIONS_DIR` 是否正确，或该账号还没有生成记录 |
| 升级失败 | `./install.sh --rollback`；检查 `/healthz` 与 journal |

更多排查记录见 [docs/audit](docs/audit)。

## 常见问题

**风险到底有多大？为什么说风险低？**

因为它是「官方换号器」式的做法：不反代、不转发、不截获模型请求，唯一改变的是本机 agy 的凭据文件，
下一个进程按正常启动流程读取它 —— 等同于你手动退出再重新登录。登录和额度都由官方 agy 自己完成，
没有账号共享，也没有中转站，因此不会引入「代理特征 / 请求改写」这类额外风险。边界：多账号本身仍受
Google 服务条款与账号风控约束，自动化轮换尤其危险，所以本项目只提供手动切换，不承诺账号一定不被风控。
详见[为什么风险低](#为什么风险低)与[为什么没有自动切号](#为什么没有自动切号)。

**和 cc-switch / Antigravity-Manager 是什么关系？**

独立项目，没有代码依赖。添加账号时可用 `import-ccswitch` / `import-am` 导入它们的账号库；它们更偏向
多工具配置切换或协议代理，本工具只做 agy 的切号 + 续接，并明确不做反向代理（第三方归属见 [NOTICE.md](NOTICE.md)）。

**切号后当前对话会丢吗？**

不会。对话历史不绑定账号；`agykeep use` 在交互终端里直接 `exec agy --continue`，默认续接最近一段对话，
`--conversation <ID>` 可指定。已经在运行的窗口不会热更新，会继续用旧账号。

**支持 Windows / macOS 吗？**

已支持 macOS、Linux 与 Windows（通过 WSL）：macOS 原生适配 `security -i` 钥匙串、Notification Center、Terminal / iTerm2、`launchd` 与 `~/Applications/agykeep.app`（并经 GitHub Actions `macos-latest` CI 验证）；Windows 通过 WSL 使用并可安装桌面 / 开始菜单快捷方式。

**会收集或上传数据吗？**

不会。无遥测、无云端；凭据只在本机由官方 `agy` 使用，本工具不代发网络请求；Web UI 只监听回环地址。

**请求日志里的成本和账号归属准吗？**

token / 延迟来自 agy 本地会话日志，成本按公开 API 单价估算；账号列按本工具切号历史的时间区间估算
（会话日志不记录账号，外部切换无法归属）。它们是观察值、不是代理实测，UI 里带 ≈ 标记。

**能同时跑多个账号吗？**

可以。`agykeep run <账号> -- <agy 参数>` 配合 `agykeep profile` 用独立 `--gemini_dir` 起并行实例，
切默认账号不会影响它们。

**agy 升级后额度 / 日志读不出来怎么办？**

额度、日志和凭据格式都跟随官方 `agy` 的输出变化：升级 agy 后先跑 `agykeep doctor`；单份会话文件解析失败会
跳过并计数，不会拖垮整页。额度由 `agy -p /usage` 解析，若官方输出格式变化需要更新适配。

## 开发与测试

```bash
./check.sh        # 本地门禁：compileall + bash -n + Web JS node --check + ruff + unittest
AGYCRED=none python3 -m unittest discover -s tests -v    # 单独跑测试（510 个）
```

- 包结构：`agykeep/`（按职责拆分的 Python 模块 + `web/` 静态资源），启动器 `bin/agykeep`，测试在 `tests/`。
- 安装布局：应用包在 `~/.local/share/agykeep/app`，启动器在 `~/.local/bin/agykeep`；升级原子替换应用目录并保留 `app.bak` 供 `--rollback`。
- CI：GitHub Actions（`ubuntu-22.04` Python 3.9/3.12 + `macos-latest` Python 3.12、语法检查、ruff、全部测试及隔离安装/服务/卸载冒烟）。
- 文档截图可复现：`python3 tools/screenshots.py` 用假数据生成中英两套（见 [tools/demo_env.py](tools/demo_env.py)）。
- 贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)（[English](CONTRIBUTING.en.md)）。

## 文档

| 文档 | 内容 |
| --- | --- |
| [README.en.md](README.en.md) | English README |
| [CONTRIBUTING.md](CONTRIBUTING.md) · [CONTRIBUTING.en.md](CONTRIBUTING.en.md) | 贡献与发布流程（中文 / English） |
| [SECURITY.md](SECURITY.md) · [SECURITY.en.md](SECURITY.en.md) | 安全模型与漏洞报告（中文 / English） |
| [CHANGELOG.md](CHANGELOG.md) | 版本历史 |
| [docs/](docs/README.md) | 设计、审计与截图索引 |
| [docs/design/](docs/design/) | 设计记录：凭据、早期接口研究、竞品对比（含已移除能力）、v1.6.0 竞品借鉴设计 |
| [tools/](tools/) | 演示数据与截图生成工具 |
| [docs/audit/](docs/audit/) | 生产级审计报告 |
| [NOTICE.md](NOTICE.md) | 第三方来源与许可边界 |

## 许可证与致谢

- 本项目以 **CC BY-NC-SA 4.0** 发布，仅限个人非商业使用，需署名并以相同方式共享。
- 界面与切换行为参考 [Antigravity-Manager](https://github.com/lbjlaq/Antigravity-Manager)
  （CC BY-NC-SA 4.0）；请求日志会话解析参考 [cc-switch]（MIT）；token 账本思路来自作者本人的 TokDash 项目（经作者同意再许可）。
- 图标来自 lucide（MIT）。
- 与 Google 无关联；"Antigravity" 是 Google LLC 的商标。

完整出处与许可边界见 [NOTICE.md](NOTICE.md)。

[cc-switch]: https://github.com/farion1231/cc-switch
