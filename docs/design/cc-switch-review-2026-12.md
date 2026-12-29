# cc-switch v4.0.65 功能梳理与可借鉴清单（2026-12-29）

> 调研对象：本机安装的 cc-switch v4.0.65（`~/.local/opt/cc-switch`，`~/.cc-switch/cc-switch.db` 只读抽样），
> 上游 `farion1231/cc-switch` 的 README、用户手册（v4.0.63）、`docs/agy-integration-zh.md`、
> `docs/agy-route-stack-design-zh.md`。
>
> 合规边界沿用 [AGENTS.md](../../AGENTS.md)：不反代 / 不中转 / 不代发模型请求、不路由不改写、不做自动切号或故障转移、
> 凭据不出本机、不改 agy 可执行文件、不做云端同步、只监听 `127.0.0.1`。
> 下文「可复制」均指在这些边界内、只面向 agy（Antigravity）移植。

## 1. cc-switch 的功能地图 vs agykeep 现状

cc-switch 是 20 个 AI 编码工具的统一配置管理器；agykeep 是只面向 Antigravity（agy）的账号管家 + 用量账本。
两者重叠最多的是 **Antigravity 页面**（账号 / 扩展 / 会话 / 用量），这也是最值得对照的部分。

| 模块 | cc-switch 能力 | agykeep 现状 | 判断 |
| --- | --- | --- | --- |
| 官方账号（授权中心） | 多账号登录、切换、当作官方卡使用（Claude/Codex/Copilot/Grok/Kimi/Antigravity 等） | 已覆盖且更深：官方 `agy acp --login`、收编、加密快照、预检、多端 / GCP 同步、并行实例 | 已领先，无需复制 |
| 第三方供应商 / 网关预设 | 90+ 预设、统一供应商、写 `~/.gemini/config/config.json` 的 `gateway/models/caCertPath` | 不做 | **不复制**（见 §2） |
| 直连 / 路由 / 聚合 | 本地代理转发、格式转换、按模型聚合、故障转移队列、熔断、整流器 | 不做 | **红线，不复制**（见 §2） |
| 连通检测 / 模型测试 | 真发请求探测供应商可用性与延迟 | `netcheck` 只做 DNS/TCP/TLS 握手与日志扫描 | 模型探测不复制；可补「环境变量冲突检测」（§3.4） |
| **MCP 管理** | 统一面板、stdio / HTTP、按 20 个应用分别开关、模板、导入现有配置、JSON 视图、Deep Link | 仅作为 MCP server 对外提供查号/推荐/额度工具，**不管理 agy 的 MCP 配置** | **可复制**（§3.1） |
| **Prompts 管理** | 每应用提示词库、Markdown 编辑、同时只启用一条、启用前把原文件内容存回库里 | 无 | **可复制**（§3.1） |
| **Skills 管理** | skills.sh / GitHub 仓库 / ZIP 安装、启停、更新全部、同步方式（自动/仅软链/仅复制）、`~/.agents/skills` 存储 | 无 | **可复制**（§3.1，二期） |
| **会话管理器** | 按时间/项目分组、搜索、阅读视图（轮次折叠、执行过程、文件改动、失败标红）、对话大纲、会话内查找、复制/导出 Markdown、恢复、删除/批量删除 | 已有列表、阅读、过滤、加载更早、新会话/续接命令、复制续接命令 | **部分可复制**（§3.2） |
| **用量统计** | 全年热力图（点某天展开小时曲线、Shift 选区间、应用到筛选）、趋势、请求日志 / 供应商 / 模型、请求详情、**自定义定价 + models.dev/modelinfo.dev 导入**、峰谷电价、**导出 Excel/CSV**、用量设置面板、自动扫描与保留策略 | 已有指标卡、按日/24h/模型占比/分模型吞吐/项目排行、请求日志三页签与请求详情、内置静态价目表 | **可复制**（§3.3） |
| 用量查询（配额/余额） | 各供应商官方额度模板、自定义脚本、余额查询 | 官方 `agy -p /usage` 直接查询，已覆盖 agy 场景 | 不需要 |
| 系统 / 平台 | 云同步 WebDAV/S3、CLI 工具版本管理、Deep Link、内置实用开关、托盘、自动更新、多语言、主题、自动备份计划与空间上限 | 加密快照/备份/回滚、只提示升级、中英双语、浅/深主题、备份列表与清理 | 云同步红线；工具升级与红线冲突；其余小项可选（§3.5） |
| 环境变量冲突 | 检测 `ANTHROPIC_*` / `OPENAI_*` / `GEMINI*` / `XAI_*` 覆盖配置，可勾选删除并自动备份 | `netcheck` 只覆盖代理变量脱敏；`doctor` 未检查 gateway 类变量 | **可复制**（§3.4，只读版） |

本机 cc-switch 数据库（只读）实际在用：Claude / Codex / Grok / agy 多个官方账号、第三方供应商若干、
4 个 MCP 服务器（fetch / context7 / memory / sequential-thinking，均未对 agy 启用）、
1 条提示词、4 个 skill 仓库、本地路由/聚合配置（Claude、Codex 各有 stack 路由）。

## 2. 明确不复制（红线或与定位冲突）

- **本地路由 / 路由模式 / 故障转移 / 熔断 / 整流器 / 模型映射 / 聚合模式（Stack）**：转发、改写、负载均衡模型请求，
  直接违反 AGENTS.md 红线 1；官方订阅也不应进路由。cc-switch 自己的设计稿也写明官方登录不能加入路由和聚合。
- **第三方供应商 / Enterprise Gateway 预设**：写 `config.json` 的 `gateway` 把 agy 指向第三方端点。即使不用本机账户，
  也会把项目从「官方账号管家」扩成多供应商切换器，且与「对外网络行为只用于官方额度查询」的边界不一致；并且
  cc-switch 对第三方卡有「私有 `--gemini_dir` 打开终端」等一整套配套，移植成本高、合规解释成本更高。**建议不做**，
  如确有需要另行评估为独立模式。
- **自动切号 / 故障转移式切换 / 健康探测自动换号**：官方条款与 CLI 维护者明确禁止账号轮换，红线。
- **云端同步（WebDAV / S3）**：红线 4。
- **CLI 工具安装 / 升级 / 替换 agy 二进制**：红线 3「不改 agy 可执行文件」。只读版本展示/重复安装诊断价值有限，优先级最低。
- **多应用（Claude Code / Codex / Gemini CLI / …）账号与用量聚合**：agykeep 的定位是 agy 专用，不扩成 20 工具管理器。
- **模型连通性真实请求探测**：会代发模型请求，不复制；沿用 `netcheck` 的握手级诊断即可。

## 3. 可复制候选（按建议优先级）

### 3.1 P1｜Antigravity 扩展管理：MCP / Prompts / Skills

cc-switch 对 agy 的落点（见 `docs/agy-integration-zh.md`、`docs/user-manual/zh/5-faq/5.1-config-files.md`）：

| 文件 | 说明 |
| --- | --- |
| `~/.gemini/config/mcp_config.json` | MCP 服务器映射（stdio：`command/args/env`；HTTP：`url`；**agy 不支持 SSE**；禁用写 `disabled: true` 并保留其他本地字段） |
| `~/.gemini/config/AGENTS.md` | 全局提示词。agy 1.6.5 二进制的内置说明同时引用 `~/.gemini/{,config/}(AGENTS\|GEMINI).md` 四个位置（同一文件经软链只加载一次）；本机实际存在且非空的是 `~/.gemini/config/GEMINI.md`。落地前需实测 agy 读哪几个文件、优先级如何，UI 至少不要覆盖用户没启用的那一个 |
| `~/.gemini/config/skills/<name>/` | 技能目录（agy ≥ 1.6.1 的 Linux/macOS 支持软链；`~/.agents/skills` 也可作为技能主目录） |

可借鉴的设计（值得照抄的细节）：

- **单一数据源 + 原生文件同步**：自己的库里保存 MCP / 提示词 / 技能元数据，按开关同步进原生文件；
  写前备份、失败回滚、保留未托管条目（用户手写的内容不覆盖）。
- **MCP**：从现有 `mcp_config.json` 导入；表单 + JSON 双视图；环境变量/请求头在 JSON 视图里打码；
  按服务器独立启用/禁用；模板（fetch / context7 / memory / sequential-thinking）与常用命令（`npx` / `uvx`）一键填充。
- **Prompts**：多预设、同时只启用一条；启用时写目标文件，**先把原文件内容存回提示词库**再覆盖；停用/切换不丢内容。
- **Skills**：从 skills.sh 搜索或 GitHub 仓库/ZIP 安装；更新检测；同步方式「自动 / 仅软链 / 仅复制」；
  对同名原生目录先核对内容，不静默覆盖（cc-switch 专门为 agy 做了「自动=复制」的兼容）。
- 安全提醒：MCP `env` 与 HTTP 请求头可能含密钥，沿用 agykeep 的脱敏 + `0600` 约定；不把密钥写日志/审计。

分期建议：

1. **MCP + Prompts**（不引入外部下载）：读/写/开关/导入、模板、备份与冲突保护；改动集中在新模块 + 设置页/新页签。
2. **Skills**（二期）：GitHub/skills.sh 下载、目录校验、软链/复制、更新与卸载——引入新的外网下载行为与路径安全校验，单独评审。

### 3.2 P1｜会话阅读增强

agykeep 已有会话列表 / 阅读 / 搜索 / 续接，可补 cc-switch 阅读视图里的高价值项（纯本地解析，不改 agy 会话文件）：

- **按轮次折叠**：一次提问 + 后续工具调用/回复收成一条摘要（步数、改动文件数、失败数），失败步骤标红。
- **对话大纲**：右侧列出每次提问，点击跳转；视图切换（全部 / 对话 / 改动）。
- **Markdown 复制 / 导出**：把当前会话（或当前筛选视图）复制为 Markdown 或下载 `.md`；CLI 可加 `agykeep conv <ID> --md`。
- **按项目分组**：会话列表支持按工作目录 / 时间分组（现在按时间列表）。
- 暂不复制「删除会话」：cc-switch 对 agy 直接删原生文件且不可恢复；agykeep 现有说明倾向保守，真要做得走
  「先加密快照 → 再删」或只做归档，不在第一版引入。

### 3.3 P0/P1｜用量页补全：导出 + 热力图 + 自定义定价

- **导出 Excel / CSV**（cc-switch 4.0.65 新增）：导出当前筛选或全部历史；Excel 含总览 / 请求日志 / 供应商 / 模型 / 每日统计，
  CSV 只有请求日志。agykeep 无新依赖约束下：CSV 用标准库 `csv`；`.xlsx` 可用 `zipfile` + 最小 OOXML 生成（不引入第三方包）。
  导出只在本机进行，不含凭据 / 提示词 / 对话正文。
- **全年热力图**：53 周 × 7 天格子；点某天展开当天 Token / 请求 / 成本 / 缓存命中与小时趋势，Shift 选区间并应用到筛选；
  超过明细保留期的只显示按天汇总。agykeep 现有 `heat13` 只是 13 周起步的只读点阵（悬停 tooltip，无点击展开 / 区间选择），
  数据层已有 360 天范围与按小时聚合（`usage_hours` / `usage_events`）可复用。
- **自定义定价 + 公开价目导入**：当前 `state.MODEL_PRICES` 是静态表（`MODEL_PRICE_VERSION = 2026-11-27`）。
  可增加 `pricing.json` 覆盖项（每百万 Token 的输入 / 输出 / 缓存读 / 缓存写），支持从 models.dev 拉取；
  历史请求日志里仍保留的记录在改价后自动补算（沿用 cc-switch 的「补价」思路，agykeep 已有 `price_version` 字段）。
  模型名归一化可参考 cc-switch 对 agy 的处理：`gemini-4-hydrogen-orchestrator` / `-tiered` / `-high` 等后缀回退到基础模型价。
- 不复制「峰谷电价」「按请求模型 / 返回模型计费」等只服务于路由模式的配置。

### 3.4 P0（快速收益）｜环境变量冲突检测（只读）

cc-switch 会检测 `GEMINI*` / `GOOGLE_GEMINI*` 等环境变量，因为 agy 的 `AGY_LLM_GATEWAY_*`、`GEMINI_API_KEY`、
`GOOGLE_GEMINI_BASE_URL` 会压过文件配置，用户经常在切换/改完配置后仍被旧环境变量带偏。agykeep 可做只读版：

- `netcheck` / `doctor` 增加检查。已在 agy 1.6.5 二进制字符串中核对到的 gateway 覆盖变量：
  `AGY_LLM_GATEWAY_URL` / `_API_KEY` / `_WIRE_PROTOCOL` / `_MODELS` / `_EXTRA_MODELS` / `_HEADERS` / `_CA_CERT` /
  `_PROXY_URL` / `_API_KEY_HELPER` / `_API_KEY_HELPER_TTL_SECONDS` / `_CLIENT_CERT` / `_CLIENT_KEY` /
  `_TIER_PRO` / `_TIER_FLASH` / `_TIER_FLASH_LITE`，以及旧版 `GEMINI_API_KEY`、`GOOGLE_GEMINI_BASE_URL`
  （`ANTIGRAVITY_*` 多为内部埋点开关，是否纳入待核对）和代理变量；
  只显示变量名与脱敏后的值，标出来源（当前进程 / shell 启动文件行号）。
- 只提示与给出手工处理命令（`unset` / 从 rc 删除），**不自动改用户的 shell 配置**；如需「一键清理」必须像 cc-switch 一样
  先写 `env-backup-*.json` 备份。设置页「安全与诊断」出一个只读结果即可。

### 3.5 P2｜设置 / 数据小项

- **主题跟随系统**：当前只有浅 / 深两档；加「跟随系统」并在系统切换时监听 `prefers-color-scheme`。
- **备份可见性**：备份 / 快照列表显示单项大小与占用合计；可选「自动备份计划 + 保留数量 + 总大小上限」（agykeep 现为切号前快照 30 份 + 手动备份）。
- **更新体验**：cc-switch 自动更新 + 原子替换；agykeep 目前只提示 GitHub 新版本（`autoUpdateEnabled=false` 的克制可保留，
  最多把设置页「检查更新」做成带下载/校验步骤的手动升级，不要静默自动替换）。
- 语言数量（8 种）、托盘图标、Deep Link：与 agykeep 当前形态收益不高，暂缓。
- 如以后做 Deep Link：只允许导入 MCP / 提示词 / skill 仓库（这些不含账号凭据），绝不在 URL 里传 token。

## 4. 建议落地顺序

1. **v1.7.0｜扩展管理（MCP + Prompts 先行）**：新「扩展」页/设置分区 + `mcp_config.json` / 全局提示词文件（先实测 `AGENTS.md` vs `GEMINI.md`）可逆同步 + 测试。
2. **v1.7.x｜用量页补全**：CSV（+ xlsx）导出 → 热力图 → 自定义定价与 models.dev 导入（拆小步提交）。
3. **v1.8.0｜会话阅读增强**：轮次摘要 / 大纲 / Markdown 导出；随后 Skills 管理（单独评审下载与文件安全）。
4. 期间顺手做 **环境变量冲突检测**（只读，小改动），主题跟随系统与备份大小显示按需。

所有新增能力继续保持：只读或仅本机文件写入、`127.0.0.1` + 会话令牌、`0600`/`0700`、写前备份、密钥不入日志 / 审计 / 导出。

## 5. 落地记录

- **v1.7.0（2026-12-29）**：已实现 §3.1 的 **MCP + Prompts** 一期——新「扩展」页、`agykeep/extensions.py`、`/api/extensions*` 接口与 `tests/test_extensions.py`。
  - 提示词目标为 `~/.gemini/config/AGENTS.md`；检测到 `GEMINI.md` 等其它全局规则文件时只提示不接管。
  - 未做 MCP 的 JSON 双视图 / 粘贴配置（先做表单 + 模板 + 从原生文件导入）；Skills 管理仍留待二期单独评审；§3.2–§3.5 未开始。
- **v1.7.1（2026-12-29）**：实现 §3.4 只读版环境变量覆盖检测（`agykeep/envcheck.py`）：`netcheck` / `doctor` / 诊断弹窗均展示，值脱敏、只给建议、不改 shell 配置。
- **v1.7.2（2026-12-29）**：实现 §3.3 第一步「用量导出」（`agykeep/usage_export.py`、`GET /api/usage/export`）——CSV 仅请求日志（UTF-8 BOM、防公式注入），xlsx 含总览 / 请求日志 / 供应商 / 模型 / 每日统计（标准库最小 OOXML，中英双语）；复用 `request_log.agy_request_log_rows()`，支持当前筛选 / 全部历史 / 24 小时模式。未做热力图与自定义定价，留待后续小步提交。
- **v1.7.3（2026-12-29）**：实现 §3.3 第二步「全年热力图」——`agykeep/usage_heatmap.py`、`GET /api/usage/heatmap` 与 `GET /api/usage/day`，用量页常驻近 365 天（53 周 × 7 天）热力图，点某天展开 Token / 请求 / 成本 / 缓存命中率、24 小时趋势与模型分布，Shift 选区间并经 `start` / `end` 应用到整页与导出（底层 token 账本 / 事件 / 请求日志 / 导出同步支持自定义日期区间）；无请求日志或小时明细时回退为生成次数 / 仅按天汇总并明确提示。自定义定价仍留待后续小步提交。
- **v1.7.4（2026-12-29）**：实现 §3.3 最后一步「自定义定价 + models.dev 公开价目导入」——`agykeep/pricing.py`、`<配置目录>/pricing.json`（`0600`）、`GET/POST /api/pricing`（`save` / `clear` / `catalog`）；用量页「定价」弹窗手动维护每百万 Token 的输入 / 输出 / 缓存读 / 缓存写单价，或从公开 models.dev 目录勾选 Google / Anthropic / OpenAI 官方价目导入（用户显式触发、固定 URL、不上传本机数据）；匹配支持精确 ID、后缀回退（`-high` / `-tiered` / `-orchestrator` 等）、最长前缀与 `.` `_` `-` 等价；用量 / 热力图 / 请求日志 / 导出缓存都带价目签名，改价或外部编辑 `pricing.json` 后历史自动按新价重算，`price_version` 变为 `custom-*`。不复制峰谷电价等路由专属项。§3.3 全部落地。
- **v1.7.5（2026-12-29）**：界面对照 cc-switch v4.0.65 界面（左侧栏：应用列表 + 全局页分组 + 底部设置；用量入口带今日指标）与 Antigravity-Manager（顶部胶囊导航 + 右侧图标按钮）做导航整理：桌面端改为 252px 左侧分组侧栏（总览 / 分析 / 配置 + 图标 + 版本徽标，可折叠为 68px 图标栏并记忆），顶栏压缩为面包屑 + 明暗主题图标按钮，速切小窗 / 重启会话移入侧栏底部；≤900px 改为汉堡按钮 + 侧滑抽屉（遮罩 / Esc / 点击导航自动收起），修复 390px 导航截断横向溢出。仅前端外壳（`index.html` / `style.css` / `10_utils.js` / `20_router.js`）与契约测试变更，无后端、接口或合规边界变化；未复制 cc-switch 的应用多选列表、云同步或任何代理能力。
- **v1.7.6（2026-12-29）**：界面布局微调——应用外壳改为 `max-width:1440px` 居中容器（左右 24px 留白，≤1100px 为 16px），侧栏由 `position:fixed` 改为容器内 `position:sticky`，宽屏下侧栏与内容整体居中、不再固定在屏幕最左侧；折叠栏与移动端抽屉行为不变，迷你窗口恢复全宽。仅前端 CSS / 契约测试 / 截图更新。
- **v1.8.0（2026-12-30）**：落地 §3.2 **会话阅读增强**——后端解析失败状态（status=7 / `error_details` / 错误步骤）与显式编辑工具改动文件（`edit_file` / `write_file` / `apply_patch` 等），新增 `group_conversation_rounds`、`read_conversation_all`、`conversation_markdown` 与 `GET /api/conversation/export`（Markdown 附件 + 审计）、CLI `conv --md`；前端会话弹窗改为轮次折叠 + 对话大纲 + 全部 / 对话 / 改动视图 + 消息过滤 + 展开 / 折叠全部 + 复制 / 导出 `.md`，窄屏隐藏大纲；会话列表支持按时间 / 按项目分组与搜索（`/api/conversations` 返回 `workspace`），并修正只有系统步骤时误显示「加载更早消息」的 `has_more` 判断。仍未复制「删除会话」；MCP JSON 双视图 / 密钥掩码、Skills 管理、主题跟随系统等 §3.1 / §3.5 项继续留待后续。
