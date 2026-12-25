/* ============================== 安全与诊断（预检 / 网络 / 快照 / 备份） ============================== */
let TOOL_STATE = { preflightAccount: '' };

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
      item(L('加密备份账号库', 'Encrypted account backup'),
           L('PBKDF2 + AES-256-GCM 口令加密；明文备份在「设置 → 通用」', 'PBKDF2 + AES-256-GCM passphrase encryption; plain backup is in Settings → General'),
           'openEncryptedBackup()') +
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
      L('只做 DNS、TCP 与到 Google 官方端点的 TLS 握手（直连 / HTTP CONNECT 代理）及本机 agy 日志扫描；不发任何 HTTP 请求、不带凭据，代理账号密码会脱敏。',
        'Only DNS, TCP and TLS handshakes to official Google endpoints (direct / HTTP CONNECT proxy) plus local agy log scanning; no HTTP requests, no credentials, and proxy credentials are masked.') +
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
        '" style="padding:9px 11px;border-radius:8px;border:1px solid var(--line);background:#0d1119;color:var(--text)">' +
      '<input id="bkPw2" type="password" autocomplete="new-password" placeholder="' +
        esc(L('再输入一次确认', 'Confirm passphrase')) +
        '" style="padding:9px 11px;border-radius:8px;border:1px solid var(--line);background:#0d1119;color:var(--text)">' +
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
        ? L('已生成 AES-256-GCM 加密备份（口令不落盘）；恢复时运行 `agykeep restore <文件> --force`。',
            'AES-256-GCM encrypted backup created (passphrase not stored); restore with `agykeep restore <file> --force`.')
        : L('已生成明文备份（0600 权限）；恢复时运行 `agykeep restore <文件> --force`。',
            'Plaintext backup created (0600 permissions); restore with `agykeep restore <file> --force`.')) +
    '</div>' +
    '<div class="kv" style="margin-top:12px">' +
      '<span>' + L('文件', 'File') + '</span><span class="mono">' + esc(r.name || '') + '</span>' +
      '<span>' + L('大小', 'Size') + '</span><span>' + esc(toolSize(r.size)) + '</span>' +
      '<span>' + L('路径', 'Path') + '</span><span class="mono">' + esc(r.path || '') + '</span>' +
    '</div>' +
    '<div style="display:flex;justify-content:flex-end;margin-top:14px">' +
      '<button class="am-btn-primary" onclick="closeModal()">' + L('关闭', 'Close') + '</button></div>'
  );
}
