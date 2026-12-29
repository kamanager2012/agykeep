/* ============================== 扩展（MCP / 提示词） ============================== */
let EXT_TAB = 'mcp';
let EXT_DATA = null;
let EXT_MCP_EDIT = null;
let EXT_PROMPT_EDIT = null;

const EXT_MCP_TEMPLATES = [
  { id: 'fetch', command: 'uvx', args: ['mcp-server-fetch'],
    zh: 'fetch · 抓取网页内容', en: 'fetch · fetch web pages' },
  { id: 'time', command: 'uvx', args: ['mcp-server-time'],
    zh: 'time · 当前时间与时区', en: 'time · current time & timezones' },
  { id: 'memory', command: 'npx', args: ['-y', '@modelcontextprotocol/server-memory'],
    zh: 'memory · 知识图谱记忆', en: 'memory · knowledge graph memory' },
  { id: 'sequential-thinking', command: 'npx', args: ['-y', '@modelcontextprotocol/server-sequential-thinking'],
    zh: 'sequential-thinking · 分步推理', en: 'sequential-thinking · step-by-step reasoning' },
  { id: 'context7', command: 'npx', args: ['-y', '@upstash/context7-mcp'],
    zh: 'context7 · 文档搜索', en: 'context7 · docs search' }
];

function extSyncTabFromHash() {
  try {
    const q = (location.hash.split('?')[1] || '');
    const t = new URLSearchParams(q).get('tab');
    if (t === 'prompts' || t === 'mcp') EXT_TAB = t;
  } catch (e) {}
}
function setExtTab(t) {
  EXT_TAB = t === 'prompts' ? 'prompts' : 'mcp';
  try { history.replaceState(null, '', '#/extensions?tab=' + EXT_TAB); } catch (e) {}
  extRefresh();
}
async function renderExtensions() {
  extSyncTabFromHash();
  try {
    EXT_DATA = await api('/api/extensions');
  } catch (e) {
    $('#page-extensions').innerHTML = '<div class="card">' + L('加载扩展失败：', 'Failed to load extensions: ') + esc(e.message) + '</div>';
    return;
  }
  extRender();
}
async function extRefresh() {
  try {
    EXT_DATA = await api('/api/extensions');
  } catch (e) {
    toast(L('刷新扩展失败：', 'Failed to refresh extensions: ') + e.message, true);
    return;
  }
  extRender();
}
function extRender() {
  const page = $('#page-extensions');
  const d = EXT_DATA;
  if (!page || !d) return;
  const tabs = [['mcp', L('MCP 服务器', 'MCP servers')], ['prompts', L('提示词', 'Prompts')]]
    .map(p => '<button class="seg-btn' + (EXT_TAB === p[0] ? ' on' : '') +
      '" onclick="setExtTab(\'' + p[0] + '\')">' + p[1] + '</button>').join('');
  let body = '';
  if (d.library_error) {
    body += '<div class="notice ext-bad">' + L('扩展库文件异常：', 'Extension library error: ') + esc(d.library_error) + '</div>';
  }
  body += EXT_TAB === 'mcp' ? extMcpHtml(d.mcp || {}) : extPromptsHtml(d.prompts || {});
  page.innerHTML = '<div class="am-dash-head">' +
      '<div><h1 class="am-page-title">' + L('扩展', 'Extensions') + '</h1>' +
      '<div class="am-page-sub">' + L('管理 agy 的 MCP 服务器与全局提示词 · 只写本机文件，不联网', 'Manage agy MCP servers and global prompts · local files only, no network') + '</div></div>' +
      '<div class="am-head-actions"><span class="seg">' + tabs + '</span></div>' +
    '</div>' + body;
}

/* ---- MCP 服务器 ---- */
function extMcpSummary(cfg) {
  cfg = cfg || {};
  if (cfg.url || cfg.serverUrl) {
    let out = String(cfg.url || cfg.serverUrl);
    const h = cfg.headers && typeof cfg.headers === 'object' ? Object.keys(cfg.headers).length : 0;
    if (h) out += ' · ' + L(h + ' 个请求头', h + ' header(s)');
    return out;
  }
  let out = String(cfg.command || '');
  if (Array.isArray(cfg.args) && cfg.args.length) out += ' ' + cfg.args.join(' ');
  const e2 = cfg.env && typeof cfg.env === 'object' ? Object.keys(cfg.env).length : 0;
  if (e2) out += ' · ' + L(e2 + ' 个环境变量', e2 + ' env var(s)');
  return out;
}
function extMcpFind(name) {
  const mcp = (EXT_DATA && EXT_DATA.mcp) || {};
  return (mcp.servers || []).find(s => s.name === name) || null;
}
function extMcpHtml(mcp) {
  const servers = mcp.servers || [];
  const unmanaged = mcp.unmanaged || [];
  const diff = servers.filter(s => s.live_diff).length;
  let html = '<div class="am-panel">' +
    '<div class="am-panel-h">' + icon('terminal') + '<span>' + L('MCP 服务器', 'MCP servers') + '</span>' +
      '<span class="sub-inline mono ext-path" data-no-i18n>' + esc(mcp.path || '') + '</span>' +
      '<span class="ext-grow"></span>' +
      '<button class="am-btn-ghost" onclick="extMcpEdit(\'\')">' + L('添加 MCP 服务器', 'Add MCP server') + '</button>' +
    '</div>';
  if (mcp.error) {
    html += '<div class="notice ext-bad">' + L('原生配置文件异常：', 'Native config error: ') + esc(mcp.error) + '</div>';
  }
  if (diff) {
    html += '<div class="notice ext-warn ext-inline">' +
      L('有 ' + diff + ' 个服务器与 mcp_config.json 不一致（可能被外部修改）。', diff + ' server(s) differ from mcp_config.json (edited externally?).') +
      ' <button class="am-btn-ghost ext-mini" onclick="extMcpSync()">' + L('重新同步', 'Resync') + '</button></div>';
  }
  if (!servers.length) {
    html += '<div class="empty">' + (unmanaged.length
      ? L('还没有纳管的 MCP 服务器。可以在下方导入现有配置，或点右上角添加。', 'No managed MCP servers yet. Import existing ones below or add one above.')
      : L('还没有 MCP 服务器。点右上角「添加 MCP 服务器」从模板创建，或从已有的 mcp_config.json 导入。', 'No MCP servers yet. Use “Add MCP server” to start from a template, or import from an existing mcp_config.json.')) + '</div>';
  } else {
    servers.forEach(s => {
      const cfg = s.config || {};
      const badges = '<span class="tag info">' + (cfg.url ? 'HTTP' : 'stdio') + '</span> ' +
        (s.enabled ? '<span class="tag ok">' + L('已启用', 'Enabled') + '</span>' : '<span class="tag warn">' + L('已停用', 'Disabled') + '</span>') +
        (s.live_diff ? ' <span class="tag bad">' + L('未同步', 'Out of sync') + '</span>' : '');
      html += '<div class="set-row"><div class="set-txt">' +
        '<div class="t"><span class="mono" data-no-i18n>' + esc(s.name) + '</span> ' + badges + '</div>' +
        '<div class="d mono ext-cmd" data-no-i18n>' + esc(extMcpSummary(cfg)) + '</div></div>' +
        '<div class="set-ctrl">' +
          '<button class="toggle' + (s.enabled ? ' on' : '') + '" role="switch" aria-checked="' + (s.enabled ? 'true' : 'false') +
            '" aria-label="' + esc(s.name) + '" onclick="extMcpToggle(' + jsArg(s.name) + ',' + (s.enabled ? 'false' : 'true') + ')"></button>' +
          '<button class="am-btn-ghost" onclick="extMcpEdit(' + jsArg(s.name) + ')">' + L('编辑', 'Edit') + '</button>' +
          '<button class="am-btn-ghost danger" onclick="extMcpDelete(' + jsArg(s.name) + ')">' + L('删除', 'Delete') + '</button>' +
        '</div></div>';
    });
  }
  html += '</div>';
  if (unmanaged.length) {
    html += '<div class="am-panel" style="margin-top:12px"><div class="am-panel-h">' + icon('download') +
      '<span>' + L('配置文件里未纳管的服务器', 'Unmanaged servers in the config file') + '</span>' +
      '<span class="sub-inline">' + L('导入后由 agykeep 统一管理', 'Imported servers are managed by agykeep') + '</span>' +
      '<span class="ext-grow"></span>' +
      '<button class="am-btn-ghost" onclick="extMcpImportAll()">' + L('全部导入', 'Import all') + '</button></div>';
    unmanaged.forEach(u => {
      html += '<div class="set-row"><div class="set-txt"><div class="t">' +
        '<span class="mono" data-no-i18n>' + esc(u.name) + '</span> ' +
        (u.enabled ? '<span class="tag ok">' + L('已启用', 'Enabled') + '</span>' : '<span class="tag warn">' + L('已停用', 'Disabled') + '</span>') +
        '</div><div class="d mono ext-cmd" data-no-i18n>' + esc(extMcpSummary(u.config)) + '</div></div>' +
        '<div class="set-ctrl"><button class="am-btn-ghost" onclick="extMcpImport(' + jsArg(u.name) + ')">' + L('导入', 'Import') + '</button></div></div>';
    });
    html += '</div>';
  }
  return html;
}
function extKvLines(obj, sep) {
  if (!obj || typeof obj !== 'object') return '';
  if (sep === undefined) sep = '=';
  return Object.keys(obj).map(k => k + sep + obj[k]).join('\n');
}
function extParseEnvLines(text) {
  const out = {};
  String(text || '').split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const idx = line.indexOf('=');
    if (idx <= 0) throw new Error(L('环境变量第 ' + (i + 1) + ' 行需要 KEY=VALUE 格式', 'Env line ' + (i + 1) + ' needs KEY=VALUE'));
    out[line.slice(0, idx).trim()] = line.slice(idx + 1);
  });
  return out;
}
function extParseHeaderLines(text) {
  const out = {};
  String(text || '').split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const idx = line.indexOf(':');
    if (idx <= 0) throw new Error(L('请求头第 ' + (i + 1) + ' 行需要 Key: Value 格式', 'Header line ' + (i + 1) + ' needs Key: Value'));
    out[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  });
  return out;
}
function extParseArgLines(text) {
  return String(text || '').split(/\r?\n/).filter(l => l.trim() !== '');
}
function extMcpTypeChange() {
  const sel = $('#extMcpType');
  const http = !!sel && sel.value === 'http';
  const stdioBox = $('#extMcpStdio'), httpBox = $('#extMcpHttp');
  if (stdioBox) stdioBox.classList.toggle('hidden', http);
  if (httpBox) httpBox.classList.toggle('hidden', !http);
}
function extMcpApplyTemplate(id) {
  const t = EXT_MCP_TEMPLATES.find(x => x.id === id);
  if (!t) return;
  const nameEl = $('#extMcpName');
  if (nameEl && EXT_MCP_EDIT && EXT_MCP_EDIT.isNew) nameEl.value = t.id;
  if ($('#extMcpType')) $('#extMcpType').value = 'stdio';
  extMcpTypeChange();
  if ($('#extMcpCmd')) $('#extMcpCmd').value = t.command;
  if ($('#extMcpArgs')) $('#extMcpArgs').value = (t.args || []).join('\n');
  if ($('#extMcpEnv')) $('#extMcpEnv').value = '';
}
function extMcpEdit(name) {
  const existing = name ? extMcpFind(name) : null;
  EXT_MCP_EDIT = existing
    ? { name: existing.name, config: JSON.parse(JSON.stringify(existing.config || {})), enabled: !!existing.enabled, isNew: false }
    : { name: '', config: {}, enabled: true, isNew: true };
  const cfg = EXT_MCP_EDIT.config;
  const isHttp = !!(cfg.url || cfg.serverUrl);
  const tplRow = EXT_MCP_EDIT.isNew
    ? '<div class="ext-frow"><label>' + L('从模板开始', 'Start from a template') + '</label>' +
      '<select id="extMcpTpl" onchange="extMcpApplyTemplate(this.value)"><option value="">' + L('自定义（空白）', 'Custom (blank)') + '</option>' +
      EXT_MCP_TEMPLATES.map(t => '<option value="' + t.id + '">' + esc(UI_LANG === 'en' ? t.en : t.zh) + '</option>').join('') + '</select></div>'
    : '';
  const html = '<h3>' + (EXT_MCP_EDIT.isNew ? L('添加 MCP 服务器', 'Add MCP server') : L('编辑 MCP 服务器', 'Edit MCP server')) +
    '<button class="close" onclick="closeModal()" aria-label="' + L('关闭', 'Close') + '">✕</button></h3>' +
    '<div class="ext-form">' + tplRow +
      '<div class="ext-frow"><label>' + L('名称', 'Name') + '</label><input id="extMcpName" maxlength="64" autocomplete="off" placeholder="' +
        L('例如 fetch', 'e.g. fetch') + '" value="' + esc(EXT_MCP_EDIT.name) + '"' + (EXT_MCP_EDIT.isNew ? '' : ' disabled') + '></div>' +
      '<div class="ext-frow"><label>' + L('连接方式', 'Transport') + '</label><select id="extMcpType" onchange="extMcpTypeChange()">' +
        '<option value="stdio"' + (isHttp ? '' : ' selected') + '>' + L('本地命令（stdio）', 'Local command (stdio)') + '</option>' +
        '<option value="http"' + (isHttp ? ' selected' : '') + '>' + L('HTTP（Streamable HTTP）', 'HTTP (Streamable HTTP)') + '</option></select></div>' +
      '<div id="extMcpStdio">' +
        '<div class="ext-frow"><label>' + L('命令', 'Command') + '</label><input id="extMcpCmd" autocomplete="off" spellcheck="false" placeholder="npx / uvx" value="' + esc(cfg.command || '') + '"></div>' +
        '<div class="ext-frow"><label>' + L('参数', 'Arguments') + ' <span class="muted">' + L('每行一个', 'one per line') + '</span></label>' +
          '<textarea id="extMcpArgs" class="ta ext-ta-sm" spellcheck="false">' + esc((cfg.args || []).join('\n')) + '</textarea></div>' +
        '<div class="ext-frow"><label>' + L('环境变量', 'Environment') + ' <span class="muted">' + L('每行 KEY=VALUE（仅保存在本机）', 'KEY=VALUE per line (stored locally)') + '</span></label>' +
          '<textarea id="extMcpEnv" class="ta ext-ta-sm" spellcheck="false">' + esc(extKvLines(cfg.env)) + '</textarea></div>' +
      '</div>' +
      '<div id="extMcpHttp">' +
        '<div class="ext-frow"><label>' + L('地址', 'URL') + '</label><input id="extMcpUrl" autocomplete="off" spellcheck="false" placeholder="https://example.com/mcp" value="' + esc(cfg.url || cfg.serverUrl || '') + '"></div>' +
        '<div class="ext-frow"><label>' + L('请求头', 'Headers') + ' <span class="muted">' + L('每行 Key: Value（仅保存在本机）', 'Key: Value per line (stored locally)') + '</span></label>' +
          '<textarea id="extMcpHeaders" class="ta ext-ta-sm" spellcheck="false">' + esc(extKvLines(cfg.headers, ': ')) + '</textarea></div>' +
      '</div>' +
      '<label class="ext-check"><input type="checkbox" id="extMcpEnabled"' + (EXT_MCP_EDIT.enabled ? ' checked' : '') + '> ' + L('保存后启用', 'Enable after saving') + '</label>' +
      '<div class="ext-err" id="extMcpErr"></div>' +
      '<div class="ext-foot"><button class="am-btn-ghost" onclick="closeModal()">' + L('取消', 'Cancel') + '</button>' +
        '<button class="am-btn-primary" onclick="extMcpSave()">' + L('保存', 'Save') + '</button></div>' +
    '</div>';
  showModal(html);
  extMcpTypeChange();
}
async function extMcpSave() {
  const fail = msg => {
    const el = $('#extMcpErr');
    if (el) el.textContent = msg;
    toast(msg, true);
  };
  const name = (($('#extMcpName') || {}).value || '').trim();
  if (!name) return fail(L('名称不能为空', 'Name is required'));
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) {
    return fail(L('名称只能包含字母、数字、点、下划线、连字符，以字母或数字开头', 'Name may only contain letters, digits, dot, underscore, hyphen, starting alphanumeric'));
  }
  const type = ($('#extMcpType') || {}).value || 'stdio';
  const base = EXT_MCP_EDIT && EXT_MCP_EDIT.config ? Object.assign({}, EXT_MCP_EDIT.config) : {};
  ['command', 'args', 'env', 'url', 'headers', 'serverUrl', 'type', 'disabled'].forEach(k => { delete base[k]; });
  try {
    if (type === 'http') {
      const url = (($('#extMcpUrl') || {}).value || '').trim();
      if (!url) return fail(L('HTTP 地址不能为空', 'URL is required'));
      const headers = extParseHeaderLines(($('#extMcpHeaders') || {}).value || '');
      base.url = url;
      if (Object.keys(headers).length) base.headers = headers;
    } else {
      const cmd = (($('#extMcpCmd') || {}).value || '').trim();
      if (!cmd) return fail(L('命令不能为空', 'Command is required'));
      const args = extParseArgLines(($('#extMcpArgs') || {}).value || '');
      const env = extParseEnvLines(($('#extMcpEnv') || {}).value || '');
      base.command = cmd;
      if (args.length) base.args = args;
      if (Object.keys(env).length) base.env = env;
    }
  } catch (e) {
    return fail(e.message);
  }
  const enabled = !!($('#extMcpEnabled') && $('#extMcpEnabled').checked);
  const btn = document.querySelector('.ext-foot .am-btn-primary');
  if (btn) btn.disabled = true;
  try {
    await postJSON('/api/extensions/mcp', { action: 'save', name: name, config: base, enabled: enabled });
    closeModal();
    EXT_MCP_EDIT = null;
    toast(L('已保存 MCP 服务器', 'MCP server saved'));
    await extRefresh();
  } catch (e) {
    if (btn) btn.disabled = false;
    fail(e.message);
  }
}
async function extMcpToggle(name, enabled) {
  try {
    await postJSON('/api/extensions/mcp', { action: 'toggle', name: name, enabled: !!enabled });
    toast(enabled ? L('已启用 ', 'Enabled ') + name : L('已停用 ', 'Disabled ') + name);
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
async function extMcpDelete(name) {
  if (!confirm(L('删除 MCP 服务器「' + name + '」？\n会同时从 mcp_config.json 中移除。',
                 'Delete MCP server “' + name + '”?\nIt will also be removed from mcp_config.json.'))) return;
  try {
    await postJSON('/api/extensions/mcp', { action: 'delete', name: name });
    toast(L('已删除 ', 'Deleted ') + name);
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
async function extMcpImportNames(names) {
  try {
    const r = await postJSON('/api/extensions/mcp', { action: 'import', names: names });
    const n = (r.imported || []).length;
    if (!n) { toast(L('没有可导入的服务器', 'Nothing new to import')); return; }
    toast(L('已导入 ' + n + ' 个 MCP 服务器', 'Imported ' + n + ' MCP server(s)'));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
function extMcpImport(name) { return extMcpImportNames([name]); }
function extMcpImportAll() {
  const u = ((EXT_DATA && EXT_DATA.mcp) || {}).unmanaged || [];
  return extMcpImportNames(u.map(x => x.name));
}
async function extMcpSync() {
  try {
    const r = await postJSON('/api/extensions/mcp', { action: 'sync' });
    toast(L('已重新同步 ' + (r.synced || 0) + ' 个 MCP 服务器', 'Resynced ' + (r.synced || 0) + ' MCP server(s)'));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}

/* ---- 提示词 ---- */
function extPromptFind(id) {
  const p = (EXT_DATA && EXT_DATA.prompts) || {};
  return (p.items || []).find(it => it.id === id) || null;
}
function extPromptsHtml(p) {
  const items = p.items || [];
  const active = items.find(it => it.active) || null;
  const other = p.other_rules || [];
  let html = '<div class="am-panel">' +
    '<div class="am-panel-h">' + icon('shield') + '<span>' + L('全局提示词', 'Global prompts') + '</span>' +
      '<span class="sub-inline mono ext-path" data-no-i18n>' + esc(p.target_path || '') + (p.target_exists ? ' · ' + p.target_bytes + ' B' : '') + '</span>' +
      '<span class="ext-grow"></span>' +
      '<button class="am-btn-ghost" onclick="extPromptImport()">' + L('导入当前文件', 'Import current file') + '</button>' +
      '<button class="am-btn-primary" onclick="extPromptEdit(\'\')">' + L('添加提示词', 'Add prompt') + '</button>' +
    '</div>' +
    '<div class="ext-hint">' + L('同时只启用一条：启用会把正文写入 AGENTS.md；首次启用会保存原有内容（名为「原始提示词」）并记录基线，停用后恢复原样。',
      'One active at a time: enabling writes the prompt to AGENTS.md; the original content is saved as a “Raw prompt” and remembered, and disabling restores it.') + '</div>';
  if (p.read_error) html += '<div class="notice ext-bad">' + esc(p.read_error) + '</div>';
  if (other.length) {
    html += '<div class="notice ext-warn">' + L('检测到其他全局规则文件：', 'Other global rule files found: ') +
      other.map(r => '<span class="mono" data-no-i18n>' + esc(r.path) + '</span> (' + r.bytes + ' B)').join(L('、', ', ')) +
      ' · ' + L('agy 会一并加载；本页只管理 AGENTS.md。', 'agy loads these too; this page only manages AGENTS.md.') + '</div>';
  }
  if (active) {
    html += '<div class="ext-active"><div><span class="tag ok">' + L('启用中', 'Active') + '</span> <b data-no-i18n>' + esc(active.name) + '</b> ' +
      '<span class="muted">' + (p.file_matches_active ? L('已写入 AGENTS.md', 'written to AGENTS.md') : L('目标文件缺失或被外部清空', 'target file missing or cleared')) + '</span></div>' +
      '<div class="ext-acts">' +
        (p.file_matches_active ? '' : '<button class="am-btn-ghost" onclick="extPromptEnable(' + jsArg(active.id) + ', false)">' + L('重新应用', 'Re-apply') + '</button>') +
        '<button class="am-btn-ghost warn" onclick="extPromptDisable()">' + L('停用并恢复原文件', 'Disable & restore') + '</button>' +
      '</div></div>';
  } else {
    html += '<div class="ext-idle">' + L('当前没有启用的提示词。', 'No prompt is active.') + '</div>';
  }
  if (!items.length) {
    html += '<div class="empty">' + L('还没有提示词预设。点「添加提示词」新建，或把当前 AGENTS.md 导入为一条。',
      'No prompt presets yet. Add one, or import the current AGENTS.md.') + '</div>';
  } else {
    items.forEach(it => {
      const badges = (it.active ? '<span class="tag ok">' + L('启用中', 'Active') + '</span> ' : '') +
        (it.over_limit ? '<span class="tag warn">' + L('超过 24 KB，agy 可能截断', 'Over 24 KB; agy may truncate') + '</span> ' : '');
      const preview = String(it.content || '').replace(/\s+/g, ' ').slice(0, 120);
      html += '<div class="set-row"><div class="set-txt">' +
        '<div class="t"><span data-no-i18n>' + esc(it.name) + '</span> ' + badges + '</div>' +
        (it.description ? '<div class="d" data-no-i18n>' + esc(it.description) + '</div>' : '') +
        '<div class="d mono ext-preview" data-no-i18n>' + esc(preview) + (String(it.content || '').length > 120 ? '…' : '') + ' · ' + it.bytes + ' B</div>' +
        '</div><div class="set-ctrl">' +
          (it.active ? '' : '<button class="am-btn-ghost" onclick="extPromptEnable(' + jsArg(it.id) + ', ' + (it.over_limit ? 'true' : 'false') + ')">' + L('启用', 'Enable') + '</button>') +
          '<button class="am-btn-ghost" onclick="extPromptEdit(' + jsArg(it.id) + ')">' + L('编辑', 'Edit') + '</button>' +
          '<button class="am-btn-ghost danger" onclick="extPromptDelete(' + jsArg(it.id) + ',' + jsArg(it.name) + ')"' +
            (it.active ? ' disabled title="' + L('启用中的提示词需先停用', 'Deactivate before deleting') + '"' : '') + '>' + L('删除', 'Delete') + '</button>' +
        '</div></div>';
    });
  }
  html += '</div>';
  return html;
}
function extPromptCount() {
  const ta = $('#extPromptContent'), el = $('#extPromptCount');
  if (!ta || !el) return;
  const n = new Blob([ta.value]).size;
  const warn = (EXT_DATA && EXT_DATA.prompts && EXT_DATA.prompts.warn_bytes) || 24000;
  el.textContent = n + ' B' + (n > warn ? L(' · 超过 agy 24 KB 上限，可能被截断', ' · over agy 24 KB limit, may be truncated') : '');
  el.style.color = n > warn ? 'var(--amber)' : '';
}
function extPromptEdit(id) {
  const existing = id ? extPromptFind(id) : null;
  EXT_PROMPT_EDIT = existing
    ? { id: existing.id, active: !!existing.active, isNew: false }
    : { id: '', active: false, isNew: true };
  const it = existing || { name: '', description: '', content: '' };
  const saveLabel = EXT_PROMPT_EDIT.active ? L('保存并覆盖 AGENTS.md', 'Save & overwrite AGENTS.md') : L('保存', 'Save');
  const html = '<h3>' + (existing ? L('编辑提示词', 'Edit prompt') : L('添加提示词', 'Add prompt')) +
    '<button class="close" onclick="closeModal()" aria-label="' + L('关闭', 'Close') + '">✕</button></h3>' +
    '<div class="ext-form">' +
      '<div class="ext-frow"><label>' + L('名称', 'Name') + '</label><input id="extPromptName" maxlength="80" autocomplete="off" value="' + esc(it.name) + '"></div>' +
      '<div class="ext-frow"><label>' + L('说明', 'Description') + ' <span class="muted">' + L('可选，只在 agykeep 里显示', 'optional, shown only in agykeep') + '</span></label><input id="extPromptDesc" maxlength="200" autocomplete="off" value="' + esc(it.description) + '"></div>' +
      '<div class="ext-frow"><label>' + L('正文（Markdown）', 'Content (Markdown)') + ' <span class="muted" id="extPromptCount"></span></label>' +
        '<textarea id="extPromptContent" class="ta ext-prompt-ta" spellcheck="false" oninput="extPromptCount()">' + esc(it.content) + '</textarea></div>' +
      '<div class="ext-err" id="extPromptErr"></div>' +
      '<div class="ext-foot"><button class="am-btn-ghost" onclick="closeModal()">' + L('取消', 'Cancel') + '</button>' +
        '<button class="am-btn-primary" onclick="extPromptSave()">' + esc(saveLabel) + '</button></div>' +
    '</div>';
  showModal(html);
  extPromptCount();
}
async function extPromptSave() {
  const fail = msg => {
    const el = $('#extPromptErr');
    if (el) el.textContent = msg;
    toast(msg, true);
  };
  const name = (($('#extPromptName') || {}).value || '').trim();
  const desc = (($('#extPromptDesc') || {}).value || '').trim();
  const content = ($('#extPromptContent') || {}).value || '';
  if (!name) return fail(L('名称不能为空', 'Name is required'));
  if (!content.trim()) return fail(L('正文不能为空', 'Content is required'));
  const wasActive = !!(EXT_PROMPT_EDIT && EXT_PROMPT_EDIT.active);
  const btn = document.querySelector('.ext-foot .am-btn-primary');
  if (btn) btn.disabled = true;
  try {
    await postJSON('/api/extensions/prompts', {
      action: 'save', id: EXT_PROMPT_EDIT ? EXT_PROMPT_EDIT.id : '',
      name: name, description: desc, content: content
    });
    closeModal();
    EXT_PROMPT_EDIT = null;
    toast(wasActive ? L('已保存并覆盖 AGENTS.md', 'Saved and overwrote AGENTS.md') : L('提示词已保存', 'Prompt saved'));
    await extRefresh();
  } catch (e) {
    if (btn) btn.disabled = false;
    fail(e.message);
  }
}
async function extPromptEnable(id, overLimit) {
  if (overLimit && !confirm(L('这条提示词超过 agy 的 24 KB 单文件上限，超出部分会被截断。仍要启用？',
    'This prompt exceeds agy’s 24 KB per-file limit and will be truncated. Enable anyway?'))) return;
  try {
    await postJSON('/api/extensions/prompts', { action: 'enable', id: id });
    toast(L('已启用并写入 AGENTS.md', 'Enabled and written to AGENTS.md'));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
async function extPromptDisable() {
  try {
    await postJSON('/api/extensions/prompts', { action: 'disable' });
    toast(L('已停用并恢复原文件', 'Disabled; original file restored'));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
async function extPromptDelete(id, name) {
  if (!confirm(L('删除提示词「' + name + '」？目标文件不会被改动。',
                 'Delete prompt “' + name + '”? The target file will not be changed.'))) return;
  try {
    await postJSON('/api/extensions/prompts', { action: 'delete', id: id });
    toast(L('已删除提示词', 'Prompt deleted'));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
async function extPromptImport() {
  try {
    const r = await postJSON('/api/extensions/prompts', { action: 'import' });
    toast(L('已导入为预设：', 'Imported as preset: ') + (r.name || ''));
    await extRefresh();
  } catch (e) { toast(e.message, true); }
}
