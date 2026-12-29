/* ============================== 路由 ============================== */
const NAV_PAGES = {
  dashboard: ['仪表盘', 'Dashboard'],
  accounts: ['账号', 'Accounts'],
  requests: ['请求日志', 'Request Logs'],
  usage: ['用量统计', 'Usage'],
  extensions: ['扩展', 'Extensions'],
  settings: ['设置', 'Settings'],
  mini: ['速切小窗', 'Mini switcher']
};
function currentRoute() {
  const qs = new URLSearchParams(location.search || '');
  let h = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
  if (!h) h = qs.get('mini') === '1' ? 'mini' : 'dashboard';
  if (h === 'calls') h = 'requests';
  return ['dashboard', 'accounts', 'requests', 'usage', 'extensions', 'settings', 'mini'].indexOf(h) >= 0 ? h : 'dashboard';
}
function showPage(page) {
  ROUTE = page;
  closeNavDrawer();
  document.body.classList.toggle('mini-mode', page === 'mini');
  $$('.page').forEach(el => el.classList.toggle('active', el.id === 'page-' + page));
  $$('nav.tabs a').forEach(a => {
    const on = a.dataset.page === page;
    a.classList.toggle('active', on);
    if (on) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  updateHeadTitle();
  window.scrollTo({ top: 0 });
  loadPage(page);
}

/* ---- 应用外壳（v1.7.5）：侧栏折叠 / 移动端抽屉 / 中英文案 ---- */
function initShellIcons() {
  $$('[data-icon]').forEach(el => {
    const name = el.getAttribute('data-icon');
    if (name && ICONS[name]) el.innerHTML = icon(name);
  });
}
function initShell() {
  let collapsed = '0';
  try { collapsed = localStorage.getItem('agy_nav_collapsed') === '1' ? '1' : '0'; } catch (e) {}
  document.documentElement.dataset.navCollapsed = collapsed;
  initShellIcons();
  syncShellTexts();
}
function openNavDrawer() {
  if (window.innerWidth > 900) return;
  document.body.classList.add('nav-open');
  const t = $('#navToggle');
  if (t) t.setAttribute('aria-expanded', 'true');
  const act = $('#sideNav a.active') || $('#sideNav a');
  if (act) setTimeout(() => { try { act.focus({ preventScroll: true }); } catch (e) {} }, 80);
}
function closeNavDrawer() {
  if (!document.body.classList.contains('nav-open')) return;
  document.body.classList.remove('nav-open');
  const t = $('#navToggle');
  if (t) t.setAttribute('aria-expanded', 'false');
}
function toggleNavCollapsed() {
  const next = document.documentElement.dataset.navCollapsed === '1' ? '0' : '1';
  document.documentElement.dataset.navCollapsed = next;
  try { localStorage.setItem('agy_nav_collapsed', next); } catch (e) {}
  syncShellTexts();
}
function updateHeadTitle() {
  const el = $('#headTitle');
  if (!el) return;
  const page = (typeof ROUTE !== 'undefined' && ROUTE && NAV_PAGES[ROUTE]) ? ROUTE : currentRoute();
  const m = NAV_PAGES[page] || NAV_PAGES.dashboard;
  el.textContent = L(m[0], m[1]);
}
function syncShellTexts() {
  // 侧栏导航：图标 + 当前语言标签 + 折叠后的悬浮提示
  $$('nav.tabs a[data-page]').forEach(a => {
    const m = NAV_PAGES[a.dataset.page];
    if (!m) return;
    const t = L(m[0], m[1]);
    const nl = a.querySelector('.nl');
    if (nl) nl.textContent = t;
    a.title = t;
    a.setAttribute('aria-label', t);
  });
  $$('.side-group[data-zh]').forEach(g => {
    g.textContent = L(g.getAttribute('data-zh'), g.getAttribute('data-en'));
  });
  const setBtn = (id, label, iconName) => {
    const b = $(id);
    if (!b) return;
    b.title = label;
    b.setAttribute('aria-label', label);
    if (iconName) {
      const ico = b.querySelector('.ni');
      if (ico) ico.innerHTML = icon(iconName);
    }
  };
  setBtn('#miniBtn', L('打开轻量速切小窗', 'Open compact quick-switcher'));
  const ml = $('#miniLabel');
  if (ml) ml.textContent = L('速切小窗', 'Mini switcher');
  const toggle = $('#navToggle');
  if (toggle) {
    const t = L('打开菜单', 'Open menu');
    toggle.title = t;
    toggle.setAttribute('aria-label', t);
  }
  const close = $('#navClose');
  if (close) {
    const t = L('关闭菜单', 'Close menu');
    close.title = t;
    close.setAttribute('aria-label', t);
  }
  const collapsed = document.documentElement.dataset.navCollapsed === '1';
  const ct = collapsed ? L('展开菜单', 'Expand menu') : L('收起菜单', 'Collapse menu');
  setBtn('#navCollapse', ct, collapsed ? 'chevrons-right' : 'chevrons-left');
  const cl = $('#navCollapseLabel');
  if (cl) cl.textContent = ct;
  // 重启会话按钮：运行中才显示，并带上会话数量
  const st = (typeof STATE !== 'undefined' && STATE.data) || {};
  const running = !!st.running;
  const n = st.running_count || 1;
  const rt = running
    ? L('重启 agy 会话 (' + n + ')', 'Restart agy sessions (' + n + ')')
    : L('重启 agy 会话', 'Restart agy sessions');
  const rb = $('#restartBtn');
  if (rb) {
    rb.classList.toggle('hidden', !running);
    rb.title = rt;
    rb.setAttribute('aria-label', rt);
  }
  const rl = $('#restartLabel');
  if (rl) rl.textContent = rt;
  const hb = $('.head-brand');
  if (hb) hb.textContent = 'agykeep';
  syncThemeBtn();
  updateHeadTitle();
}
window.addEventListener('resize', () => { if (window.innerWidth > 900) closeNavDrawer(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeNavDrawer(); });

async function loadPage(page) {
  if (page === 'dashboard') await renderDashboard();
  else if (page === 'accounts') await renderAccounts();
  else if (page === 'requests') await loadRequests();
  else if (page === 'usage') await loadUsage();
  else if (page === 'extensions') await renderExtensions();
  else if (page === 'settings') await renderSettings();
  else if (page === 'mini') await renderMini();
  const qv = location.hash.split('?')[1] || '';
  const cvm = /conv=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/.exec(qv);
  if (cvm && !window.__convOpened) {
    window.__convOpened = 1;
    setTimeout(() => openConversation(cvm[1]), 300);
  }
}
async function boot() {
  try {
    initShell();
    STATE.data = await api('/api/state');
    syncLanguageFromState();
    renderShell();
    showPage(currentRoute());
    if (quotaRefreshPending()) startQuotaWatch('');
    setTimeout(function () { autoCheckUpdate(); }, 2500);
  } catch (e) {
    $('#page-dashboard').innerHTML = '<div class="card">加载失败：' + esc(e.message) + '</div>';
  }
}
function renderShell() {
  const st = STATE.data;
  if (!st) return;
  const av = $('#agyver');
  if (av) av.textContent = st.agy_version || '?';
  syncShellTexts();
}
window.addEventListener('hashchange', () => showPage(currentRoute()));
document.addEventListener('click', e => {
  const a = e.target.closest('a[data-page]');
  if (a) { e.preventDefault(); closeNavDrawer(); location.hash = '#/' + a.dataset.page; }
});
