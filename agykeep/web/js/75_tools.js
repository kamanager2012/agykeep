/* ============================== 安全与诊断（预检 / 网络 / 快照 / 备份） ============================== */
let TOOL_STATE = { preflightAccount: '' };
let SWITCH_PENDING = null;
let BACKUP_STATE = { backups: [], dir: '', keep: 10 };

function toolSize(bytes) {
  const n = Number(bytes || 0);
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

function toolMark(c) {
  if (c.ok) return c.level === 'info' ? '<span class="muted">·</span>' : '<span style="color:var(--green)">✓</span>';
  return c.level === 'warn' ? '<span style="color:var(--amber)">!</span>' : '<span style="color:var(--red)">✗</span>';
}

function preflightAccountOptions(selected) {
  const accs = (STATE.data && STATE.data.accounts) || [];
  const opts = ['<option value="">' + L('仅检查环境（不指定账号）', 'Environment only (no account)') + '</option>'];
  for (const a of accs) {
    const name = (a.label ? a.label + ' · ' : '') + (a.email || a.id) +
      (a.gcp_project ? ' · GCP ' + a.gcp_project : '');
    opts.push('<option value="' + esc(a.id) + '"' + (String(a.id) === String(selected) ? ' selected' : '') + '>' +
      esc(name) + '</option>');
  }
  return opts.join('');
}

function openSecurityTools() {
  const item = (title, desc, onclick) =>
    '<div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border:1px solid var(--line);border-radius:10px">' +
      '<div style="flex:1;min-width:0"><div style="font-size:12.5px;font-weight:600">' + esc(title) + '</div>' +
      '<div class="muted" style="font-size:11px;line-height:1.5">' + esc(desc) + '</div></div>' +
      '<button class="am-btn-ghost" onclick="' + onclick + '">' + esc(L('打开', 'Open')) + '</button></div>';
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('安全与诊断', 'Security & diagnostics') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('切号安全网与网络诊断；全部只在本机运行，凭据不出本机，诊断不发 HTTP 请求、不带凭据。',
        'Switch safety net and network diagnostics; everything runs locally, credentials never leave this machine, and diagnostics send no HTTP requests or credentials.') +
    '</div>' +
    '<div style="display:flex;flex-direction:column;gap:8px;margin-top:14px">' +
      item(L('切号前预检', 'Preflight'),
           L('只读、不联网：账号状态 / 凭据可写 / 运行会话 / 钥匙串 / 同步目标', 'Read-only and offline: account state / writable credentials / running sessions / keyring / sync targets'),
           'openPreflight()') +
      item(L('网络 / 代理 / 地区诊断', 'Network / proxy / region diagnostics'),
           L('DNS / TCP / TLS 握手 + 本机 agy 日志扫描（仅 TLS 握手，不发 HTTP）', 'DNS / TCP / TLS handshakes + local agy log scan (handshake only, no HTTP)'),
           'openNetcheck()') +
      item(L('切号前自动快照', 'Encrypted pre-switch snapshots'),
           L('AES-256-GCM 加密快照列表与一键恢复（恢复前自动备份）', 'AES-256-GCM snapshot list and one-click restore (backs up current data first)'),
           'openSnapshots()') +
      item(L('备份与恢复', 'Backup & restore'),
           L('备份列表、明文/口令加密备份、口令恢复与清理（恢复前自动安全备份）', 'Backup list, plain/passphrase-encrypted backups, passphrase restore and prune (automatic safety backup first)'),
           'openBackups()') +
    '</div>'
  );
}

function openPreflight(accountId) {
  TOOL_STATE.preflightAccount = accountId ? String(accountId) : '';
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('切号前预检', 'Preflight') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('只读、不联网、不改账号库；会按当前设置检查切号目标、凭据可写性、运行中的 agy 会话与同步目标。',
        'Read-only and offline; it checks the switch target, credential writability, running agy sessions and sync targets using current settings.') +
    '</div>' +
    '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:12px 0">' +
      '<span>' + L('账号', 'Account') + '</span>' +
      '<select id="preflightAccount" onchange="TOOL_STATE.preflightAccount=this.value;runPreflight()">' +
        preflightAccountOptions(TOOL_STATE.preflightAccount) + '</select>' +
      '<button class="am-btn-ghost" onclick="runPreflight(this)">' + L('重新预检', 'Run again') + '</button>' +
    '</div>' +
    '<div id="preflightResult" class="empty">' + L('正在检查…', 'Checking…') + '</div>'
  );
  runPreflight();
}

async function runPreflight(btn) {
  if (btn) btn.disabled = true;
  const box = $('#preflightResult');
  if (box) box.innerHTML = '<div class="empty">' + L('正在检查…', 'Checking…') + '</div>';
  try {
    const q = TOOL_STATE.preflightAccount ? '?account=' + encodeURIComponent(TOOL_STATE.preflightAccount) : '';
    const r = await api('/api/preflight' + q);
    renderPreflight(r);
  } catch (e) {
    if (box) box.innerHTML = '<div class="notice" style="border-color:#5b2525;color:var(--red)">' +
      esc(L('预检失败：', 'Preflight failed: ')) + esc(e.message) + '</div>';
  }
  if (btn) btn.disabled = false;
}

function renderPreflight(r) {
  const box = $('#preflightResult');
  if (!box) return;
  const summary = r.ok
    ? (r.warnings ? L('可以切换，有 ' + r.warnings + ' 项提醒', 'Can switch, with ' + r.warnings + ' warning(s)')
                  : L('全部通过，可以切换', 'All checks passed'))
    : L(r.problems + ' 项需要处理', r.problems + ' issue(s) need attention');
  const color = r.ok ? (r.warnings ? 'var(--amber)' : 'var(--green)') : 'var(--red)';
  let html = '<div class="kv" style="margin-bottom:10px">';
  if (r.target) {
    html += '<span>' + L('目标账号', 'Target account') + '</span><span>' +
      esc(r.target.label || r.target.email || '') + '</span>';
  }
  html += '<span>' + L('同步目标', 'Sync targets') + '</span><span class="mono">' +
    esc((r.targets || []).join(', ')) + '</span>';
  html += '<span>' + L('结果', 'Result') + '</span><span style="color:' + color + '"><b>' +
    esc(summary) + '</b></span></div>';
  html += '<table><thead><tr><th></th><th>' + L('检查项', 'Check') + '</th><th>' +
    L('详情', 'Detail') + '</th></tr></thead><tbody>';
  for (const c of (r.checks || [])) {
    html += '<tr><td>' + toolMark(c) + '</td><td>' + esc(c.name || '') + '</td><td>' +
      esc(c.detail || '') + '</td></tr>';
  }
  html += '</tbody></table>';
  box.className = '';
  box.innerHTML = html;
}

function openNetcheck() {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('网络 / 代理 / 地区诊断', 'Network / proxy / region diagnostics') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('只做 DNS、TCP 与到 Google 官方端点的 TLS 握手（直连 / HTTP CONNECT 代理）、本机 agy 日志扫描，并只读检查会压过 agy 配置的环境变量；不发任何 HTTP 请求、不带凭据，代理账号密码与变量值会脱敏。',
        'Only DNS, TCP and TLS handshakes to official Google endpoints (direct / HTTP CONNECT proxy), local agy log scanning, and a read-only check for environment variables overriding agy config; no HTTP requests, no credentials, and proxy credentials / variable values are masked.') +
    '</div>' +
    '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:12px 0">' +
      '<button class="am-btn-primary" onclick="runNetcheck(this, false)">' +
        L('完整诊断（含 TLS 握手）', 'Full check (with TLS handshake)') + '</button>' +
      '<button class="am-btn-ghost" onclick="runNetcheck(this, true)">' +
        L('仅本地检查（不做 TLS 握手）', 'Local only (no TLS handshake)') + '</button>' +
    '</div>' +
    '<div id="netcheckResult" class="empty">' +
      L('点上面的按钮开始诊断', 'Click a button above to start') + '</div>'
  );
}

async function runNetcheck(btn, noConnect) {
  if (btn) btn.disabled = true;
  const box = $('#netcheckResult');
  if (box) {
    box.className = 'empty';
    box.innerHTML = L('正在探测（可能需要几秒）…', 'Probing (may take a few seconds)…');
  }
  try {
    const r = await api('/api/netcheck?no_connect=' + (noConnect ? '1' : '0'));
    renderNetcheck(r);
  } catch (e) {
    if (box) box.innerHTML = '<div class="notice" style="border-color:#5b2525;color:var(--red)">' +
      esc(L('诊断失败：', 'Diagnostics failed: ')) + esc(e.message) + '</div>';
  }
  if (btn) btn.disabled = false;
}

function renderNetcheck(r) {
  const box = $('#netcheckResult');
  if (!box) return;
  const ok = !!r.ok;
  let html = '<div class="kv" style="margin-bottom:10px">' +
    '<span>' + L('平台', 'Platform') + '</span><span class="mono">' + esc(r.platform || '') + '</span>' +
    '<span>' + L('结论', 'Result') + '</span><span style="color:' + (ok ? 'var(--green)' : 'var(--red)') + '"><b>' +
      esc(ok ? L('✓ 探测通过', '✓ Probe passed') : L('✗ 存在不可达的必需项', '✗ Required checks failed')) +
    '</b></span></div>';
  html += '<h2 style="margin-top:12px;font-size:13px">' + L('代理环境变量', 'Proxy environment') + '</h2>';
  const proxies = r.proxies || [];
  if (!proxies.length) {
    html += '<div class="notice" style="margin-top:4px">' +
      L('未设置（HTTPS_PROXY / HTTP_PROXY / ALL_PROXY）', 'Not set (HTTPS_PROXY / HTTP_PROXY / ALL_PROXY)') +
      '</div>';
  } else {
    html += '<table><thead><tr><th>' + L('变量', 'Variable') + '</th><th>' + L('代理', 'Proxy') +
      '</th><th>TCP</th></tr></thead><tbody>' + proxies.map(p => {
        const t = p.tcp || {};
        return '<tr><td class="mono">' + esc(p.var || '') + '</td><td class="mono">' +
          esc(p.redacted || '') + '</td><td>' +
          (t.ok ? '<span style="color:var(--green)">✓ ' + esc(t.ms) + 'ms</span>'
                : '<span style="color:var(--red)">✗ ' + esc(t.error || '') + '</span>') +
          '</td></tr>';
      }).join('') + '</tbody></table>';
  }
  const envr = r.env || {};
  const envConf = envr.conflicts || [];
  html += '<h2 style="margin-top:14px;font-size:13px">' +
    L('环境变量覆盖（只读）', 'Environment overrides (read-only)') + '</h2>';
  if (!envConf.length) {
    html += '<div class="notice" style="margin-top:4px">' +
      L('未发现会压过 agy 配置的 AGY_LLM_GATEWAY_* / GEMINI_* 变量（扫描 ' + (envr.files_scanned || 0) + ' 份启动文件）',
        'No AGY_LLM_GATEWAY_* / GEMINI_* variables overriding agy config (' + (envr.files_scanned || 0) + ' startup file(s) scanned)') + '</div>';
  } else {
    html += '<div class="env-confs">' + envConf.map(c => {
      const src = [];
      if (c.in_process) src.push(L('当前进程', 'process'));
      (c.files || []).forEach(f => src.push(esc(f.path) + ':' + esc(f.line)));
      const advice = (c.advice || []).length
        ? '<div class="muted env-conf-d">' + L('处理：', 'Fix: ') +
          esc((c.advice || []).join(L('；', '; '))) + '</div>' : '';
      return '<div class="env-conf">' +
        '<div class="env-conf-h"><span class="mono">' + esc(c.var) + '</span>' +
          '<span class="mono muted">' + esc(c.value || '—') + '</span>' +
          '<span class="muted">' + L('来源：', 'Source: ') + (src.join(' · ') || '—') + '</span></div>' +
        '<div class="muted env-conf-d">' + esc(c.impact || '') + '</div>' + advice +
        '</div>';
    }).join('') + '</div>';
    (envr.hints || []).forEach(h => {
      html += '<div class="notice" style="color:var(--amber);border-left-color:var(--amber)">' +
        esc(h) + '</div>';
    });
  }
  html += '<h2 style="margin-top:14px;font-size:13px">DNS</h2><table><thead><tr><th>Host</th><th>' +
    L('结果', 'Result') + '</th></tr></thead><tbody>' +
    (r.dns || []).map(d => '<tr><td class="mono">' + esc(d.host) + '</td><td>' +
      (d.ok ? '<span style="color:var(--green)">✓ ' + esc((d.ips || []).join(', ')) + '</span> ' +
              '<span class="muted">(' + esc(d.ms) + 'ms)</span>'
            : '<span style="color:var(--red)">✗ ' + esc(d.error || '') + '</span>') +
      '</td></tr>').join('') + '</tbody></table>';
  html += '<h2 style="margin-top:14px;font-size:13px">' +
    L('Google 端点（仅 TLS 握手）', 'Google endpoints (TLS handshake only)') +
    '</h2><table><thead><tr><th>Host</th><th>' + L('结果', 'Result') +
    '</th></tr></thead><tbody>' +
    (r.endpoints || []).map(ep => {
      if (!ep.attempted) {
        return '<tr><td class="mono">' + esc(ep.host) + '</td><td class="muted">' +
          L('跳过（未做 TLS 握手）', 'Skipped (no TLS handshake)') + '</td></tr>';
      }
      if (ep.ok) {
        return '<tr><td class="mono">' + esc(ep.host) + '</td><td>' +
          '<span style="color:var(--green)">✓ ' + esc(ep.via || '') + '</span> ' +
          '<span class="muted">' + esc(ep.tls || '') + '</span></td></tr>';
      }
      const atts = (ep.attempts || []).map(a =>
        esc((a.via || 'direct') + ': ' + (a.error || ''))).join('<br>');
      return '<tr><td class="mono">' + esc(ep.host) + '</td><td>' +
        '<span style="color:var(--red)">✗ ' + L('不可达', 'Unreachable') + '</span>' +
        (atts ? '<div class="muted" style="font-size:11px">' + atts + '</div>' : '') + '</td></tr>';
    }).join('') + '</tbody></table>';
  const logs = r.logs || {};
  const labels = {
    unsupported_location: L('地区不支持', 'Unsupported location'),
    quota_exhausted: L('额度耗尽/429', 'Quota exhausted/429'),
    stream_idle_timeout: L('流空闲超时', 'Stream idle timeout'),
    timeout: L('超时', 'Timeout'),
    auth: L('认证失败', 'Auth failure'),
    network: L('网络错误', 'Network error')
  };
  html += '<h2 style="margin-top:14px;font-size:13px">' + L('本机 agy 日志', 'Local agy logs') +
    ' <span class="muted" style="font-weight:400">' +
    L('扫描 ' + (logs.files_scanned || 0) + ' 份', (logs.files_scanned || 0) + ' file(s) scanned') +
    '</span></h2>';
  const counts = logs.counts || {};
  const nonzero = Object.keys(counts).filter(k => counts[k]);
  if (!nonzero.length) {
    html += '<div class="notice" style="margin-top:4px">' +
      L('未发现已知错误特征', 'No known error patterns found') + '</div>';
  } else {
    html += '<div style="margin:4px 0 6px">' + nonzero.map(k =>
      '<span class="tag warn">' + esc(labels[k] || k) + ' ' + counts[k] + '</span>').join(' ') + '</div>';
    for (const k of nonzero) {
      for (const line of ((logs.recent || {})[k] || []).slice(-1)) {
        html += '<div class="mono" style="font-size:11px;color:var(--muted);word-break:break-all">[' +
          esc(labels[k] || k) + '] ' + esc(line) + '</div>';
      }
    }
  }
  if ((r.hints || []).length) {
    html += '<h2 style="margin-top:14px;font-size:13px">' + L('建议', 'Hints') + '</h2>' +
      '<ul style="margin:4px 0 0 18px;padding:0;font-size:12px;line-height:1.7">' +
      r.hints.map(h => '<li>' + esc(h) + '</li>').join('') + '</ul>';
  }
  box.className = '';
  box.innerHTML = html;
}

async function openSnapshots() {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('切号前自动快照', 'Encrypted pre-switch snapshots') + '</h3>' +
    '<div id="snapBody" class="empty">' + L('加载中…', 'Loading…') + '</div>'
  );
  try {
    renderSnapshots(await api('/api/snapshots'));
  } catch (e) {
    const box = $('#snapBody');
    if (box) box.innerHTML = '<div class="notice" style="color:var(--red)">' + esc(e.message) + '</div>';
  }
}

function renderSnapshots(r) {
  const box = $('#snapBody');
  if (!box) return;
  const rows = r.snapshots || [];
  let html = '<div class="notice" style="margin-top:0">' +
    L('快照在每次切号前自动创建，使用本机 snapshot.key 做 AES-256-GCM 加密；默认保留最近 30 份。恢复会先用当前数据做一份安全备份。',
      'Snapshots are created automatically before every switch and encrypted with AES-256-GCM using the local snapshot.key; newest 30 are kept. Restoring first makes a safety backup of current data.') +
    '</div>' +
    '<div class="kv" style="margin:10px 0">' +
      '<span>' + L('目录', 'Directory') + '</span><span class="mono">' + esc(r.dir || '') + '</span>' +
      '<span>' + L('数量', 'Count') + '</span><span>' + rows.length + '</span></div>';
  if (!rows.length) {
    html += '<div class="empty">' +
      L('还没有快照（下次切号会自动创建）', 'No snapshots yet (the next switch will create one)') + '</div>';
  } else {
    html += '<table><thead><tr><th>' + L('时间', 'Time') + '</th><th>' + L('文件名', 'File') +
      '</th><th>' + L('大小', 'Size') + '</th><th></th></tr></thead><tbody>' +
      rows.map(row => {
        const when = new Date(Number(row.modified || 0) * 1000).toLocaleString();
        return '<tr><td>' + esc(when) + '</td><td class="mono">' + esc(row.name) + '</td><td>' +
          esc(toolSize(row.size)) + '</td><td><button onclick="snapshotRestore(' +
          jsArg(row.name) + ', this)">' + L('恢复', 'Restore') + '</button></td></tr>';
      }).join('') + '</tbody></table>';
  }
  html += '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">' +
    (rows.length > 30
      ? '<button class="am-btn-ghost" onclick="snapshotPrune(this)">' +
        L('清理旧快照（保留 30）', 'Prune old snapshots (keep 30)') + '</button>'
      : '') +
    '<button class="am-btn-ghost" onclick="closeModal()">' + L('关闭', 'Close') + '</button></div>';
  box.className = '';
  box.innerHTML = html;
}

async function snapshotRestore(name, btn) {
  if (!confirm(L('用快照「' + name + '」覆盖当前账号库？\n恢复前会自动备份当前数据；运行中的 agy 不会被重启。',
                 'Restore snapshot "' + name + '" over the current account store?\nCurrent data is backed up first; running agy sessions are not restarted.'))) return;
  if (btn) btn.disabled = true;
  try {
    await postJSON('/api/snapshots/restore', { name: name, force: true });
    closeModal();
    await refreshState(false);
    toast(L('已从快照恢复：' + name, 'Restored from snapshot: ' + name));
  } catch (e) {
    toast(L('恢复失败：', 'Restore failed: ') + e.message, true);
    if (btn) btn.disabled = false;
  }
}

async function snapshotPrune(btn) {
  if (!confirm(L('清理旧快照，只保留最近 30 份？', 'Prune old snapshots and keep the newest 30?'))) return;
  if (btn) btn.disabled = true;
  try {
    const r = await postJSON('/api/snapshots/prune', { keep: 30 });
    toast(L('已清理 ' + (r.deleted || 0) + ' 个旧快照', 'Pruned ' + (r.deleted || 0) + ' old snapshot(s)'));
    renderSnapshots(await api('/api/snapshots'));
  } catch (e) {
    toast(L('清理失败：', 'Prune failed: ') + e.message, true);
  }
  if (btn) btn.disabled = false;
}

async function backupPlain(btn) {
  if (btn) btn.disabled = true;
  try {
    const r = await postJSON('/api/backup', { encrypt: false });
    showBackupResult(r);
  } catch (e) {
    toast(L('备份失败：', 'Backup failed: ') + e.message, true);
  }
  if (btn) btn.disabled = false;
}

function openEncryptedBackup() {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('加密备份账号库', 'Encrypted account backup') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('使用 PBKDF2-HMAC-SHA256 + AES-256-GCM 加密备份文件；口令不落盘、不进命令行参数，遗失后无法找回。',
        'Encrypts the backup with PBKDF2-HMAC-SHA256 + AES-256-GCM; the passphrase is never stored or passed in argv and cannot be recovered if lost.') +
    '</div>' +
    '<div style="display:flex;flex-direction:column;gap:10px;margin-top:14px">' +
      '<input id="bkPw" type="password" autocomplete="new-password" placeholder="' +
        esc(L('备份口令', 'Backup passphrase')) +
        '" style="padding:9px 11px;border-radius:8px;border:1px solid var(--line);background:var(--input);color:var(--text)">' +
      '<input id="bkPw2" type="password" autocomplete="new-password" placeholder="' +
        esc(L('再输入一次确认', 'Confirm passphrase')) +
        '" style="padding:9px 11px;border-radius:8px;border:1px solid var(--line);background:var(--input);color:var(--text)">' +
    '</div>' +
    '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">' +
      '<button class="am-btn-ghost" onclick="closeModal()">' + L('取消', 'Cancel') + '</button>' +
      '<button class="am-btn-primary" onclick="submitEncryptedBackup(this)">' +
        L('开始加密备份', 'Create encrypted backup') + '</button>' +
    '</div>'
  );
}

async function submitEncryptedBackup(btn) {
  const el1 = $('#bkPw');
  const el2 = $('#bkPw2');
  const pw = el1 ? el1.value : '';
  const pw2 = el2 ? el2.value : '';
  if (!pw) { toast(L('口令不能为空', 'Passphrase cannot be empty'), true); return; }
  if (pw !== pw2) { toast(L('两次输入的口令不一致', 'Passphrases do not match'), true); return; }
  if (btn) btn.disabled = true;
  try {
    const r = await postJSON('/api/backup', { encrypt: true, passphrase: pw });
    showBackupResult(r);
  } catch (e) {
    toast(L('加密备份失败：', 'Encrypted backup failed: ') + e.message, true);
    if (btn) btn.disabled = false;
  }
}

function showBackupResult(r) {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('备份完成', 'Backup complete') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      (r.encrypted
        ? L('已生成 AES-256-GCM 加密备份（口令不落盘）；可在「备份与恢复」中输入口令恢复，或运行 `agykeep restore <文件> --force`。',
            'AES-256-GCM encrypted backup created (passphrase not stored); restore it with the passphrase in Backup & restore, or run `agykeep restore <file> --force`.')
        : L('已生成明文备份（0600 权限）；可在「备份与恢复」中一键恢复，或运行 `agykeep restore <文件> --force`。',
            'Plaintext backup created (0600 permissions); restore it from Backup & restore, or run `agykeep restore <file> --force`.')) +
    '</div>' +
    '<div class="kv" style="margin-top:12px">' +
      '<span>' + L('文件', 'File') + '</span><span class="mono" style="word-break:break-all">' + esc(r.name || '') + '</span>' +
      '<span>' + L('大小', 'Size') + '</span><span>' + esc(toolSize(r.size)) + '</span>' +
      '<span>' + L('路径', 'Path') + '</span><span class="mono" style="word-break:break-all">' + esc(r.path || '') + '</span>' +
    '</div>' +
    '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px">' +
      '<button class="am-btn-ghost" onclick="openBackups()">' + L('返回备份列表', 'Back to backups') + '</button>' +
      '<button class="am-btn-primary" onclick="closeModal()">' + L('关闭', 'Close') + '</button></div>'
  );
}

/* ============================== 切号目标 / 计划 / 结果 ============================== */
function defaultSwitchTarget() {
  const cfg = (STATE.data && STATE.data.settings) || {};
  if (cfg.desktop_sync && cfg.full_sync) return 'all';
  if (cfg.desktop_sync) return 'desktop';
  if (cfg.full_sync) return 'ide';
  return 'cli';
}

function targetsToMode(targets) {
  const set = new Set((targets && targets.length) ? targets : ['cli']);
  if (set.has('desktop') && set.has('ide')) return 'all';
  if (set.has('desktop')) return 'desktop';
  if (set.has('ide')) return 'ide';
  return 'cli';
}

function targetModeTargets(mode) {
  if (mode === 'desktop') return ['cli', 'desktop'];
  if (mode === 'ide') return ['cli', 'ide'];
  if (mode === 'all') return ['cli', 'desktop', 'ide'];
  return ['cli'];
}

function targetModeLabel(mode) {
  if (mode === 'desktop') return L('CLI + 桌面端', 'CLI + Desktop');
  if (mode === 'ide') return L('CLI + IDE', 'CLI + IDE');
  if (mode === 'all') return L('全部（CLI + 桌面端 + IDE）', 'All (CLI + Desktop + IDE)');
  return L('仅 CLI', 'CLI only');
}

function switchTargetOptions(selected, compact) {
  const mode = ['cli', 'desktop', 'ide', 'all'].indexOf(selected) >= 0 ? selected : 'cli';
  const defs = [
    ['cli', compact ? 'CLI' : L('仅 CLI', 'CLI only')],
    ['desktop', compact ? L('桌面端', 'Desktop') : L('CLI + 桌面端', 'CLI + Desktop')],
    ['ide', compact ? 'IDE' : L('CLI + IDE', 'CLI + IDE')],
    ['all', compact ? L('全部', 'All') : L('全部（CLI + 桌面端 + IDE）', 'All (CLI + Desktop + IDE)')],
  ];
  return defs.map(d => '<option value="' + d[0] + '"' + (d[0] === mode ? ' selected' : '') + '>' +
    esc(d[1]) + '</option>').join('');
}

function switchTargetSelectHtml(selected, compact, id, extraStyle) {
  const title = L('切号同步目标：CLI 凭据始终写入；可同时同步桌面端状态或 IDE 兼容文件',
                  'Switch sync target: CLI credentials are always written; optionally also sync desktop state or IDE compat files');
  let onchange = 'event.stopPropagation()';
  if (id === 'swConfirmTarget') onchange = 'changeSwitchTarget(this.value)';
  return '<select' + (id ? ' id="' + esc(id) + '"' : '') + ' class="sw-target' + (compact ? ' compact' : '') +
    '" title="' + esc(title) + '" aria-label="' + esc(title) + '"' +
    (extraStyle ? ' style="' + esc(extraStyle) + '"' : '') +
    (id === 'swConfirmTarget' ? '' : ' onclick="event.stopPropagation()"') +
    ' onchange="' + onchange + '">' + switchTargetOptions(selected, !!compact) + '</select>';
}

function switchTargetFor(btn, explicitMode) {
  if (explicitMode && ['cli', 'desktop', 'ide', 'all'].indexOf(explicitMode) >= 0) return explicitMode;
  const wrap = btn && btn.closest ? btn.closest('.switch-wrap') : null;
  const sel = wrap ? wrap.querySelector('.sw-target') : null;
  const mode = sel ? sel.value : defaultSwitchTarget();
  return ['cli', 'desktop', 'ide', 'all'].indexOf(mode) >= 0 ? mode : 'cli';
}

function switchFromDetail(id, resume, restart) {
  const sel = $('#detailTarget');
  const mode = (sel && sel.value) || defaultSwitchTarget();
  closeModal();
  switchTo(id, null, !!resume, !!restart, mode);
}

function gcpModeText(auth, project) {
  if (String(auth || '').toLowerCase() === 'gcp') {
    return L('GCP pay-as-you-go', 'GCP pay-as-you-go') + (project ? ' · ' + project : '');
  }
  return L('consumer（订阅）', 'consumer (subscription)');
}

function gcpBlockText(gcp) {
  if (!gcp || (!gcp.project && !gcp.location)) return L('无 gcp 块', 'no gcp block');
  return 'project=' + (gcp.project || '?') + L('，location=', ', location=') + (gcp.location || '?');
}

function gcpPlanActionText(plan, done) {
  plan = plan || {};
  if (plan.ok === false || plan.action === 'error') {
    return (done ? L('settings.json 同步失败：', 'settings.json sync failed: ')
                 : L('无法同步 settings.json：', 'Cannot sync settings.json: ')) + (plan.error || L('未知错误', 'unknown error'));
  }
  const act = plan.action || 'none';
  const wSet = done ? L('已写入 gcp 块', 'gcp block written') : L('将写入 gcp 块', 'gcp block will be written');
  const wRemoved = done ? L('已清理 gcp 块（consumer 账号）', 'gcp block removed (consumer account)')
                        : L('将清理 gcp 块（consumer 账号）', 'gcp block will be removed (consumer account)');
  const wClean = done ? L('已清理 modelProvider=gemini 残留', 'modelProvider=gemini removed')
                      : L('将清理 modelProvider=gemini 残留', 'modelProvider=gemini will be removed');
  const also = L('；同时', '; also ');
  if (act === 'set') {
    let text = wSet + '（project=' + (plan.project || '?') + L('，location=', ', location=') + (plan.location || 'global') + '）';
    if (plan.model_provider_removed) text += also + wClean;
    return text;
  }
  if (act === 'removed') {
    let text = wRemoved;
    if (plan.model_provider_removed) text += also + wClean;
    return text;
  }
  if (act === 'cleaned') {
    if (plan.is_gcp) return wClean + L('；gcp 块已一致', '; gcp block already matches');
    return wClean;
  }
  if (plan.exists === false) return L('无需改动，settings.json 保持不存在', 'No change; settings.json is not created');
  return L('无需改动，settings.json 保持不变', 'No change; settings.json stays as is');
}

function gcpSettingsPreviewHtml(plan, done) {
  plan = plan || {};
  const ok = plan.ok !== false && plan.action !== 'error';
  const before = plan.before || {};
  const after = plan.after || {};
  const beforeMp = before.model_provider ? ' · modelProvider=' + esc(before.model_provider) : '';
  const afterMp = after.model_provider ? esc(after.model_provider) : L('无', 'none');
  return '<div class="kv">' +
    '<span>settings.json</span><span class="mono" style="word-break:break-all">' + esc(plan.path || '') + '</span>' +
    '<span>' + L('动作', 'Action') + '</span><span style="color:' + (ok ? 'var(--green)' : 'var(--red)') + '"><b>' +
      esc(gcpPlanActionText(plan, !!done)) + '</b></span>' +
    '<span>' + (done ? L('变更前', 'Before') : L('当前', 'Current')) + '</span><span>' +
      esc(gcpBlockText(before.gcp)) + beforeMp + '</span>' +
    '<span>' + (done ? L('结果', 'Result') : L('切换后', 'After')) + '</span><span>' +
      esc(gcpBlockText(after.gcp)) + ' · modelProvider=' + afterMp +
      (plan.exists === false && plan.action === 'set'
        ? (done ? L('（已创建文件）', ' (file created)') : L('（将创建文件）', ' (file will be created)')) : '') + '</span>' +
    (typeof before.other_keys === 'number'
      ? '<span>' + L('其余键', 'Other keys') + '</span><span>' + L(before.other_keys + ' 个（原样保留）', before.other_keys + ' (kept as is)') + '</span>'
      : '') +
    '</div>';
}

function openSwitchConfirm(id, opts) {
  opts = opts || {};
  SWITCH_PENDING = {
    id: String(id || ''),
    resume: !!opts.resume,
    restart: !!opts.restart,
    targetMode: ['cli', 'desktop', 'ide', 'all'].indexOf(opts.targetMode) >= 0 ? opts.targetMode : defaultSwitchTarget(),
    preview: null,
  };
  showModal(
    '<button class="close" onclick="closeModal();SWITCH_PENDING=null">✕</button>' +
    '<h3>' + L('确认切换账号', 'Confirm account switch') + '</h3>' +
    '<div id="swConfirmBody" class="empty">' + L('正在生成切号计划…', 'Building switch plan…') + '</div>'
  );
  loadSwitchPreview();
}

async function loadSwitchPreview() {
  const p = SWITCH_PENDING;
  const box = $('#swConfirmBody');
  if (!p) return;
  if (box) { box.className = 'empty'; box.innerHTML = L('正在生成切号计划…', 'Building switch plan…'); }
  const wantMode = p.targetMode;
  const q = '?id=' + encodeURIComponent(p.id) + '&target=' + encodeURIComponent(wantMode) +
    (p.restart ? '&restart=1' : '');
  try {
    const r = await api('/api/switch/preview' + q);
    if (!SWITCH_PENDING || SWITCH_PENDING.id !== p.id || SWITCH_PENDING.targetMode !== wantMode) return;
    SWITCH_PENDING.preview = r;
    SWITCH_PENDING.targetMode = targetsToMode(r.targets || targetModeTargets(wantMode));
    renderSwitchConfirm(r);
  } catch (e) {
    if (box) {
      box.className = '';
      box.innerHTML = '<div class="notice" style="margin-top:0;border-color:#5b2525;color:var(--red)">' +
        esc(L('无法生成切号计划：', 'Cannot build switch plan: ')) + esc(e.message) + '</div>';
    }
  }
}

function changeSwitchTarget(mode) {
  if (!SWITCH_PENDING) return;
  SWITCH_PENDING.targetMode = ['cli', 'desktop', 'ide', 'all'].indexOf(mode) >= 0 ? mode : 'cli';
  loadSwitchPreview();
}

function renderSwitchConfirm(r) {
  const box = $('#swConfirmBody');
  if (!box) return;
  const acct = r.account || {};
  const targets = r.targets || ['cli'];
  const pre = r.preflight || { ok: true, problems: 0, warnings: 0, checks: [] };
  const desktop = r.desktop || {};
  const snap = r.snapshot || {};
  const sp = r.settings || {};
  const mode = targetsToMode(targets);
  const pending = SWITCH_PENDING || {};
  const willRestart = !!(pending.restart || r.restart);
  let html = '<div class="kv" style="margin-bottom:10px">' +
    '<span>' + L('目标账号', 'Target account') + '</span><span><b>' + esc(acct.email || acct.id || '') + '</b>' +
      (acct.gcp_project ? ' <span class="pbadge">GCP</span> <span class="mono">' + esc(acct.gcp_project) + '</span>' : '') +
      (acct.label ? ' <span class="muted">· ' + esc(acct.label) + '</span>' : '') + '</span>' +
    '<span>' + L('账号模式', 'Account mode') + '</span><span>' + esc(gcpModeText(acct.auth_method, acct.gcp_project)) + '</span>' +
    '<span>' + L('切号目标', 'Switch target') + '</span><span>' +
      switchTargetSelectHtml(mode, false, 'swConfirmTarget', 'height:28px;max-width:260px;font-size:12px') +
      ' <span class="muted" style="font-size:11px">' + L('改目标后会自动重新预览', 'Change it to refresh the preview') + '</span></span>' +
    (willRestart ? '<span>' + L('会话处理', 'Sessions') + '</span><span style="color:var(--amber)">' + L('将结束运行中的 agy 会话并在原窗口续接（当前回合会中断）', 'Running agy sessions will be restarted in place and resumed (in-flight turn is interrupted)') + '</span>' : '') +
    (pending.resume ? '<span>' + L('切换后', 'After switch') + '</span><span>' + L('将在新终端打开最近对话并续接', 'The latest conversation will be opened and resumed in a new terminal') + '</span>' : '') +
    '</div>';

  html += '<div class="rp-sec"><div class="rp-h"><span>' + L('切号前快照', 'Pre-switch snapshot') + '</span></div>' +
    '<div class="notice" style="margin-top:0">' + L('将自动创建 AES-256-GCM 加密快照（含先回采的旧账号最新令牌），存入 ',
      'An AES-256-GCM encrypted snapshot of the current store (after capturing fresh tokens) will be created in ') +
      '<span class="mono" style="word-break:break-all">' + esc(snap.dir || '') + '</span>' +
      L('；当前 ', '; currently ') + (snap.count || 0) + L(' 份，保留最近 ', ' snapshot(s), newest ') + (snap.keep || 30) + L(' 份。', ' kept.') +
      (snap.key_present ? '' : ' ' + L('首次切号会生成本机 snapshot.key（0600）。', 'The first switch creates a local snapshot.key (0600).')) +
      ' ' + L('快照失败只告警，不阻断切换。', 'A snapshot failure only warns and never blocks the switch.') + '</div></div>';

  const targetRows = [];
  targetRows.push('<tr><td style="color:var(--green)">✓</td><td>CLI</td><td>' +
    L('更新 agy live 凭据并核对（始终写入；切前先回采旧账号令牌）',
      'Update and verify the agy live credential (always written; old account tokens are captured first)') + '</td></tr>');
  if (targets.indexOf('desktop') >= 0) {
    let detail;
    if (!desktop.available) {
      detail = esc(L('未找到 Antigravity Desktop 配置目录，本次会跳过（不报错）',
                     'No Antigravity Desktop config directory found; skipped without error'));
    } else {
      const bits = [];
      if ((desktop.app_storage || []).length) {
        bits.push(esc(L('更新 app_storage.json 的上次登录邮箱与 GCP 标记（' + desktop.app_storage.length + ' 个文件）',
                        'Update app_storage.json last-login email and GCP flag (' + desktop.app_storage.length + ' file(s))')));
      } else {
        bits.push(esc(L('已找到桌面端目录，但没有 app_storage.json', 'Desktop dir found, but no app_storage.json')));
      }
      if ((desktop.scope_files || []).length) {
        bits.push(esc(L('清理 credential-user-scope（' + desktop.scope_files.length + ' 个）',
                        'Remove credential-user-scope (' + desktop.scope_files.length + ')')));
      } else {
        bits.push(esc(L('没有待清理的 credential-user-scope', 'No credential-user-scope to remove')));
      }
      detail = bits.join(L('；', '; '));
      if ((desktop.dirs || []).length) {
        detail += '<div class="muted mono" style="font-size:10.5px;margin-top:3px;word-break:break-all">' +
          esc((desktop.dirs || []).join(' · ')) + '</div>';
      }
    }
    targetRows.push('<tr><td style="color:var(--green)">✓</td><td>' + L('桌面端', 'Desktop') + '</td><td>' + detail + '</td></tr>');
  }
  if (targets.indexOf('ide') >= 0) {
    targetRows.push('<tr><td style="color:var(--green)">✓</td><td>IDE</td><td>' +
      esc(L('写入 IDE 兼容凭据：jetski-standalone / oauth_creds.json / google_accounts.json（合并保留 old 历史）',
             'Write IDE compat credentials: jetski-standalone / oauth_creds.json / google_accounts.json (merges and keeps old history)')) +
      '</td></tr>');
  }
  html += '<div class="rp-sec"><div class="rp-h"><span>' + L('同步目标', 'Sync targets') + '</span>' +
    '<span class="n">' + esc(targets.join(', ')) + '</span></div>' +
    '<table><thead><tr><th></th><th>' + L('目标', 'Target') + '</th><th>' + L('动作', 'Action') +
    '</th></tr></thead><tbody>' + targetRows.join('') + '</tbody></table></div>';

  html += '<div class="rp-sec"><div class="rp-h"><span>settings.json ' + L('预览', 'preview') + '</span>' +
    '<span class="n">' + L('其余键原样保留', 'other keys kept as is') + '</span></div>' +
    gcpSettingsPreviewHtml(sp, false) + '</div>';

  const bad = (pre.checks || []).filter(c => !c.ok && c.level === 'error');
  const warns = (pre.checks || []).filter(c => !c.ok && c.level === 'warn');
  let preHtml = '<div class="rp-sec"><div class="rp-h"><span>' + L('切号前预检', 'Preflight') + '</span>' +
    '<span class="n">' + (pre.ok
      ? (pre.warnings ? esc(L(pre.warnings + ' 项提醒', pre.warnings + ' warning(s)')) : L('全部通过', 'all passed'))
      : esc(L(pre.problems + ' 项需要处理', pre.problems + ' issue(s) to resolve'))) + '</span>' +
    '<span class="grow"></span><button class="am-btn-ghost" style="padding:2px 8px;font-size:11px" onclick="closeModal();SWITCH_PENDING=null;openPreflight(' +
      jsArg(acct.id || '') + ')">' + L('查看完整预检', 'Full preflight') + '</button></div>';
  if (bad.length || warns.length) {
    preHtml += '<div style="display:flex;flex-direction:column;gap:5px;margin-bottom:4px">' +
      bad.concat(warns).map(c => '<div style="font-size:12px;line-height:1.5;color:' +
        (c.level === 'error' ? 'var(--red)' : 'var(--amber)') + '">' +
        (c.level === 'error' ? '✗ ' : '! ') + '<b>' + esc(c.name || '') + '</b>：' + esc(c.detail || '') + '</div>').join('') +
      '</div>';
  } else {
    preHtml += '<div class="notice" style="margin-top:0;color:var(--green);border-color:rgba(16,185,129,.3)">' +
      L('✓ 预检全部通过', '✓ All preflight checks passed') + '</div>';
  }
  preHtml += '</div>';

  const disabled = !pre.ok;
  const confirmLabel = pending.restart ? L('确认切换并原地续接', 'Switch & resume in place')
    : (pending.resume ? L('确认切换并续接', 'Switch & resume') : L('确认切换', 'Confirm switch'));
  html += preHtml + '<div id="swConfirmErr" style="margin-top:10px"></div>' +
    '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap">' +
      '<button class="am-btn-ghost" onclick="closeModal();SWITCH_PENDING=null">' + L('取消', 'Cancel') + '</button>' +
      '<button class="am-btn-primary"' + (disabled ? ' disabled title="' + esc(L('请先处理预检中的错误', 'Resolve the preflight errors first')) + '"' : '') +
        ' onclick="performSwitch(this)">' + confirmLabel + '</button>' +
    '</div>';
  box.className = '';
  box.innerHTML = html;
}

async function performSwitch(btn) {
  const p = SWITCH_PENDING;
  if (!p || !p.preview || !(p.preview.preflight || {}).ok) return;
  if (btn) btn.disabled = true;
  const errBox = $('#swConfirmErr');
  if (errBox) errBox.innerHTML = '';
  const startedAt = Date.now() / 1000;
  try {
    const payload = { id: p.id, resume: !!p.resume, targets: targetModeTargets(p.targetMode) };
    if (p.restart) payload.restart = true;
    const r = await postJSON('/api/switch', payload);
    SWITCH_PENDING = null;
    closeModal();
    await refreshState(false);
    showSwitchResult(r);
    if (r.resume && r.resume.ok) {
      toast(L('已在新终端续接' + (r.resume.title ? '「' + r.resume.title + '」' : '最近对话'),
              'Opened and resumed ' + (r.resume.title ? '"' + r.resume.title + '"' : 'the latest conversation') + ' in a new terminal'));
    } else if (p.resume && r.resume && !r.resume.ok) {
      toast(L('自动续接失败：', 'Auto-resume failed: ') + (r.resume.error || L('未知原因', 'unknown error')) +
        L('，可手动运行 ', '; run manually: ') + (r.resume.fallback || 'agy -c'), true);
    }
    checkSwitchHealth(r.email, startedAt);
  } catch (e) {
    if (errBox) {
      errBox.innerHTML = '<div class="notice" style="margin-top:0;border-color:#5b2525;color:var(--red)">' +
        esc(L('切换失败：', 'Switch failed: ')) + esc(e.message) + '</div>';
    } else {
      toast(L('切换失败：', 'Switch failed: ') + e.message, true);
    }
    if (btn) btn.disabled = false;
  }
}

function showSwitchResult(r) {
  r = r || {};
  const targets = r.targets || ['cli'];
  const desktop = r.desktop || null;
  const settings = r.settings || null;
  const rr = r.restarted || {};
  const resume = r.resume || {};
  let html = '<div class="notice" style="margin-top:0;border-color:rgba(16,185,129,.35);color:var(--green)">' +
    L('✓ 已切换到 ', '✓ Switched to ') + '<b>' + esc(r.email || r.id || '') + '</b>' +
    (r.verified ? ' · ' + L('凭据核对一致', 'credential verified') : '') + '</div>';
  html += '<div class="kv" style="margin-top:12px">' +
    '<span>' + L('账号', 'Account') + '</span><span>' + esc(r.label || r.email || r.id || '') + '</span>' +
    '<span>' + L('同步目标', 'Sync targets') + '</span><span class="mono">' + esc(targets.join(', ')) + '</span>' +
    '<span>' + L('写入凭据文件', 'Credential files') + '</span><span>' +
      esc(L(((r.files || []).length) + ' 个', ((r.files || []).length) + ' file(s)')) + '</span>' +
    '</div>';

  html += '<div class="rp-sec"><div class="rp-h"><span>' + L('切号前快照', 'Pre-switch snapshot') + '</span></div>';
  if (r.snapshot) {
    const snapName = String(r.snapshot).split(/[\\/]/).pop();
    html += '<div class="kv"><span>' + L('快照文件', 'Snapshot') + '</span><span class="mono" style="word-break:break-all">' +
      esc(snapName) + '</span><span>' + L('路径', 'Path') + '</span><span class="mono" style="word-break:break-all">' +
      esc(r.snapshot) + '</span></div>';
  } else if (r.snapshot_error) {
    html += '<div class="notice" style="margin-top:0;border-color:#5b4a1d;color:var(--amber)">' +
      L('快照未创建（未阻断切换）：', 'Snapshot not created (switch not blocked): ') + esc(r.snapshot_error) + '</div>';
  } else {
    html += '<div class="muted" style="font-size:12px">' + L('未创建（本次未返回快照信息）', 'Not created (no snapshot info returned)') + '</div>';
  }
  html += '</div>';

  html += '<div class="rp-sec"><div class="rp-h"><span>' + L('同步结果', 'Sync results') + '</span></div>' +
    '<table><thead><tr><th>' + L('目标', 'Target') + '</th><th>' + L('结果', 'Result') + '</th></tr></thead><tbody>';
  if (targets.indexOf('desktop') >= 0) {
    let d;
    if (!desktop) {
      d = esc(L('未返回桌面端结果', 'No desktop result returned'));
    } else if (!desktop.available) {
      d = esc(L('未找到 Antigravity Desktop 配置目录，已跳过', 'No Antigravity Desktop config directory found; skipped'));
    } else {
      const bits = [];
      bits.push(L('app_storage.json 更新 ' + (desktop.storage_updated || []).length + ' 个',
                  'app_storage.json updated: ' + (desktop.storage_updated || []).length + ' file(s)'));
      bits.push(L('credential-user-scope 清理 ' + (desktop.removed_scope || []).length + ' 个',
                  'credential-user-scope removed: ' + (desktop.removed_scope || []).length));
      if ((desktop.errors || []).length) bits.push(L('警告：', 'warnings: ') + (desktop.errors || []).join('；'));
      if ((desktop.errors || []).length) d = '<span style="color:var(--amber)">' + esc(bits.join(' · ')) + '</span>';
      else d = esc(bits.join(' · '));
    }
    html += '<tr><td>' + L('桌面端', 'Desktop') + '</td><td>' + d + '</td></tr>';
  }
  if (targets.indexOf('ide') >= 0) {
    const files = r.ide_files || [];
    html += '<tr><td>IDE</td><td>' + esc(L('已写入兼容凭据 ' + files.length + ' 个',
      'compat files written: ' + files.length + ' file(s)')) +
      (files.length ? '<div class="muted mono" style="font-size:10.5px;word-break:break-all;margin-top:2px">' +
        esc(files.map(f => String(f).split(/[\\/]/).pop()).join(' · ')) + '</div>' : '') + '</td></tr>';
  }
  if (settings) {
    const ok = settings.ok !== false && settings.action !== 'error';
    html += '<tr><td>settings.json</td><td' + (ok ? '' : ' style="color:var(--red)"') + '>' +
      esc(gcpPlanActionText(settings, true)) +
      (ok && settings.path ? '<div class="muted mono" style="font-size:10.5px;word-break:break-all;margin-top:2px">' +
        esc(settings.path) + '</div>' : '') + '</td></tr>';
  }
  html += '</tbody></table></div>';

  const extras = [];
  if ((rr.respawned || []).length) extras.push(L('原地重启 ' + rr.respawned.length + ' 个会话并续接', rr.respawned.length + ' session(s) restarted in place and resumed'));
  else if (rr.killed) extras.push(L('结束 ' + rr.killed + ' 个旧会话', rr.killed + ' old session(s) stopped'));
  if ((rr.failed || []).length) extras.push(L('原地重启失败 ' + rr.failed.length + ' 个', rr.failed.length + ' in-place restart(s) failed'));
  if (rr.terminal) extras.push(L('已在新终端打开续接', 'Opened resume in a new terminal'));
  if (r.running) extras.push(L('仍有 ' + r.running + ' 个旧 agy 会话，可能写回旧凭据', r.running + ' old agy session(s) still running and may write old credentials back'));
  if (resume && resume.ok) extras.push(L('已在新终端续接对话', 'Conversation resumed in a new terminal'));
  if (r.keyring_verified === true) extras.push(L('系统钥匙串核对一致', 'Keyring verified'));
  else if (r.keyring_verified === false) extras.push(L('系统钥匙串核对不一致（文件凭据已核对）', 'Keyring mismatch (file credential verified)'));
  if (extras.length) html += '<div class="notice">' + esc(extras.join(L('；', '; '))) + '</div>';
  if (r.warning) html += '<div class="notice" style="border-color:#5b4a1d;color:var(--amber)"><b>' +
    L('注意：', 'Note: ') + '</b>' + esc(r.warning) + '</div>';
  html += '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap">' +
    (r.snapshot ? '<button class="am-btn-ghost" onclick="openSnapshots()">' + L('查看快照', 'View snapshots') + '</button>' : '') +
    '<button class="am-btn-primary" onclick="closeModal()">' + L('完成', 'Done') + '</button></div>';
  showModal('<button class="close" onclick="closeModal()">✕</button><h3>' + L('切号完成', 'Switch complete') + '</h3>' + html);
}

/* ============================== 备份与恢复（列表 / 口令恢复 / 清理） ============================== */
async function openBackups() {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('备份与恢复', 'Backup & restore') + '</h3>' +
    '<div id="backupBody" class="empty">' + L('加载中…', 'Loading…') + '</div>'
  );
  await loadBackups();
}

async function loadBackups() {
  const box = $('#backupBody');
  if (!box) return;
  try {
    renderBackups(await api('/api/backups'));
  } catch (e) {
    if ($('#backupBody')) {
      box.className = '';
      box.innerHTML = '<div class="notice" style="margin-top:0;border-color:#5b2525;color:var(--red)">' +
        esc(L('读取备份列表失败：', 'Failed to load backups: ')) + esc(e.message) + '</div>';
    }
  }
}

function renderBackups(r) {
  BACKUP_STATE = { backups: r.backups || [], dir: r.dir || '', keep: Number(r.keep || 10) };
  const box = $('#backupBody');
  if (!box) return;
  const rows = BACKUP_STATE.backups;
  const keep = BACKUP_STATE.keep || 10;
  let html = '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">' +
    '<button class="am-btn-ghost" onclick="backupPlain(this)">' + L('新建明文备份', 'New plain backup') + '</button>' +
    '<button class="am-btn-ghost" onclick="openEncryptedBackup()">' + L('新建加密备份…', 'New encrypted backup…') + '</button>' +
    '<button class="am-btn-ghost" onclick="loadBackups()">' + L('刷新', 'Refresh') + '</button></div>' +
    '<div class="notice" style="margin-top:0">' +
      L('备份保存在本机，默认只保留最近 ' + keep + ' 份（新建时自动清理）。恢复会覆盖当前账号库、登录流程与额度历史，恢复前会自动生成 pre-restore 安全备份；不会修改当前 agy live 凭据。加密备份口令只在本次本地请求的内存中使用，不落盘、不回显、不写日志。',
        'Backups stay on this machine and only the newest ' + keep + ' are kept (pruned on creation). Restoring overwrites the account store, login flows and quota history; a pre-restore safety backup is created first. The live agy credential is not changed. Encrypted-backup passphrases are used in memory for one local request only; never stored, echoed or logged.') +
    '</div>' +
    '<div class="kv" style="margin:10px 0"><span>' + L('目录', 'Directory') + '</span><span class="mono" style="word-break:break-all">' +
      esc(BACKUP_STATE.dir) + '</span><span>' + L('数量', 'Count') + '</span><span>' + rows.length + '</span></div>';
  if (!rows.length) {
    html += '<div class="empty">' + L('还没有备份；点上面的按钮创建明文或加密备份', 'No backups yet; create a plain or encrypted backup above') + '</div>';
  } else {
    html += '<table><thead><tr><th>' + L('时间', 'Time') + '</th><th>' + L('文件', 'File') + '</th><th>' +
      L('类型', 'Type') + '</th><th>' + L('大小', 'Size') + '</th><th></th></tr></thead><tbody>' +
      rows.map(row => {
        const when = new Date(Number(row.modified || 0) * 1000).toLocaleString();
        const tags = [];
        tags.push('<span class="tag">' + (row.encrypted ? L('加密', 'Encrypted') : L('明文', 'Plain')) + '</span>');
        if (row.safety) tags.push('<span class="tag warn">' + L('恢复前自动', 'Pre-restore') + '</span>');
        return '<tr><td>' + esc(when) + '</td><td class="mono" style="word-break:break-all">' + esc(row.name) + '</td><td>' +
          tags.join(' ') + '</td><td>' + esc(toolSize(row.size)) + '</td><td><button onclick="openBackupRestorePrompt(' +
          jsArg(row.name) + ', ' + (row.encrypted ? 'true' : 'false') + ')">' + L('恢复', 'Restore') + '</button></td></tr>';
      }).join('') + '</tbody></table>';
  }
  html += '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap">' +
    '<button class="am-btn-ghost"' + (rows.length <= keep ? ' disabled title="' + esc(L('当前没有超过保留份数的旧备份', 'No backups beyond the retention limit')) + '"' : '') +
      ' onclick="backupPrune(this)">' + L('清理旧备份（保留 ' + keep + '）', 'Prune old backups (keep ' + keep + ')') + '</button>' +
    '<button class="am-btn-ghost" onclick="closeModal()">' + L('关闭', 'Close') + '</button></div>';
  box.className = '';
  box.innerHTML = html;
}

function openBackupRestorePrompt(name, encrypted) {
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('恢复备份', 'Restore backup') + '</h3>' +
    '<div class="notice" style="margin-top:0;border-color:#5b4a1d;color:var(--amber)">' +
      L('将用该备份覆盖当前账号库、登录流程与额度历史；恢复前会自动生成 pre-restore 安全备份。当前 agy live 凭据不会被修改，恢复后请按需切换账号并重启 agy 会话。',
        'This backup will overwrite the current account store, login flows and quota history; a pre-restore safety backup is created first. The live agy credential is not changed; switch accounts and restart agy sessions as needed afterwards.') +
    '</div>' +
    '<div class="kv" style="margin-top:12px"><span>' + L('文件', 'File') + '</span><span class="mono" style="word-break:break-all">' +
      esc(name) + '</span><span>' + L('类型', 'Type') + '</span><span>' +
      (encrypted ? L('口令加密（AES-256-GCM）', 'Passphrase-encrypted (AES-256-GCM)') : L('明文 tar.gz', 'Plaintext tar.gz')) + '</span></div>' +
    (encrypted
      ? '<div style="margin-top:12px"><div class="muted" style="font-size:12px;margin-bottom:6px">' +
        esc(L('输入备份口令（仅随本次本地请求在内存中传递，不保存、不写日志）',
               'Enter the backup passphrase (sent in memory with this local request only; never stored or logged)')) +
        '</div><input id="brPw" type="password" autocomplete="current-password" placeholder="' + esc(L('备份口令', 'Backup passphrase')) +
        '" style="width:100%;box-sizing:border-box;padding:9px 11px;border-radius:8px;border:1px solid var(--line);background:var(--input);color:var(--text)"></div>'
      : '') +
    '<div id="brErr" style="margin-top:10px"></div>' +
    '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap">' +
      '<button class="am-btn-ghost" onclick="openBackups()">' + L('返回列表', 'Back to list') + '</button>' +
      '<button class="am-btn-ghost" onclick="closeModal()">' + L('取消', 'Cancel') + '</button>' +
      '<button class="am-btn-primary" onclick="submitBackupRestore(this, ' + jsArg(name) + ', ' + (encrypted ? 'true' : 'false') + ')">' +
        L('确认恢复', 'Restore') + '</button>' +
    '</div>'
  );
  const el = $('#brPw');
  if (el) el.focus();
}

async function submitBackupRestore(btn, name, encrypted) {
  const pwEl = $('#brPw');
  const pw = pwEl ? pwEl.value : '';
  const errBox = $('#brErr');
  if (encrypted && !pw) {
    if (errBox) errBox.innerHTML = '<div class="notice" style="margin-top:0;color:var(--red)">' +
      esc(L('请输入备份口令', 'Enter the backup passphrase')) + '</div>';
    return;
  }
  if (btn) btn.disabled = true;
  if (errBox) errBox.innerHTML = '';
  try {
    const body = { name: name, force: true };
    if (encrypted) body.passphrase = pw;
    const r = await postJSON('/api/backups/restore', body);
    closeModal();
    await refreshState(false);
    showBackupRestoreResult(r);
  } catch (e) {
    if (errBox) {
      errBox.innerHTML = '<div class="notice" style="margin-top:0;border-color:#5b2525;color:var(--red)">' +
        esc(e.message) + '</div>';
    } else {
      toast(L('恢复失败：', 'Restore failed: ') + e.message, true);
    }
    if (btn) btn.disabled = false;
  }
}

function showBackupRestoreResult(r) {
  r = r || {};
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('恢复完成', 'Restore complete') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('已恢复账号库；恢复前数据已自动备份。当前 live 凭据未变，如界面仍显示旧账号，请切换账号或重启 agy 会话。',
        'Account store restored; the previous data was backed up automatically first. The live credential is unchanged; if the UI still shows the old account, switch accounts or restart agy sessions.') +
    '</div>' +
    '<div class="kv" style="margin-top:12px">' +
      '<span>' + L('文件', 'File') + '</span><span class="mono" style="word-break:break-all">' + esc(r.name || '') + '</span>' +
      '<span>' + L('来源', 'Source') + '</span><span>' + (r.encrypted ? L('口令加密（已解密校验）', 'Passphrase-encrypted (decrypted and verified)') : L('明文 tar.gz', 'Plaintext tar.gz')) + '</span>' +
      '<span>' + L('已恢复文件', 'Restored files') + '</span><span class="mono">' + esc((r.restored || []).join(', ')) + '</span>' +
      '<span>' + L('恢复前安全备份', 'Safety backup') + '</span><span class="mono" style="word-break:break-all">' + esc(r.safety_backup || '') + '</span>' +
    '</div>' +
    '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px">' +
      '<button class="am-btn-ghost" onclick="openBackups()">' + L('查看备份列表', 'View backups') + '</button>' +
      '<button class="am-btn-primary" onclick="closeModal()">' + L('完成', 'Done') + '</button></div>'
  );
}

async function backupPrune(btn) {
  const keep = (BACKUP_STATE && BACKUP_STATE.keep) || 10;
  if (!confirm(L('清理旧备份，只保留最近 ' + keep + ' 份？\n恢复前安全备份也会按同一规则计数。',
                 'Prune old backups and keep only the newest ' + keep + '?\nPre-restore safety backups count under the same rule.'))) return;
  if (btn) btn.disabled = true;
  try {
    const r = await postJSON('/api/backups/prune', { keep: keep });
    toast(L('已清理 ' + (r.deleted || 0) + ' 个旧备份', 'Pruned ' + (r.deleted || 0) + ' old backup(s)'));
    renderBackups(await api('/api/backups'));
  } catch (e) {
    toast(L('清理失败：', 'Prune failed: ') + e.message, true);
    if (btn) btn.disabled = false;
  }
}

/* ============================== GCP 模式与 settings.json 状态 ============================== */
function gcpSettingsStateHtml(s) {
  s = s || {};
  let html = '<div class="kv">' +
    '<span>settings.json</span><span class="mono" style="word-break:break-all">' + esc(s.path || '') + '</span>' +
    '<span>' + L('文件状态', 'File') + '</span><span>' +
      (s.exists ? L('存在', 'Exists') : L('不存在（consumer 不创建）', 'Missing (not created for consumer)')) +
      (s.error ? ' <span style="color:var(--red)">' + esc(s.error) + '</span>' : '') + '</span>' +
    '<span>' + L('gcp 块', 'gcp block') + '</span><span>' + esc(gcpBlockText(s.gcp)) + '</span>' +
    '<span>modelProvider</span><span>' + (s.model_provider
      ? esc(s.model_provider) + (s.model_provider_conflict ? ' <span class="tag warn">' + L('切号时清理', 'removed on switch') + '</span>' : '')
      : L('无', 'none')) + '</span>' +
    (typeof s.other_keys === 'number'
      ? '<span>' + L('其余键', 'Other keys') + '</span><span>' + L(s.other_keys + ' 个（原样保留）', s.other_keys + ' (kept as is)') + '</span>'
      : '') +
    '</div>';
  return html;
}

async function loadGcpPanel() {
  const box = $('#gcpPanel');
  if (!box) return;
  try {
    const r = await api('/api/gcp/status');
    if (!$('#gcpPanel')) return;
    const live = r.live || {};
    let html = '<div class="kv" style="margin-bottom:10px">' +
      '<span>' + L('当前登录', 'Current login') + '</span><span>' +
        (live.email ? esc(live.email) : '<span class="muted">' + L('未检测到 live 凭据', 'No live credential') + '</span>') + '</span>' +
      '<span>' + L('当前模式', 'Current mode') + '</span><span>' +
        (live.email
          ? (live.auth_method === 'gcp' ? '<span class="pbadge">GCP</span> ' : '') + esc(gcpModeText(live.auth_method, live.gcp_project))
          : '—') + '</span></div>' +
      gcpSettingsStateHtml(r.settings) +
      '<div class="notice">' +
        L('切号时会按目标账号模式更新 settings.json：GCP 账号写入/更新 gcp 块，consumer 账号清理残留 gcp 块；冲突的 modelProvider=gemini 总是清理，其余键原样保留。账号详情与切号确认框会显示具体目标的写入预览。',
          'On switch, settings.json follows the target account mode: GCP accounts write/update the gcp block, consumer accounts remove any leftover gcp block; a conflicting modelProvider=gemini is always removed, and other keys are kept. Account details and the switch confirmation show the exact preview for a target.') +
      '</div>' +
      '<div style="display:flex;justify-content:flex-end;margin-top:8px">' +
        '<button class="am-btn-ghost" onclick="loadGcpPanel()">' + L('刷新状态', 'Refresh') + '</button></div>';
    box.className = '';
    box.innerHTML = html;
  } catch (e) {
    if ($('#gcpPanel')) {
      box.className = 'empty';
      box.textContent = L('读取 settings.json 状态失败：', 'Failed to read settings.json status: ') + e.message;
    }
  }
}

async function loadDetailGcp(id) {
  const box = $('#detailGcp');
  if (!box) return;
  try {
    const r = await api('/api/gcp/status?id=' + encodeURIComponent(id));
    if (!$('#detailGcp')) return;
    const t = r.target || {};
    const plan = r.plan || {};
    box.innerHTML = '<div style="font-weight:700;font-size:12px;margin-bottom:6px">' +
      L('目标模式与 settings.json 预览', 'Target mode & settings.json preview') + '</div>' +
      '<div class="kv" style="margin-bottom:6px"><span>' + L('目标模式', 'Target mode') + '</span><span>' +
        (t.auth_method === 'gcp' && t.gcp_project ? '<span class="pbadge">GCP</span> ' : '') +
        esc(gcpModeText(t.auth_method, t.gcp_project)) + '</span></div>' +
      gcpSettingsPreviewHtml(plan, false);
    box.style.borderColor = okColor(plan) ? '' : '#5b4a1d';
  } catch (e) {
    if ($('#detailGcp')) {
      box.textContent = L('读取 settings.json 预览失败：', 'Failed to load settings.json preview: ') + e.message;
    }
  }
}

function okColor(plan) {
  return !!(plan && plan.ok !== false && plan.action !== 'error');
}

function showGcpImportNotice(rows) {
  rows = (rows || []).filter(x => x && x.project);
  if (!rows.length) return;
  const tr = rows.map(x => '<tr><td class="mono" style="word-break:break-all">' + esc(x.email || '—') +
    '</td><td class="mono" style="word-break:break-all">' + esc(x.project) + '</td></tr>').join('');
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('已添加 GCP 项目账号', 'GCP project account(s) added') + '</h3>' +
    '<div class="notice" style="margin-top:0">' +
      L('这些凭据声明为 GCP pay-as-you-go 模式。切换到它们时，agykeep 会把 settings.json 的 gcp 块更新为对应项目和地区，并清理冲突的 modelProvider=gemini；切回 consumer 账号时会清理 gcp 块。其余设置原样保留。',
        'These credentials declare GCP pay-as-you-go mode. When switching to them, agykeep updates the gcp block in settings.json to the matching project and region and removes a conflicting modelProvider=gemini; switching back to a consumer account removes the gcp block. Other settings are kept.') +
    '</div>' +
    '<table><thead><tr><th>' + L('账号', 'Account') + '</th><th>' + L('GCP 项目', 'GCP project') + '</th></tr></thead><tbody>' +
      tr + '</tbody></table>' +
    '<div style="display:flex;justify-content:flex-end;margin-top:14px">' +
      '<button class="am-btn-primary" onclick="closeModal()">' + L('知道了', 'Got it') + '</button></div>'
  );
}
