/* ============================== 用量统计 ============================== */
const USAGE_RANGES = [
  { key: 'd1', label: '今日', days: 1 },
  { key: 'h24', label: '24 小时', days: 1, hours: 24 },
  { key: 'd7', label: '近 7 天', days: 7 },
  { key: 'd14', label: '近 14 天', days: 14 },
  { key: 'd30', label: '近 30 天', days: 30 },
  { key: 'd90', label: '近 90 天', days: 90 },
  { key: 'd180', label: '近 180 天', days: 180 },
  { key: 'd360', label: '近 360 天', days: 360 },
];
const USAGE = {
  key: 'd7', days: 7, hours: 0, allQuota: false, logAll: false,
  start: '', end: '', lastRange: null,
  heat: null, heatLoading: false, heatError: '', heatSeq: 0,
  heatAnchor: '', dayDate: '', dayDetail: null, dayLoading: false, dayError: '', daySeq: 0,
};
const PRICING = {
  data: null, error: '', tab: 'custom', draft: [], loading: false, saving: false, seq: 0,
  modalOpen: false,
  catalog: null, catalogLoading: false, catalogError: '', catalogFilter: '', catalogSel: {},
};
let USAGE_TAB = 'overview';
function setUsageTab(t) {
  USAGE_TAB = (t === 'detail') ? 'detail' : 'overview';
  if (USAGE.data) renderUsage();
}
(function () {
  const m = /#\/usage\?([^#]*)/.exec(location.hash) || [];
  const q = new URLSearchParams(m[1] || '');
  const qs0 = q.get('start') || '', qe0 = q.get('end') || '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(qs0) && /^\d{4}-\d{2}-\d{2}$/.test(qe0) && qs0 <= qe0) {
    USAGE.key = 'range'; USAGE.start = qs0; USAGE.end = qe0; USAGE.days = 1; USAGE.hours = 0;
    return;
  }
  const hours = Math.round(Number(q.get('hours') || 0));
  const rawDays = q.get('days');
  if (isFinite(hours) && hours > 0) {
    USAGE.key = 'h24'; USAGE.days = 1; USAGE.hours = Math.max(1, Math.min(24, hours));
    return;
  }
  if (String(rawDays || '').toLowerCase() === 'all') { USAGE.key = 'all'; USAGE.days = 0; return; }
  const n = rawDays ? Number(rawDays) : Number(window.__usageDays || 7);
  if (isFinite(n) && n > 0) {
    USAGE.days = Math.min(3650, Math.round(n));
    const hit = USAGE_RANGES.find(r => !r.hours && r.days === USAGE.days);
    USAGE.key = hit ? hit.key : 'd' + USAGE.days;
  }
})();
function fmtTokens(n) {
  n = Number(n || 0);
  const units = [[1e9, 'B'], [1e6, 'M'], [1e3, 'k']];
  for (const [div, unit] of units) {
    if (Math.abs(n) >= div) return (n / div).toFixed(2) + unit;
  }
  return String(Math.round(n));
}
function fmtDT(iso) {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (!isFinite(t)) return String(iso).slice(0, 16);
  const d = new Date(t);
  const p = x => String(x).padStart(2, '0');
  return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
/* 额度条：剩余% 为主 + 紧凑倒计时（填充=剩余，绿≥50 黄≥20 红<20） */
function quotaUsedBar(b) {
  if (b.disabled) {
    return '<div class="ubar" title="' + esc(b.disabled_reason || '') + '">' +
      '<div class="uhead"><span class="uname">' + esc(b.label || b.short || b.id) + '</span>' +
      '<span class="uval t-amber">已停用</span>' +
      '<span class="ureset">' + esc(shortDisabled(b.disabled_reason)) + '</span></div>' +
      '<div class="utrack"><i class="c-amber" style="width:0%"></i></div></div>';
  }
  const remain = (b.remaining_pct === undefined) ? null : b.remaining_pct;
  const used = (b.used_pct === undefined) ? null : b.used_pct;
  const v = qParts(remain, used);
  const cd = b.reset_in || resetCompact(b.reset);
  const soon = cd === '即将重置';
  const title = (remain === null ? '额度未知'
      : '剩余 ' + remain.toFixed(1) + '% · 已用 ' + (used === null ? 100 - remain : used).toFixed(1) + '%') +
      (b.window_minutes ? ' · 窗口 ' + (b.window_minutes >= 10080 ? '每周' : b.window_minutes / 60 + ' 小时') : '') +
      (b.reset ? ' · ' + new Date(Date.parse(b.reset)).toLocaleString() : '');
  return '<div class="ubar" title="' + esc(title) + '">' +
    '<div class="uhead"><span class="uname">' + esc(b.label || b.short || b.id) + '</span>' +
    '<span class="uval t-' + v.cls + '">' + esc(v.text) + '</span>' +
    (b.burn_text ? '<span class="uburn" title="按最近几小时的消耗速度估算">≈' +
      esc(b.burn_text) + '后耗尽</span>' : '') +
    (cd ? '<span class="ureset' + (soon ? ' soon' : '') + '">' + esc(cd) + '后重置</span>' : '') + '</div>' +
    '<div class="utrack"><i class="c-' + v.cls + '" style="width:' + Math.max(0, Math.min(100, v.fill)) + '%"></i></div>' +
    '</div>';
}
function familyBlocksUsed(buckets) {
  const groups = [];
  const order = ['Gemini', 'Claude/GPT'];
  (buckets || []).forEach(b => {
    const fam = b.family || b.group || '其他';
    let g = groups.find(x => x.name === fam);
    if (!g) { g = { name: fam, items: [] }; groups.push(g); }
    g.items.push(b);
  });
  groups.sort((a, b) => {
    const ia = order.indexOf(a.name), ib = order.indexOf(b.name);
    return (ia < 0 ? 9 : ia) - (ib < 0 ? 9 : ib);
  });
  return groups.map(g => {
    const models = (g.items[0] && g.items[0].models) || [];
    const gdesc = (g.items[0] && g.items[0].group_description) || '';
    const sub = models.length ? models.join(', ') : (gdesc ? shortGroupNote(gdesc) : '');
    // Ultra：没有 5h 桶时不渲染空的 5 小时行
    return '<div class="fam"><div class="fl"><span class="dotm ' +
      (g.name === 'Gemini' ? 'emerald' : g.name === 'Claude/GPT' ? 'cyan' : 'rose') + '"></span>' +
      esc(g.name) + (sub ? '<span class="fmodels">' + esc(sub) + '</span>' : '') + '</div>' +
      g.items.map(b => quotaUsedBar(b)).join('') + '</div>';
  }).join('');
}
function burnSoon(a) {
  const list = ((a && a.quota_flat) || []).filter(b => b.burn_eta && b.burn_short);
  if (!list.length) return '';
  list.sort((x, y) => x.burn_eta - y.burn_eta);
  return list[0].burn_short;
}
function useBestAccount(btn) {
  const rec = STATE.data && STATE.data.recommend && STATE.data.recommend.overall;
  if (!rec) { toast('没有可用账号'); return; }
  toast('智能选号：' + rec.email + '（综合余量 ' + rec.score + '%）');
  switchTo(rec.id, btn);
}
function setUsageRange(key) {
  const r = USAGE_RANGES.find(x => x.key === key);
  if (!r) return;
  USAGE.key = r.key;
  USAGE.days = r.days;
  USAGE.hours = r.hours || 0;
  USAGE.start = ''; USAGE.end = '';
  loadUsage();
}
async function loadUsage(opts) {
  opts = opts || {};
  const pageEl = $('#page-usage');
  if (pageEl && !USAGE.data) pageEl.innerHTML = '<div class="card empty">正在加载用量统计…</div>';
  if (opts.reloadHeat) {
    USAGE.heat = null; USAGE.heatError = ''; USAGE.heatLoading = false; USAGE.heatSeq++;
  }
  let query;
  if (USAGE.start && USAGE.end) {
    query = 'start=' + encodeURIComponent(USAGE.start) + '&end=' + encodeURIComponent(USAGE.end);
  } else {
    query = USAGE.hours ? 'hours=' + USAGE.hours : 'days=' + (USAGE.days === 0 ? 'all' : USAGE.days);
  }
  try {
    USAGE.data = await api('/api/usage?' + query);
  } catch (e) {
    if (pageEl) pageEl.innerHTML = '<div class="card empty">加载失败：' + esc(e.message) +
      ' <button onclick="loadUsage()">重试</button></div>';
    return;
  }
  renderUsage();
  if (!USAGE.heat && !USAGE.heatLoading) loadUsageHeat();
}
function refreshUsage() {
  USAGE.daySeq++;
  USAGE.dayDate = '';
  USAGE.dayDetail = null;
  USAGE.dayLoading = false;
  USAGE.dayError = '';
  loadUsage({ reloadHeat: true });
}
function renderUsage() {
  const d = USAGE.data;
  if (!d) return;
  const customPriceCount = Number(d.custom_price_count || 0);
  const ev = d.events || {};
  const t = d.totals || {};
  const tk = d.tokens || {};
  const tt = tk.totals || {};
  const hoursMode = !!tk.hours;
  const tdays = tk.days_data || {};
  const labels = tk.day_labels || [];
  const todayKey = labels.length ? labels[labels.length - 1] : '';
  const today = hoursMode
    ? (tk.today || { in: 0, cached: 0, out: 0, thoughts: 0, cost: 0 })
    : (tdays[todayKey] || {});
  const rangeActive = !hoursMode && !!(USAGE.start && USAGE.end && USAGE.key === 'range');
  const rangeName = UI_LANG === 'en'
    ? (hoursMode ? 'Last 24 hours'
      : (rangeActive ? USAGE.start + ' to ' + USAGE.end
        : (tk.all ? 'All time' : (USAGE.days === 1 ? 'Today' : 'Last ' + USAGE.days + ' days'))))
    : (hoursMode ? '近 24 小时'
      : (rangeActive ? USAGE.start + ' 至 ' + USAGE.end
        : (tk.all ? '全部' : (USAGE.days === 1 ? '今日' : '近 ' + USAGE.days + ' 天'))));

  // ---- 趋势桶：31 天以上按月聚合，保留每日活跃点阵
  const monthlyChart = !hoursMode && labels.length > 30;
  const xlab = k => hoursMode ? String(k).slice(0, 2) : String(k).slice(-2);
  const chartRows = [];
  if (monthlyChart) {
    const byMonth = new Map();
    labels.forEach(k => {
      const v = tdays[k] || {};
      const key = k.slice(0, 7);
      let row = byMonth.get(key);
      if (!row) {
        row = { key, label: key.slice(5) + '月', in: 0, cached: 0, out: 0,
                thoughts: 0, cost: 0, models: {} };
        byMonth.set(key, row);
      }
      row.in += v.in || 0;
      row.cached += v.cached || 0;
      row.out += v.out || 0;
      row.thoughts += v.thoughts || 0;
      row.cost += v.cost || 0;
      Object.entries(v.models || {}).forEach(([model, mu]) => {
        const target = row.models[model] || (row.models[model] = { in: 0, cached: 0, out: 0, thoughts: 0 });
        target.in += mu.in || 0;
        target.cached += mu.cached || 0;
        target.out += mu.out || 0;
        target.thoughts += mu.thoughts || 0;
      });
    });
    chartRows.push(...byMonth.values());
  } else {
    labels.forEach(k => {
      const v = tdays[k] || {};
      chartRows.push({ key: k, label: xlab(k), in: v.in || 0, cached: v.cached || 0,
                       out: v.out || 0, thoughts: v.thoughts || 0, cost: v.cost || 0,
                       models: v.models || {} });
    });
  }
  const dayTotals = chartRows.map(v => (v.in || 0) + (v.cached || 0) + (v.out || 0) + (v.thoughts || 0));
  const maxDayTok = Math.max.apply(null, dayTotals.concat([1]));
  const chartClass = monthlyChart ? 'chart-scroll monthly-chart' : 'chart-scroll';
  // 横轴标签抽稀：最多约 12 个刻度，避免 30 天时日期挤在一起或被裁切。
  const tickEvery = Math.max(1, Math.ceil(chartRows.length / 12));
  const showTick = i => chartRows.length <= 14 || i === 0 || i === chartRows.length - 1 || i % tickEvery === 0;
  const tokBars = chartRows.map((v, i) => {
    const tot = dayTotals[i] || 0;
    const H = 92;
    const h = tot ? Math.max(3, Math.round(tot / maxDayTok * H)) : 0;
    const seg = (val, cls) => tot ? '<i class="' + cls + '" style="height:' +
      Math.max(1, Math.round(val / tot * h)) + 'px"></i>' : '';
    return '<div class="col" title="' + v.key + '：' + fmtTokens(tot) + ' token">' +
      '<div class="stack">' + seg(v.in, 'seg-in') + seg(v.cached, 'seg-cache') +
      seg((v.out || 0) + (v.thoughts || 0), 'seg-out') + '</div>' +
      '<b>' + (showTick(i) ? esc(v.label) : '&nbsp;') + '</b></div>';
  }).join('');

  // ---- 24 小时分布：柱状图（高度表示用量，不再用颜色深浅）
  const hours = tk.hour_totals || new Array(24).fill(0);
  const maxHour = Math.max.apply(null, hours.concat([0]));
  const hourTotal = hours.reduce((a, b) => a + (b || 0), 0);
  const HOUR_LABELS = [0, 6, 12, 18, 23];
  const hourBars = hours.map((v, i) => {
    const h = maxHour ? Math.max(v ? 2 : 0, Math.round((v || 0) / maxHour * 88)) : 0;
    return '<div class="hb" title="' + i + ' 点：' + fmtTokens(v) + ' token">' +
      '<i style="height:' + h + 'px"></i><b>' + (HOUR_LABELS.includes(i) ? i + ' 时' : '') + '</b></div>';
  }).join('');

  // ---- 模型明细
  const modelRows = (tk.models || []).slice(0, 12).map(m => {
    const totIn = (m.in || 0) + (m.cached || 0);
    const hit = totIn ? (m.cached / totIn * 100) : 0;
    return '<tr><td title="' + esc(m.model || '') + '">' +
      esc((tk.model_labels || {})[m.model] || m.model || 'unknown') + '</td>' +
      '<td class="mono">' + (m.runs || 0) + '</td>' +
      '<td class="mono">' + fmtTokens(m.in) + '</td>' +
      '<td class="mono">' + fmtTokens(m.cached) + '</td>' +
      '<td class="mono">' + fmtTokens(m.out) + '</td>' +
      '<td class="mono">' + fmtTokens(m.thoughts) + '</td>' +
      '<td class="mono ' + (hit >= 80 ? 't-emerald' : hit >= 50 ? 't-amber' : 't-rose') + '">' +
        hit.toFixed(0) + '%</td>' +
      '<td class="mono t-cyan">$' + (m.cost || 0).toFixed(2) + '</td></tr>';
  }).join('');

  const perfRows = (ev.performance || []).slice(0, 12).map(p =>
    '<tr><td title="' + esc(p.model) + '">' + esc((tk.model_labels || {})[p.model] || p.model) + '</td>' +
    '<td class="mono">' + (p.samples || 0) + '</td>' +
    '<td class="mono">' + (p.p50_tps == null ? '—' : Math.round(p.p50_tps)) + '</td>' +
    '<td class="mono">' + (p.p95_tps == null ? '—' : Math.round(p.p95_tps)) + '</td>' +
    '<td class="mono">' + (p.p50_seconds == null ? '—' : p.p50_seconds.toFixed(1) + 's') + '</td></tr>').join('');

  // ---- 项目排行
  const projList = tk.projects || [];
  const projTotal = projList.reduce((a, p) => a + (p.tokens || 0), 0) || 1;
  const projRows = projList.slice(0, 10).map(p =>
    '<tr><td title="' + esc(p.path || '') + '">' + esc(p.name || '—') + '</td>' +
    '<td class="mono">' + (p.runs || 0) + '</td>' +
    '<td class="mono">' + fmtTokens(p.tokens) + '</td>' +
    '<td class="mono">' + ((p.tokens || 0) / projTotal * 100).toFixed(1) + '%</td>' +
    '<td class="mono t-cyan">$' + (p.cost || 0).toFixed(2) + '</td></tr>').join('');

  // ---- 成本趋势（与 token 趋势同桶）
  const costVals = chartRows.map(v => v.cost || 0);
  const maxCost = Math.max.apply(null, costVals.concat([1]));
  const showCostLabel = chartRows.length <= 14;
  const costBars = chartRows.map((v, i) => {
    const value = costVals[i] || 0;
    return '<div class="col" title="' + v.key + '：$' + value.toFixed(2) + '">' +
      '<b class="cv">' + (showCostLabel ? (value >= 100 ? '$' + Math.round(value) : value >= 1 ? '$' + value.toFixed(0) : '') : '') + '</b>' +
      '<i style="height:' + Math.max(2, Math.round(value / maxCost * 74)) + 'px"></i>' +
      '<b>' + (showTick(i) ? esc(v.label) : '&nbsp;') + '</b></div>';
  }).join('');

  // ---- 逐请求明细（用量页「明细」用）
  const evRowArr = (ev.rows || []).map(r =>
    '<tr><td class="mono">' + esc(r.time) + '</td>' +
    '<td title="' + esc(r.model || '') + '">' + esc(r.model_label || r.model || '') + '</td>' +
    '<td class="mono t-cyan">$' + (r.cost || 0).toFixed(4) + '</td>' +
    '<td class="mono">' + (r.input || 0).toLocaleString() + '</td>' +
    '<td class="mono">' + (r.output || 0).toLocaleString() + '</td>' +
    '<td class="mono">' + fmtTokens(r.cached) + '</td>' +
    '<td class="mono muted">—</td>' +
    '<td class="mono ' + ((r.hit_rate || 0) >= 90 ? 't-emerald' : (r.hit_rate || 0) >= 60 ? 't-amber' : 't-rose') + '">' +
      (r.hit_rate === null || r.hit_rate === undefined ? '—' : r.hit_rate.toFixed(1) + '%') + '</td>' +
    '<td class="mono">' + (r.speed ? '≈' + r.speed + ' tok/s' : '—') + '</td>' +
    '<td class="mono">' + (r.gap ? '≈' + r.gap + 's' : '—') + '</td>' +
    '<td class="mono">' + (r.dur ? '≈' + r.dur + 's' : '—') + '</td></tr>');
  const evRows = evRowArr.slice(0, 30).join('');

  // ---- 额度（tokdash 显示模型：已用% + 剩余 + 重置）
  const maxUsed = a => Math.max.apply(null, (a.buckets || [])
    .map(b => b.used_pct === null || b.used_pct === undefined ? -1 : b.used_pct).concat([-1]));
  let quotaAccs = (d.accounts || []).filter(a => (a.buckets || []).length);
  quotaAccs.sort((x, y) => maxUsed(y) - maxUsed(x));
  const withUsage = quotaAccs.filter(a => maxUsed(a) >= 1);
  const shownAccs = USAGE.allQuota ? quotaAccs : (withUsage.length ? withUsage : quotaAccs);
  const hiddenCount = quotaAccs.length - shownAccs.length;
  const quotaAccounts = shownAccs.map(a =>
    '<div class="qacct"><div class="qacct-h"><span class="em">' + esc(a.email) + '</span>' +
    '<span class="tag ' + (a.quota_error ? 'bad' : 'info') + '">' + esc(a.plan || '未知套餐') + '</span></div>' +
    familyBlocksUsed(a.buckets) + '</div>').join('');

  // ---- 账号调用表
  const callRows = (d.accounts || []).map(a => {
    const hm = a.history || {};
    const pick = ['gemini-5h', 'gemini-weekly', '3p-5h', '3p-weekly'].filter(id => hm[id] && hm[id].length > 1)[0];
    const points = pick ? hm[pick] : null;
    return '<tr><td class="wraptd"><div style="font-weight:600">' + esc(a.email) + '</div>' +
      '<div class="muted" style="font-size:11px">' + esc(a.plan || '') + '</div></td>' +
      '<td class="mono">' + a.today + '</td><td class="mono">' + a.window + '</td>' +
      '<td class="mono">' + a.sessions + '</td>' +
      '<td class="muted">' + esc(a.last_call_text) + '</td>' +
      '<td style="min-width:140px">' + sparkline(points, 128, 28) + '</td></tr>';
  }).join('');

  const hitRate = tk.cache_hit_rate;
  // ---- 模型生态占比（Top 5）
  const mlabels = tk.model_labels || {};
  const allModels = tk.models || [];
  const allTok = allModels.reduce((x, m) => x + (m.in || 0) + (m.cached || 0) + (m.out || 0) + (m.thoughts || 0), 0);
  const modelShare = allModels.slice(0, 5).map(m => {
    const tok = (m.in || 0) + (m.cached || 0) + (m.out || 0) + (m.thoughts || 0);
    const p = allTok ? tok / allTok * 100 : 0;
    return '<div class="mrow"><span class="mnm" title="' + esc(m.model || '') + '">' +
      esc(mlabels[m.model] || m.model || 'unknown') + '</span>' +
      '<span class="mtr"><i style="width:' + p.toFixed(1) + '%"></i></span>' +
      '<b>' + p.toFixed(1) + '%</b><span class="mcost">$' + (m.cost || 0).toFixed(2) + '</span></div>';
  }).join('') || '<div class="empty">暂无模型数据</div>';
  // ---- 分模型吞吐（Top 3，与趋势桶同粒度）
  const top3 = allModels.slice(0, 3).map(m => m.model);
  const segCls = ['seg-in', 'seg-cache', 'seg-out'];
  const modelStack = chartRows.length <= 31 ? chartRows.map((row, i) => {
    const dm = row.models || {};
    const vals = top3.map(mm => {
      const v = dm[mm] || {};
      return (v.in || 0) + (v.cached || 0) + (v.out || 0) + (v.thoughts || 0);
    });
    const tot = vals.reduce((x, y) => x + y, 0);
    const h = tot ? Math.max(3, Math.round(tot / maxDayTok * 92)) : 0;
    return '<div class="col" title="' + row.key + '：' + fmtTokens(tot) + ' token"><div class="stack">' +
      vals.map((v, i) => v ? '<i class="' + segCls[i] + '" style="height:' +
        Math.max(1, Math.round(v / tot * h)) + 'px"></i>' : '').join('') +
      '</div><b>' + (showTick(i) ? esc(row.label) : '&nbsp;') + '</b></div>';
  }).join('') : '';
  const modelLegend = top3.map((mm, i) =>
    '<span class="lg"><i class="' + segCls[i] + '"></i>' + esc(mlabels[mm] || mm) + '</span>').join('');
  const todayOnly = USAGE.days === 1 && !hoursMode && !rangeActive;
  const shareCard = '<div class="card"><h2>模型生态占比 <span class="sub">Top 5 · 按 token</span></h2>' +
    modelShare +
    '<div class="legend-row"><span class="muted">合计 $' + (tt.cost || 0).toFixed(2) +
    ' · 缓存节省 $' + (tt.saved || 0).toFixed(2) + '</span></div></div>';
  const thrCard = '<div class="card"><h2>分模型 Token 吞吐 <span class="sub">Top 3 · ' +
    (monthlyChart ? '按月' : hoursMode ? '按小时' : '按天') + '</span></h2>' +
    (modelStack
      ? '<div class="' + chartClass + '"><div class="tokbars">' + modelStack + '</div></div><div class="legend-row">' + modelLegend + '</div>'
      : '<div class="empty">当前区间过长（' + labels.length + ' 天），切到近 7 / 30 天查看</div>') +
    '</div>';
  const usageStat = (iconName, tone, val, label, sub, subOk) =>
    '<div class="am-stat usage-stat">' +
      '<div class="am-stat-label">' + label + '</div>' +
      '<div class="am-stat-val">' + val + '</div>' +
      (sub ? '<div class="am-stat-sub ' + (subOk ? 'ok' : '') + '">' + sub + '</div>' : '') +
    '</div>';
  const tabBar = '<div class="seg" style="margin:0 0 14px">' +
    [['overview', '概览'], ['detail', '明细']].map(p =>
      '<button class="seg-btn' + (USAGE_TAB === p[0] ? ' on' : '') +
      '" onclick="setUsageTab(\'' + p[0] + '\')">' + p[1] + '</button>').join('') + '</div>';
  const rangeSeg = USAGE_RANGES.map(r =>
    '<button class="seg-btn' + (USAGE.key === r.key ? ' on' : '') + '" onclick="setUsageRange(\'' + r.key + '\')">' +
    r.label + '</button>').join('');
  $('#page-usage').innerHTML =
    '<div class="am-dash-head">' +
      '<div><h1 class="am-page-title">用量统计</h1>' +
      '<div class="am-page-sub">' + (customPriceCount
        ? L('来自 agy 会话库 gen_metadata · 成本按自定义定价估算（' + customPriceCount + ' 条覆盖），不是官方账单',
            'From agy conversation gen_metadata · costs use custom pricing (' + customPriceCount + ' overrides), not an official bill')
        : L('来自 agy 会话库 gen_metadata · 成本按公开 API 单价估算，订阅账号实际不按 token 计费',
            'From agy conversation gen_metadata · costs are estimated at public API prices; subscription usage is not billed per token')) +
      '</div></div>' +
      '<div class="am-head-actions"><span class="seg">' + rangeSeg + '</span>' +
      (rangeActive ? '<span class="hm-active">' + L('筛选 ', 'Filter ') + esc(USAGE.start) + ' ~ ' + esc(USAGE.end) +
        '<button onclick="clearUsageRange()">' + L('清除', 'Clear') + '</button></span>' : '') +
      '<button class="am-btn-ghost" onclick="openPricingModal()">' +
        L('定价', 'Pricing') + (customPriceCount ? ' · ' + customPriceCount : '') + '</button>' +
      '<button class="am-btn-ghost" onclick="openUsageExport(\'usage\')">' + L('导出', 'Export') + '</button>' +
      '<button class="am-btn-primary" onclick="refreshUsage()">刷新</button></div>' +
    '</div>' +
    tabBar +
    '<div class="am-stat-row cols-4">' +
      usageStat('terminal', 'amber', '$' + (tt.cost || 0).toFixed(2), '估算成本',
        (todayOnly ? '今日 $' + (today.cost || 0).toFixed(2) + ' · ' : '') +
        '按 API 单价 · 缓存节省 $' + (tt.saved || 0).toFixed(2), true) +
      usageStat('activity', 'blue', (tt.runs || 0).toLocaleString(), '生成次数',
        '会话库逐次生成统计') +
      usageStat('gauge', 'cyan', fmtTokens(todayOnly
          ? (today.in || 0) + (today.cached || 0) + (today.out || 0) + (today.thoughts || 0)
          : tk.total_tokens),
        todayOnly ? '今日 Token' : (UI_LANG === 'en' ? (tk.all ? 'All-time Tokens' : rangeName + ' Tokens') : (tk.all ? '全部' : rangeName) + ' Token'),
        (UI_LANG === 'en' ? 'Input ' : '输入 ') + fmtTokens(todayOnly ? today.in : tt.in) +
        (UI_LANG === 'en' ? ' · Cached ' : ' · 缓存 ') + fmtTokens(todayOnly ? today.cached : tt.cached) +
        (UI_LANG === 'en' ? ' · Output ' : ' · 输出 ') + fmtTokens(todayOnly ? today.out : tt.out)) +
      usageStat('sparkles', (hitRate && hitRate >= 80) ? 'green' : 'amber',
        hitRate === null || hitRate === undefined ? '—' : hitRate.toFixed(1) + '%',
        '缓存命中率', '缓存读 ' + fmtTokens(tt.cached) + ' / 输入 ' + fmtTokens(tt.in), hitRate >= 80) +
    '</div>' +
    (USAGE_TAB === 'overview' ? (
    (todayOnly ? '' : '<div class="grid two" style="margin-top:14px">' +
      '<div class="card"><h2>' + (monthlyChart ? '按月 token' : hoursMode ? '按小时 token' : '按日 token') + ' <span class="sub">' +
        (rangeActive
          ? (UI_LANG === 'en' ? rangeName + ' · ' + labels.length + ' days' : rangeName + ' · ' + labels.length + ' 天')
          : (UI_LANG === 'en'
            ? (hoursMode ? 'Last 24 hours · ' + labels.length + ' hours' : (tk.all ? 'All ' + labels.length + ' days' : 'Last ' + (tk.days || USAGE.days) + ' days'))
            : (hoursMode ? '近 24 小时 · ' + labels.length + ' 个小时' : (tk.all ? '全部 ' + labels.length + ' 天' : '近 ' + (tk.days || USAGE.days) + ' 天')))) + '</span></h2>' +
        '<div class="chart-shell"><div class="chart-y"><span>' + fmtTokens(maxDayTok) + '</span><span>' + fmtTokens(maxDayTok / 2) + '</span><span>0</span></div>' +
        '<div class="chart-plot"><div class="chart-grid"><i></i><i></i><i></i></div>' +
        '<div class="' + chartClass + '"><div class="tokbars">' + (tokBars || '<div class="empty">暂无数据</div>') + '</div></div></div></div>' +
        '<div class="legend-row"><span class="lg"><i class="seg-in"></i>输入</span>' +
        '<span class="lg"><i class="seg-cache"></i>缓存读</span>' +
        '<span class="lg"><i class="seg-out"></i>输出+思考</span>' +
        '<span class="muted" style="margin-left:auto">峰值 ' + fmtTokens(maxDayTok) + '</span></div></div>' +
      '<div class="card"><h2>成本 · ' + (monthlyChart ? '按月' : hoursMode ? '按小时' : '按天') + ' <span class="sub">按公开 API 价估算</span></h2>' +
        '<div class="chart-shell"><div class="chart-y"><span>$' + maxCost.toFixed(maxCost >= 10 ? 0 : 2) + '</span><span>$' + (maxCost / 2).toFixed(maxCost >= 10 ? 0 : 2) + '</span><span>$0</span></div>' +
        '<div class="chart-plot"><div class="chart-grid"><i></i><i></i><i></i></div>' +
        '<div class="' + chartClass + '"><div class="bars">' + (costBars || '<div class="empty">暂无数据</div>') + '</div></div></div></div>' +
        '<div class="legend-row"><span class="muted">峰值 $' + maxCost.toFixed(2) + '</span>' +
        '<span class="muted" style="margin-left:auto">' +
        (rangeActive
          ? (UI_LANG === 'en' ? rangeName + ' total $' : rangeName + ' 合计 $')
          : (UI_LANG === 'en'
            ? (tk.all ? 'All-time total $' : (hoursMode ? '24h total $' : USAGE.days + 'd total $'))
            : (tk.all ? '全部' : (hoursMode ? '24 小时' : USAGE.days + ' 天')) + '合计 $')) +
        costVals.reduce((a, b) => a + b, 0).toFixed(2) + '</span></div></div>') +
    '</div>' +
    (hoursMode ? '' : '<div class="grid" style="margin-top:14px"><div class="card">' +
      '<h2>24 小时分布 <span class="sub">全部模型 · ' + esc(hoursMode ? '近 24 小时' : rangeName) + '</span></h2>' +
      (hourTotal ? '<div class="chart-shell"><div class="chart-y"><span>' + fmtTokens(maxHour) + '</span><span>' + fmtTokens(maxHour / 2) + '</span><span>0</span></div>' +
        '<div class="chart-plot"><div class="chart-grid"><i></i><i></i><i></i></div>' +
        '<div class="hourbars">' + hourBars + '</div></div></div>' : '<div class="empty">暂无小时数据</div>') +
      '<div class="legend-row"><span class="muted">峰值 ' + fmtTokens(maxHour) + ' token</span>' +
        '<span class="muted" style="margin-left:auto">合计 ' + fmtTokens(hourTotal) + ' token</span></div>' +
      '<div class="notice">' + esc(tk.note || '') + '</div></div></div>') +
    '<div class="' + (todayOnly ? 'grid' : 'grid two') + '" style="margin-top:14px">' +
      shareCard + (todayOnly ? '' : thrCard) +
    '</div>' +
    '<div id="usageHeatSlot">' + heatCardHtml() + '</div>'
    ) : '') +
    (USAGE_TAB === 'detail' ? (
    '<div class="card" style="margin-top:14px;padding:4px 0 0">' +
      '<div class="cardhead"><h2 style="margin:12px 14px 6px">模型明细 <span class="sub">真实 token 计数</span></h2></div>' +
      '<div class="table-wrap"><table><thead><tr><th>模型</th><th>生成</th><th>输入</th><th>缓存读</th><th>输出</th><th>思考</th><th>命中</th><th>估算</th></tr></thead>' +
      '<tbody>' + (modelRows || '<tr><td colspan="8" class="empty">暂无 token 记录</td></tr>') + '</tbody></table></div></div>' +
    '<div class="card" style="margin-top:14px;padding:4px 0 0">' +
      '<div class="cardhead"><h2 style="margin:12px 14px 6px">模型性能 <span class="sub">最近最多 200 条样本 · 估算</span></h2></div>' +
      '<div class="table-wrap"><table><thead><tr><th>模型</th><th>样本</th><th>p50 tok/s</th><th>p95 tok/s</th><th>p50 耗时</th></tr></thead>' +
      '<tbody>' + (perfRows || '<tr><td colspan="5" class="empty">暂无性能样本</td></tr>') + '</tbody></table></div></div>' +
    (projRows ? '<div class="card" style="margin-top:14px;padding:4px 0 0">' +
      '<div class="cardhead"><h2 style="margin:12px 14px 6px">项目排行 <span class="sub">按工作区聚合</span></h2></div>' +
      '<div class="table-wrap"><table><thead><tr><th>项目</th><th>生成</th><th>Token</th><th>占比</th><th>估算</th></tr></thead>' +
      '<tbody>' + projRows + '</tbody></table></div></div>' : '') +
    '<div class="card" style="margin-top:14px"><div class="notice">'
      + '逐条调用与失败排查在 <a href="#/requests" style="color:var(--cyan)">请求日志</a>；'
      + '每个账号的额度在 <a href="#/accounts" style="color:var(--cyan)">账号</a>。</div></div>'
    ) : '');
}

/* ---- 用量 / 请求日志导出（CSV / XLSX，v1.7.2） ---- */
function usageExportCurrentLabel(source) {
  if (source === 'requests') {
    const bits = [REQ.days === 0 ? L('全部时间', 'all time')
      : L('近 ' + REQ.days + ' 天', 'last ' + REQ.days + ' days')];
    if (REQ.model) bits.push(L('模型', 'model') + ': ' + REQ.model);
    if (REQ.status) bits.push(L('状态码', 'status') + ': ' + REQ.status);
    if (REQ.account) bits.push(L('账号', 'account') + ': ' + REQ.account);
    return bits.join(' · ');
  }
  if (USAGE.start && USAGE.end) {
    return L(USAGE.start + ' 至 ' + USAGE.end, USAGE.start + ' to ' + USAGE.end);
  }
  if (USAGE.hours) return L('近 ' + USAGE.hours + ' 小时', 'last ' + USAGE.hours + ' hours');
  if (USAGE.days === 0) return L('全部历史', 'all history');
  if (USAGE.days === 1) return L('今日', 'Today');
  return L('近 ' + USAGE.days + ' 天', 'last ' + USAGE.days + ' days');
}
function usageExportParams(source, scope, format) {
  const p = new URLSearchParams();
  p.set('format', format);
  p.set('lang', UI_LANG === 'en' ? 'en' : 'zh');
  if (scope === 'all') {
    p.set('scope', 'all');
    return p;
  }
  if (source === 'requests') {
    p.set('days', String(REQ.days));
    if (REQ.model) p.set('model', REQ.model);
    if (REQ.status) p.set('status', String(REQ.status));
    if (REQ.account) p.set('account', REQ.account);
  } else if (USAGE.start && USAGE.end) {
    p.set('start', USAGE.start);
    p.set('end', USAGE.end);
  } else {
    p.set('days', USAGE.days === 0 ? 'all' : String(USAGE.days));
    if (USAGE.hours) p.set('hours', String(USAGE.hours));
  }
  return p;
}
function openUsageExport(source) {
  source = source === 'requests' ? 'requests' : 'usage';
  const curAll = source === 'requests'
    ? (REQ.days === 0 && !REQ.model && !REQ.status && !REQ.account)
    : (USAGE.days === 0 && !USAGE.hours);
  const defaultFmt = source === 'requests' ? 'csv' : 'xlsx';
  const opt = (name, val, checked, title, sub) =>
    '<label class="ux-opt"><input type="radio" name="' + name + '" value="' + val + '"' +
    (checked ? ' checked' : '') + '><span><b>' + title + '</b><small>' + sub + '</small></span></label>';
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('导出用量数据', 'Export usage data') + '</h3>' +
    '<div class="ux-label">' + L('格式', 'Format') + '</div>' +
    opt('uxFormat', 'xlsx', defaultFmt === 'xlsx', 'Excel (.xlsx)',
      L('含总览、请求日志、供应商、模型、每日统计', 'Overview, request log, providers, models, daily stats')) +
    opt('uxFormat', 'csv', defaultFmt === 'csv', 'CSV (.csv)',
      L('仅请求日志（UTF-8，Excel 可直接打开）', 'Request log only (UTF-8, opens in Excel)')) +
    '<div class="ux-label" style="margin-top:12px">' + L('范围', 'Range') + '</div>' +
    (curAll ? '' : opt('uxScope', 'current', true, L('当前筛选', 'Current filter'),
      esc(usageExportCurrentLabel(source)))) +
    opt('uxScope', 'all', curAll, L('全部历史', 'All history'),
      L('忽略时间、模型、状态码与账号筛选', 'Ignore time, model, status, and account filters')) +
    '<div class="notice" style="margin-top:12px">' +
      L('导出只在本机生成并直接下载，不含登录凭据、提示词或对话正文；成本按价目表（内置或自定义）估算，不是官方账单。',
        'Generated locally and downloaded directly; no credentials, prompts, or conversation content; costs use the built-in or custom price table and are not an official bill.') +
    '</div>' +
    '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">' +
      '<button class="am-btn-ghost" onclick="closeModal()">' + L('取消', 'Cancel') + '</button>' +
      '<button class="am-btn-primary" onclick="runUsageExport(\'' + source + '\',this)">' +
        L('导出', 'Export') + '</button>' +
    '</div>');
}
async function runUsageExport(source, btn) {
  const fmtEl = document.querySelector('input[name="uxFormat"]:checked');
  const scopeEl = document.querySelector('input[name="uxScope"]:checked');
  const format = fmtEl ? fmtEl.value : (source === 'requests' ? 'csv' : 'xlsx');
  const scope = scopeEl ? scopeEl.value : 'all';
  const old = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = L('正在生成…', 'Generating…'); }
  try {
    const out = await apiBlob('/api/usage/export?' +
      usageExportParams(source, scope, format).toString());
    const url = URL.createObjectURL(out.blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = out.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    closeModal();
    toast(L('已导出：', 'Exported: ') + out.filename);
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = old; }
    toast(L('导出失败：', 'Export failed: ') + e.message, true);
  }
}

/* ---- 全年用量热力图与单日详情（v1.7.3） ---- */
function usageRangeActive() {
  return !!(USAGE.start && USAGE.end && USAGE.key === 'range');
}
function heatLevel(tokens, maxTokens) {
  if (!tokens) return 0;
  const maxLg = Math.log10(1 + Math.max(1, maxTokens));
  if (!maxLg) return 1;
  return Math.min(4, Math.max(1, Math.ceil(Math.log10(1 + tokens) / maxLg * 4)));
}
function heatMonthLabel(date, en) {
  const m = parseInt(String(date || '').slice(5, 7), 10) || 0;
  if (en) {
    return ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][m - 1] || ('M' + m);
  }
  return m + '月';
}
async function loadUsageHeat() {
  if (USAGE.heatLoading) return;
  if (USAGE.heat) { paintHeatmap(); return; }
  USAGE.heatLoading = true;
  USAGE.heatError = '';
  paintHeatmap();
  const seq = ++USAGE.heatSeq;
  try {
    const data = await api('/api/usage/heatmap');
    if (seq !== USAGE.heatSeq) return;
    USAGE.heat = data;
  } catch (e) {
    if (seq !== USAGE.heatSeq) return;
    USAGE.heatError = e.message || String(e);
  } finally {
    if (seq === USAGE.heatSeq) {
      USAGE.heatLoading = false;
      paintHeatmap();
    }
  }
}
function paintHeatmap() {
  const slot = $('#usageHeatSlot');
  if (slot) slot.innerHTML = heatCardHtml();
}
function heatOpenDay(date) {
  USAGE.dayDate = date;
  USAGE.dayLoading = true;
  USAGE.dayError = '';
  USAGE.dayDetail = null;
  const seq = ++USAGE.daySeq;
  paintHeatmap();
  api('/api/usage/day?date=' + encodeURIComponent(date)).then(function (d) {
    if (seq !== USAGE.daySeq) return;
    USAGE.dayDetail = d;
    USAGE.dayLoading = false;
    paintHeatmap();
  }).catch(function (e) {
    if (seq !== USAGE.daySeq) return;
    USAGE.dayError = e.message || String(e);
    USAGE.dayLoading = false;
    paintHeatmap();
  });
}
function heatCloseDetail() {
  USAGE.daySeq++;
  USAGE.dayDate = '';
  USAGE.dayDetail = null;
  USAGE.dayLoading = false;
  USAGE.dayError = '';
  paintHeatmap();
}
function heatDayClick(date, ev) {
  if (ev && ev.shiftKey && USAGE.heatAnchor) {
    const a = USAGE.heatAnchor, b = date;
    if (USAGE.key !== 'range') USAGE.lastRange = { key: USAGE.key, days: USAGE.days, hours: USAGE.hours };
    USAGE.start = a < b ? a : b;
    USAGE.end = a < b ? b : a;
    USAGE.key = 'range';
    USAGE.hours = 0;
    loadUsage();
  } else {
    USAGE.heatAnchor = date;
  }
  heatOpenDay(date);
}
function clearUsageRange() {
  USAGE.start = '';
  USAGE.end = '';
  const prev = USAGE.lastRange || { key: 'd7', days: 7, hours: 0 };
  USAGE.key = prev.key;
  USAGE.days = prev.days;
  USAGE.hours = prev.hours || 0;
  loadUsage();
}
function heatDetailHtml(d) {
  const en = UI_LANG === 'en';
  if (d.empty) return '<div class="empty">' + L('当天无用量记录', 'No usage recorded on this day') + '</div>';
  const hit = d.cache_hit_rate == null ? '—' : Number(d.cache_hit_rate).toFixed(1) + '%';
  const reqSub = d.requests_source === 'log'
    ? L('来自请求日志', 'from request log')
    : L('请求日志无明细，按生成次数', 'no request-log rows; generations fallback');
  const tokenSub = L('输入 ', 'Input ') + fmtTokens(d.in || 0) + ' · ' +
    L('缓存 ', 'Cached ') + fmtTokens(d.cached || 0) + ' · ' +
    L('输出 ', 'Output ') + fmtTokens((d.out || 0) + (d.thoughts || 0));
  const costSub = (d.saved || 0) > 0
    ? L('缓存节省 $', 'cache savings $') + Number(d.saved).toFixed(2)
    : L('按公开单价估算', 'estimated at public prices');
  const cacheable = (d.in || 0) + (d.cached || 0);
  let html = '<div class="hm-stats">' +
    '<div class="hm-stat"><div class="l">' + L('Token', 'Tokens') + '</div><div class="v">' +
      fmtTokens(d.tokens || 0) + '</div><div class="s">' + esc(tokenSub) + '</div></div>' +
    '<div class="hm-stat"><div class="l">' + L('请求', 'Requests') + '</div><div class="v">' +
      Number(d.requests || 0).toLocaleString('en-US') + '</div><div class="s">' + esc(reqSub) + '</div></div>' +
    '<div class="hm-stat"><div class="l">' + L('成本', 'Cost') + '</div><div class="v">$' +
      Number(d.cost || 0).toFixed(2) + '</div><div class="s">' + esc(costSub) + '</div></div>' +
    '<div class="hm-stat"><div class="l">' + L('缓存命中率', 'Cache hit rate') + '</div><div class="v">' +
      hit + '</div><div class="s">' + esc(L('缓存读 ', 'Cache read ') + fmtTokens(d.cached || 0) +
      ' / ' + L('输入 ', 'input ') + fmtTokens(cacheable)) + '</div></div>' +
    '</div>';
  if (d.has_hourly) {
    const hours = d.hours || [];
    const maxH = Math.max.apply(null, hours.concat([0]));
    const bars = hours.map(function (v, i) {
      const h = maxH ? Math.max(v ? 2 : 0, Math.round((v || 0) / maxH * 68)) : 0;
      const label = i + (en ? ': ' : ' 点：') + fmtTokens(v || 0) + ' token';
      return '<div class="hb" title="' + esc(label) + '"><i style="height:' + h + 'px"></i><b>' +
        ([0, 6, 12, 18, 23].indexOf(i) >= 0 ? i + (en ? 'h' : '时') : '') + '</b></div>';
    }).join('');
    html += '<div class="hm-detail-h"><b>' + L('小时趋势', 'Hourly trend') + '</b>' +
      '<span class="sub-inline">' + L('Token（新增输入+输出+思考，不含缓存命中）',
        'tokens (new input + output + thoughts, excluding cache hit)') + '</span></div>' +
      '<div class="hm-hours">' + bars + '</div>';
  } else {
    html += '<div class="notice">' + L('没有小时明细，仅显示按天汇总。',
      'No hourly detail; daily summary only.') + '</div>';
  }
  const models = (d.models || []).slice(0, 6);
  if (models.length) {
    html += '<div class="hm-detail-h"><b>' + L('模型分布', 'Models') + '</b></div><div class="hm-models">' +
      models.map(function (m) {
        return '<div class="hm-mrow"><span class="nm" title="' + esc(m.model || '') + '">' +
          esc(m.label || m.model || 'unknown') + '</span><span class="tok">' +
          fmtTokens(m.tokens || 0) + ' token · ' + Number(m.runs || 0).toLocaleString('en-US') +
          (en ? ' runs' : ' 次') + '</span><b>$' + Number(m.cost || 0).toFixed(2) + '</b></div>';
      }).join('') + '</div>';
  }
  if (d.detail_only_daily) {
    html += '<div class="notice">' + L('该日期已超过明细保留期，仅显示按天汇总。',
      'This date is beyond the detail retention period; daily summary only.') + '</div>';
  } else if (!d.request_log || !d.request_log.available) {
    html += '<div class="notice">' + L('请求日志里没有这一天的明细（可能超过保留期），请求数按会话库生成次数显示。',
      'No request-log rows for this day (possibly beyond detail retention); request count uses generations from the usage DB.') + '</div>';
  }
  return html;
}
function heatCardHtml() {
  const title = L('全年用量热力图', 'Annual usage heatmap');
  const h = USAGE.heat;
  if (!h) {
    if (USAGE.heatError) {
      return '<div class="card" id="usageHeatCard" style="margin-top:14px"><h2>' + title + '</h2>' +
        '<div class="empty">' + L('热力图加载失败：', 'Failed to load heatmap: ') + esc(USAGE.heatError) +
        ' <button class="am-btn-ghost" style="padding:4px 10px;font-size:11.5px" onclick="loadUsageHeat()">' +
        L('重试', 'Retry') + '</button></div></div>';
    }
    return '<div class="card" id="usageHeatCard" style="margin-top:14px"><h2>' + title + '</h2>' +
      '<div class="empty">' + L('正在加载近 365 天热力图…', 'Loading the last 365 days…') + '</div></div>';
  }
  const en = UI_LANG === 'en';
  const days = h.days || [];
  const weeks = h.weeks || 53;
  const firstDow = h.first_dow || 0;
  const maxV = h.max_tokens || 0;
  const monthLabels = new Array(weeks + 1).fill('');
  let lastMonth = '';
  let cells = '';
  const selDate = USAGE.dayDate || '';
  const rActive = usageRangeActive();
  days.forEach(function (d, i) {
    const idx = i + firstDow;
    const col = Math.floor(idx / 7) + 1;
    const row = (idx % 7) + 1;
    const lvl = heatLevel(d.tokens || 0, maxV);
    const month = String(d.date || '').slice(0, 7);
    if (month && month !== lastMonth) {
      lastMonth = month;
      if (col <= weeks && !monthLabels[col]) monthLabels[col] = heatMonthLabel(d.date, en);
    }
    const cls = ['hm-cell', 'lv' + lvl];
    if (d.date === h.today) cls.push('today');
    if (rActive && d.date >= USAGE.start && d.date <= USAGE.end) cls.push('in-range');
    if (d.date === selDate) cls.push('sel');
    const tip = d.date + L('：', ': ') + fmtTokens(d.tokens || 0) + ' token · ' +
      Number(d.runs || 0).toLocaleString('en-US') + L(' 次', ' runs') +
      ' · $' + Number(d.cost || 0).toFixed(2) +
      (d.hit_rate == null ? '' : ' · ' + L('命中 ', 'hit ') + Number(d.hit_rate).toFixed(1) + '%');
    cells += '<button type="button" class="' + cls.join(' ') + '" style="grid-column:' + col +
      ';grid-row:' + row + '" title="' + esc(tip) + '" aria-label="' + esc(tip) +
      '" onclick="heatDayClick(\'' + esc(d.date) + '\', event)"></button>';
  });
  let monthHtml = '';
  for (let c = 1; c <= weeks; c++) {
    if (monthLabels[c]) monthHtml += '<span style="grid-column:' + c + '">' + esc(monthLabels[c]) + '</span>';
  }
  const statLine = en
    ? 'Last ' + days.length + ' days · ' + Number(h.active_days || 0) + ' active · ' +
      fmtTokens(h.total_tokens || 0) + ' tokens · ' + Number(h.total_runs || 0) + ' generations · $' +
      Number(h.total_cost || 0).toFixed(2)
    : '近 ' + days.length + ' 天 · 活跃 ' + Number(h.active_days || 0) + ' 天 · 合计 ' +
      fmtTokens(h.total_tokens || 0) + ' token · ' + Number(h.total_runs || 0) + ' 次 · $' +
      Number(h.total_cost || 0).toFixed(2);
  const body = days.length
    ? '<div class="hm-scroll"><div class="hm-inner" style="--weeks:' + weeks + '">' +
        '<div class="hm-months">' + monthHtml + '</div>' +
        '<div class="hm-grid">' + cells + '</div>' +
      '</div></div>'
    : '<div class="empty">' + L('暂无用量记录', 'No usage recorded yet') + '</div>';
  const legend = '<div class="legend-row hm-legend"><span class="muted">' + L('少', 'Less') + '</span>' +
    '<span class="hm-cell lv0"></span><span class="hm-cell lv1"></span><span class="hm-cell lv2"></span>' +
    '<span class="hm-cell lv3"></span><span class="hm-cell lv4"></span>' +
    '<span class="muted">' + L('多', 'More') + '</span>' +
    '<span class="muted" style="margin-left:auto">' +
      L('点击某天看详情；按住 Shift 点击另一天选区间并应用筛选',
        'Click a day for details; Shift-click another day to select a range and apply it as the filter') +
    '</span></div>';
  let detail = '';
  if (USAGE.dayDate) {
    const head = '<div class="hm-detail-h"><b>' + esc(USAGE.dayDate) + L(' 当天详情', ' details') + '</b>' +
      '<span class="hm-grow"></span>' +
      '<button class="am-btn-ghost" style="padding:4px 10px;font-size:11.5px" onclick="heatCloseDetail()">' +
      L('收起', 'Close') + '</button></div>';
    if (USAGE.dayLoading) {
      detail = '<div class="hm-detail">' + head + '<div class="empty">' +
        L('正在加载当天详情…', 'Loading day details…') + '</div></div>';
    } else if (USAGE.dayError) {
      detail = '<div class="hm-detail">' + head + '<div class="empty">' +
        L('加载失败：', 'Load failed: ') + esc(USAGE.dayError) +
        ' <button class="am-btn-ghost" style="padding:4px 10px;font-size:11.5px" onclick="heatOpenDay(\'' +
        esc(USAGE.dayDate) + '\')">' + L('重试', 'Retry') + '</button></div></div>';
    } else if (USAGE.dayDetail) {
      detail = '<div class="hm-detail">' + head + heatDetailHtml(USAGE.dayDetail) + '</div>';
    }
  }
  return '<div class="card" id="usageHeatCard" style="margin-top:14px">' +
    '<h2>' + title + ' <span class="sub">' + esc(statLine) + '</span></h2>' +
    body + legend + detail + '</div>';
}

/* ---- 自定义定价与 models.dev 导入（v1.7.4） ---- */
function pricingFmt(v) {
  const n = Number(v);
  if (!isFinite(n) || n === 0) return '0';
  if (Math.abs(n) >= 100) return String(Math.round(n * 100) / 100);
  return String(Number(n.toFixed(6)));
}
function pricingStr(v) {
  return (v === null || v === undefined) ? '' : String(v);
}
function pricingDraftFromData(d) {
  return (d.prices || []).map(function (p) {
    return {
      model: p.model || '',
      input: pricingFmt(p.input),
      output: pricingFmt(p.output),
      cache_read: pricingFmt(p.cache_read),
      cache_write: pricingFmt(p.cache_write),
      provider: p.provider || '',
      label: p.label || '',
    };
  });
}
function pricingNormModel(id) {
  const suffixes = ['xhigh', 'high', 'medium', 'low', 'tiered', 'orchestrator', 'thinking', 'trial', 'a'];
  let cur = String(id || '').trim().toLowerCase();
  while (cur.indexOf('-') > 0) {
    const p = cur.lastIndexOf('-');
    const tail = cur.slice(p + 1);
    if (suffixes.indexOf(tail) >= 0) cur = cur.slice(0, p);
    else break;
  }
  return cur.replace(/\./g, '-').replace(/_/g, '-');
}
function pricingUsedModels() {
  const used = [];
  const seen = {};
  function add(name) {
    const low = String(name || '').trim().toLowerCase();
    if (!low || seen[low]) return;
    seen[low] = 1;
    used.push(low);
  }
  const d = USAGE.data || {};
  ((d.tokens && d.tokens.models) || []).forEach(function (m) { add(m.model); });
  (((d.events || {}).rows) || []).forEach(function (r) { add(r.model); });
  return used;
}
function pricingCatalogMatch(m, used) {
  if (!used || !used.length) return false;
  const low = String(m.model || '').trim().toLowerCase();
  const norm = pricingNormModel(m.model);
  for (let i = 0; i < used.length; i++) {
    if (used[i] === low || pricingNormModel(used[i]) === norm) return true;
  }
  return false;
}
function openPricingModal() {
  PRICING.data = null;
  PRICING.error = '';
  PRICING.tab = 'custom';
  PRICING.draft = [];
  PRICING.loading = true;
  PRICING.saving = false;
  PRICING.catalog = null;
  PRICING.catalogLoading = false;
  PRICING.catalogError = '';
  PRICING.catalogFilter = '';
  PRICING.catalogSel = {};
  PRICING.modalOpen = true;
  const seq = ++PRICING.seq;
  showModal('<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('自定义定价', 'Custom pricing') + '</h3>' +
    '<div class="empty">' + L('正在读取定价配置…', 'Loading pricing…') + '</div>');
  api('/api/pricing').then(function (d) {
    if (seq !== PRICING.seq || !PRICING.modalOpen) return;
    PRICING.loading = false;
    PRICING.data = d;
    PRICING.draft = pricingDraftFromData(d);
    PRICING.error = d.error || '';
    pricingRender();
  }).catch(function (e) {
    if (seq !== PRICING.seq || !PRICING.modalOpen) return;
    PRICING.loading = false;
    showModal('<button class="close" onclick="closeModal()">✕</button>' +
      '<h3>' + L('自定义定价', 'Custom pricing') + '</h3>' +
      '<div class="pr-error">' + L('加载定价配置失败：', 'Failed to load pricing: ') + esc(e.message || e) + '</div>' +
      '<div class="pr-actions"><button class="am-btn-ghost" onclick="openPricingModal()">' +
      L('重试', 'Retry') + '</button></div>');
  });
}
function pricingRender() {
  const d = PRICING.data;
  if (!d) return;
  const tabs = [
    ['custom', L('自定义价目', 'Custom prices')],
    ['catalog', L('从 models.dev 导入', 'Import from models.dev')],
    ['builtin', L('内置价目', 'Built-in table')],
  ].map(function (p) {
    return '<button class="seg-btn' + (PRICING.tab === p[0] ? ' on' : '') +
      '" onclick="pricingSetTab(\'' + p[0] + '\')">' + p[1] + '</button>';
  }).join('');
  let body = '';
  if (PRICING.tab === 'catalog') body = pricingCatalogHtml();
  else if (PRICING.tab === 'builtin') body = pricingBuiltinHtml();
  else body = pricingCustomHtml();
  showModal(
    '<button class="close" onclick="closeModal()">✕</button>' +
    '<h3>' + L('自定义定价', 'Custom pricing') + '</h3>' +
    '<div class="pr-sub">' + L(
      '覆盖用量统计 / 请求日志 / 热力图 / 导出中的成本估算 · 只保存在本机 pricing.json · 改价后历史记录自动重算',
      'Overrides cost estimates in Usage / Request Logs / heatmap / exports · stored locally in pricing.json · history recalculates after price changes') +
    '</div>' +
    '<div class="seg pr-tabs">' + tabs + '</div>' +
    (PRICING.error ? '<div class="pr-error">' + esc(PRICING.error) + '</div>' : '') +
    body);
}
function pricingSetTab(tab) {
  if (PRICING.tab === 'custom') pricingSyncDraft();
  PRICING.tab = (tab === 'catalog' || tab === 'builtin') ? tab : 'custom';
  PRICING.error = '';
  pricingRender();
}
function pricingSyncDraft() {
  const rows = document.querySelectorAll('#pricingRows .pr-row');
  if (!rows.length && !PRICING.draft.length) return;
  if (!document.getElementById('pricingRows')) return;
  const next = [];
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    const base = PRICING.draft[i] || {};
    const val = f => {
      const el = row.querySelector('[data-f="' + f + '"]');
      return el ? el.value : '';
    };
    next.push({
      model: val('model'),
      input: val('input'),
      output: val('output'),
      cache_read: val('cache_read'),
      cache_write: val('cache_write'),
      provider: base.provider || row.getAttribute('data-provider') || '',
      label: base.label || row.getAttribute('data-label') || '',
    });
  }
  PRICING.draft = next;
}
function pricingCustomHtml() {
  const d = PRICING.data;
  const draft = PRICING.draft;
  const rowsHtml = draft.map(function (r, i) {
    const field = (f, extra) => '<input data-f="' + f + '" ' + extra + ' value="' + esc(pricingStr(r[f])) + '">';
    return '<div class="pr-row" data-provider="' + esc(r.provider || '') + '" data-label="' + esc(r.label || '') + '">' +
      field('model', 'placeholder="' + L('模型 ID 或前缀', 'model id or prefix') + '" spellcheck="false" autocomplete="off"') +
      ['input', 'output', 'cache_read', 'cache_write'].map(function (f) {
        return field(f, 'type="number" min="0" step="0.000001" placeholder="0"');
      }).join('') +
      '<button type="button" class="pr-del" title="' + L('删除', 'Remove') + '" onclick="pricingDelRow(' + i + ')">✕</button>' +
      '</div>';
  }).join('');
  const head = '<div class="pr-head">' +
    '<span>' + L('模型 ID / 前缀', 'Model ID / prefix') + '</span>' +
    '<span>' + L('输入 $', 'Input $') + '</span>' +
    '<span>' + L('输出 $', 'Output $') + '</span>' +
    '<span>' + L('缓存读 $', 'Cache read $') + '</span>' +
    '<span>' + L('缓存写 $', 'Cache write $') + '</span>' +
    '<span></span></div>';
  const status = '<div class="pr-status"><b>' + (d.effective === 'custom'
      ? L('生效中：' + d.count + ' 条自定义价目', d.count + ' custom price(s) active')
      : L('生效中：内置价目表', 'Using the built-in price table')) + '</b>' +
    ' <span class="mono">' + esc(d.price_version || '') + '</span></div>';
  const note = '<div class="pr-note">' + L(
    '价格单位：USD / 百万 Token；缓存读 / 写留空按 0 计，输入和输出必填。匹配顺序：精确模型 ID → 去掉 -high / -tiered / -orchestrator 等后缀 → 最长前缀；点号 / 下划线 / 连字符视为等价。',
    'Prices are USD per 1M tokens; blank cache read / write = 0; input and output are required. Match order: exact model ID → strip -high / -tiered / -orchestrator suffixes → longest prefix; dots / underscores / dashes are equivalent.') +
    '</div>';
  const empty = draft.length ? '' : '<div class="pr-empty">' +
    L('还没有自定义价目，当前使用内置价目表。', 'No custom prices yet; using the built-in price table.') + '</div>';
  return status + note + head + '<div class="pr-rows" id="pricingRows">' + rowsHtml + '</div>' + empty +
    '<div class="pr-meta">' + L('配置文件：', 'Config file: ') +
      '<span class="mono">' + esc(d.path || '') + '</span></div>' +
    '<div class="pr-actions">' +
      (d.count ? '<button class="am-btn-ghost pr-left" onclick="pricingClear()">' +
        L('清除全部自定义', 'Clear all custom') + '</button>' : '') +
      '<button class="am-btn-ghost" onclick="pricingAddRow()">' + L('添加一行', 'Add row') + '</button>' +
      '<button class="am-btn-ghost" onclick="closeModal()">' + L('关闭', 'Close') + '</button>' +
      '<button class="am-btn-primary" onclick="pricingSave()"' + (PRICING.saving ? ' disabled' : '') + '>' +
        (PRICING.saving ? L('正在保存…', 'Saving…') : L('保存', 'Save')) + '</button>' +
    '</div>';
}
function pricingAddRow() {
  pricingSyncDraft();
  PRICING.draft.push({ model: '', input: '', output: '', cache_read: '', cache_write: '',
                       provider: '', label: '' });
  PRICING.error = '';
  pricingRender();
  const inputs = document.querySelectorAll('#pricingRows [data-f="model"]');
  if (inputs.length) inputs[inputs.length - 1].focus();
}
function pricingDelRow(idx) {
  pricingSyncDraft();
  PRICING.draft.splice(idx, 1);
  PRICING.error = '';
  pricingRender();
}
function pricingParseNum(raw, required) {
  const s = pricingStr(raw).trim();
  if (s === '') return required ? null : 0;
  const n = Number(s);
  if (!isFinite(n) || n < 0 || n > 10000) return null;
  return n;
}
function pricingCollect() {
  pricingSyncDraft();
  const prices = [];
  const seen = {};
  for (let i = 0; i < PRICING.draft.length; i++) {
    const r = PRICING.draft[i];
    const model = pricingStr(r.model).trim();
    const rawVals = ['input', 'output', 'cache_read', 'cache_write'].map(function (f) {
      return pricingStr(r[f]).trim();
    });
    if (!model && rawVals.every(function (v) { return v === ''; })) continue;
    if (!model) return { error: L('第 ' + (i + 1) + ' 行：缺少模型 ID / 前缀', 'Row ' + (i + 1) + ': model ID / prefix required') };
    if (/\s/.test(model) || !/^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$/.test(model)) {
      return { error: L('第 ' + (i + 1) + ' 行：模型名只能包含字母、数字及 . _ : / @ + -（不能有空格）',
        'Row ' + (i + 1) + ': model may only contain letters, digits and . _ : / @ + - (no spaces)') };
    }
    const input = pricingParseNum(r.input, true), output = pricingParseNum(r.output, true);
    const cacheRead = pricingParseNum(r.cache_read, false), cacheWrite = pricingParseNum(r.cache_write, false);
    if (input === null || output === null || cacheRead === null || cacheWrite === null) {
      return { error: L('第 ' + (i + 1) + ' 行：请输入 0–10000 之间的数字（输入 / 输出必填）',
        'Row ' + (i + 1) + ': enter numbers between 0 and 10000 (input / output required)') };
    }
    const key = model.toLowerCase();
    if (seen[key]) return { error: L('第 ' + (i + 1) + ' 行：模型重复', 'Row ' + (i + 1) + ': duplicate model') };
    seen[key] = 1;
    prices.push({
      model: model, input: input, output: output,
      cache_read: cacheRead, cache_write: cacheWrite,
      provider: r.provider || '', label: r.label || '',
    });
  }
  return { prices: prices };
}
async function pricingSave(source) {
  if (PRICING.saving) return;
  const col = pricingCollect();
  if (col.error) {
    PRICING.error = col.error;
    pricingRender();
    return;
  }
  const src = source === 'models.dev' ? 'models.dev' : 'manual';
  const seq = PRICING.seq;
  PRICING.saving = true;
  PRICING.error = '';
  pricingRender();
  try {
    const r = await postJSON('/api/pricing', { action: 'save', prices: col.prices, source: src });
    PRICING.saving = false;
    PRICING.error = '';
    PRICING.data = r;
    PRICING.draft = pricingDraftFromData(r);
    PRICING.tab = 'custom';
    if (seq === PRICING.seq && PRICING.modalOpen) pricingRender();
    toast(L('已保存自定义定价（' + r.count + ' 条）', 'Saved custom pricing (' + r.count + ' entries)'));
    pricingAfterChange();
  } catch (e) {
    PRICING.saving = false;
    PRICING.error = e.message || String(e);
    if (seq === PRICING.seq && PRICING.modalOpen) pricingRender();
  }
}
async function pricingClear() {
  const msg = L('清除全部自定义定价并恢复内置价目表？\n历史记录会按内置价重算。',
    'Clear all custom pricing and restore the built-in price table?\nHistory will be recalculated with built-in prices.');
  if (!confirm(msg)) return;
  const seq = PRICING.seq;
  try {
    const r = await postJSON('/api/pricing', { action: 'clear' });
    PRICING.data = r;
    PRICING.draft = [];
    PRICING.error = '';
    if (seq === PRICING.seq && PRICING.modalOpen) pricingRender();
    toast(L('已清除自定义定价，恢复内置价目表', 'Custom pricing cleared; built-in table restored'));
    pricingAfterChange();
  } catch (e) {
    PRICING.error = e.message || String(e);
    if (seq === PRICING.seq && PRICING.modalOpen) pricingRender();
  }
}
function pricingAfterChange() {
  if (typeof REQ !== 'undefined') {
    REQ.data = null;
    REQ.detail = null;
  }
  if ($('#page-usage') && USAGE.data) refreshUsage();
}
function pricingCatalogHtml() {
  const intro = '<div class="pr-note">' + L(
    '从公开价目目录 models.dev 拉取 Google / Anthropic / OpenAI 官方模型价格；只下载公开 JSON，不上传本机数据或凭据。',
    'Fetch official Google / Anthropic / OpenAI model prices from the public models.dev catalog; only the public JSON is downloaded, no local data or credentials are uploaded.') + '</div>';
  if (PRICING.catalogLoading) {
    return intro + '<div class="empty">' + L('正在从 models.dev 获取公开价目…', 'Fetching public prices from models.dev…') + '</div>';
  }
  if (!PRICING.catalog) {
    return intro + (PRICING.catalogError
      ? '<div class="pr-error">' + esc(PRICING.catalogError) + '</div>' : '') +
      '<div class="pr-actions"><button class="am-btn-primary" onclick="pricingFetchCatalog()">' +
      L('获取 models.dev 目录', 'Fetch models.dev catalog') + '</button></div>';
  }
  const cat = PRICING.catalog;
  const used = pricingUsedModels();
  const existing = {};
  PRICING.draft.forEach(function (r) { existing[pricingNormModel(r.model)] = 1; });
  const filter = String(PRICING.catalogFilter || '').trim().toLowerCase();
  const providerOrder = { google: 0, anthropic: 1, openai: 2 };
  const sortedModels = (cat.models || []).slice().sort(function (a, b) {
    const ao = providerOrder[a.provider] === undefined ? 9 : providerOrder[a.provider];
    const bo = providerOrder[b.provider] === undefined ? 9 : providerOrder[b.provider];
    const ah = pricingCatalogMatch(a, used) || !!existing[pricingNormModel(a.model)];
    const bh = pricingCatalogMatch(b, used) || !!existing[pricingNormModel(b.model)];
    if (ah !== bh) return ah ? -1 : 1;
    if (ao !== bo) return ao - bo;
    return String(a.model).localeCompare(String(b.model));
  });
  const rows = sortedModels.map(function (m) {
    const key = m.provider + ':' + m.model;
    const checked = !!PRICING.catalogSel[key];
    const usedHit = pricingCatalogMatch(m, used);
    const customHit = !!existing[pricingNormModel(m.model)];
    const search = (m.model + ' ' + m.provider + ' ' + (m.provider_name || '') + ' ' + (m.name || '')).toLowerCase();
    const hidden = filter && search.indexOf(filter) < 0;
    return '<label class="pr-cat-row" data-key="' + esc(key) + '" data-search="' + esc(search) + '"' + (hidden ? ' hidden' : '') + '>' +
      '<input type="checkbox"' + (checked ? ' checked' : '') +
        ' onchange="pricingCatToggle(' + jsArg(key) + ', this.checked)">' +
      '<span class="pr-cat-main"><b>' + esc(m.model) +
        (usedHit ? '<span class="pr-used">' + L('当前用量', 'in use') + '</span>' : '') +
        (customHit ? '<span class="pr-used">' + L('已有自定义', 'custom') + '</span>' : '') +
      '</b><small>' + esc(m.provider_name || m.provider) + ' · ' + esc(m.name || '') + '</small></span>' +
      '<span class="pr-cat-price">' + L('入', 'in') + ' $' + pricingFmt(m.input) + ' · ' +
        L('出', 'out') + ' $' + pricingFmt(m.output) + '<br>' +
        L('缓读', 'cr') + ' $' + pricingFmt(m.cache_read) + ' · ' +
        L('缓写', 'cw') + ' $' + pricingFmt(m.cache_write) + '</span></label>';
  }).join('');
  const selectedCount = (cat.models || []).filter(function (m) {
    return !!PRICING.catalogSel[m.provider + ':' + m.model];
  }).length;
  const fetchedText = cat.fetched_at ? new Date(cat.fetched_at * 1000).toLocaleString() : '';
  return intro +
    '<div class="pr-cat-bar"><span class="pr-cat-count">' +
      L('目录 ' + (cat.count || 0) + ' 个模型 · 获取时间 ' + fetchedText,
        (cat.count || 0) + ' models · fetched ' + fetchedText) +
      (cat.skipped ? L(' · 跳过 ' + cat.skipped + ' 条无价格记录', ' · skipped ' + cat.skipped + ' without prices') : '') +
    '</span><span class="pr-grow"></span>' +
      '<button class="am-btn-ghost pr-mini" onclick="pricingFetchCatalog()">' + L('重新获取', 'Refresh') + '</button></div>' +
    (PRICING.catalogError ? '<div class="pr-error">' + esc(PRICING.catalogError) + '</div>' : '') +
    '<input id="pricingCatFilter" class="pr-filter" value="' + esc(PRICING.catalogFilter || '') +
      '" placeholder="' + L('筛选模型 / 供应商…', 'Filter by model / provider…') +
      '" oninput="pricingCatalogFilter(this.value)">' +
    '<div class="pr-cat-tools"><button class="am-btn-ghost pr-mini" onclick="pricingCatSelectVisible(true)">' +
      L('全选筛选结果', 'Select visible') + '</button>' +
      '<button class="am-btn-ghost pr-mini" onclick="pricingCatSelectVisible(false)">' +
      L('取消选择', 'Clear selection') + '</button>' +
      '<span class="pr-grow"></span><span class="pr-cat-count" id="pricingCatSelCount">' +
      L('已选 ' + selectedCount + ' 个', selectedCount + ' selected') + '</span></div>' +
    (rows ? '<div class="pr-cat-list" id="pricingCatList">' + rows + '</div>'
          : '<div class="empty">' + L('没有可用模型价目', 'No models available') + '</div>') +
    '<div class="pr-actions"><button class="am-btn-ghost" onclick="pricingSetTab(\'custom\')">' +
      L('返回自定义价目', 'Back to custom prices') + '</button>' +
      '<button class="am-btn-primary" id="pricingCatImportBtn" onclick="pricingImportCatalog()">' +
      L('导入所选（' + selectedCount + '）', 'Import selected (' + selectedCount + ')') + '</button></div>';
}
function pricingBuiltinHtml() {
  const d = PRICING.data;
  const rows = (d.builtin || []).map(function (r) {
    return '<tr><td class="mono">' + esc(r.key) + '</td>' +
      '<td class="num">$' + esc(pricingFmt(r.input)) + '</td>' +
      '<td class="num">$' + esc(pricingFmt(r.output)) + '</td>' +
      '<td class="num">$' + esc(pricingFmt(r.cache_read)) + '</td>' +
      '<td class="num">$' + esc(pricingFmt(r.cache_write)) + '</td></tr>';
  }).join('');
  return '<div class="pr-note">' + L(
    '内置价目表（' + d.builtin_version + '）只读；自定义价目优先于它。未命中任何规则时按默认 gemini 档（' +
      pricingFmt(d.fallback.input) + ' / ' + pricingFmt(d.fallback.output) + ' / ' +
      pricingFmt(d.fallback.cache_read) + '）估算；agy 不记录缓存写入，缓存写单价目前不参与成本计算。',
    'Built-in table (' + d.builtin_version + ') is read-only; custom prices take precedence. Unmatched models use the default Gemini tier (' +
      pricingFmt(d.fallback.input) + ' / ' + pricingFmt(d.fallback.output) + ' / ' +
      pricingFmt(d.fallback.cache_read) + '); agy does not record cache writes, so cache-write prices are informational.') +
    '</div>' +
    '<div class="pr-cat-list"><table class="pr-kv"><thead><tr>' +
      '<th>' + L('匹配关键字', 'Keyword') + '</th><th class="num">' + L('输入 $', 'Input $') + '</th>' +
      '<th class="num">' + L('输出 $', 'Output $') + '</th><th class="num">' + L('缓存读 $', 'Cache read $') + '</th>' +
      '<th class="num">' + L('缓存写 $', 'Cache write $') + '</th></tr></thead><tbody>' + rows +
    '</tbody></table></div>' +
    '<div class="pr-actions"><button class="am-btn-ghost" onclick="closeModal()">' + L('关闭', 'Close') + '</button></div>';
}
async function pricingFetchCatalog() {
  if (PRICING.catalogLoading) return;
  const seq = PRICING.seq;
  PRICING.catalogLoading = true;
  PRICING.catalogError = '';
  PRICING.error = '';
  pricingRender();
  try {
    const res = await postJSON('/api/pricing', { action: 'catalog' });
    if (seq !== PRICING.seq || !PRICING.modalOpen) return;
    PRICING.catalog = res;
    PRICING.catalogLoading = false;
    const used = pricingUsedModels();
    const existing = {};
    PRICING.draft.forEach(function (r) { existing[pricingNormModel(r.model)] = 1; });
    PRICING.catalogSel = {};
    (res.models || []).forEach(function (m) {
      if (pricingCatalogMatch(m, used) && !existing[pricingNormModel(m.model)]) {
        PRICING.catalogSel[m.provider + ':' + m.model] = true;
      }
    });
    pricingRender();
  } catch (e) {
    if (seq !== PRICING.seq || !PRICING.modalOpen) return;
    PRICING.catalogLoading = false;
    PRICING.catalogError = e.message || String(e);
    pricingRender();
  }
}
function pricingCatalogFilter(v) {
  PRICING.catalogFilter = v;
  const filter = String(v || '').trim().toLowerCase();
  document.querySelectorAll('#pricingCatList .pr-cat-row').forEach(function (row) {
    const search = row.getAttribute('data-search') || '';
    row.hidden = !!filter && search.indexOf(filter) < 0;
  });
}
function pricingCatToggle(key, checked) {
  if (checked) PRICING.catalogSel[key] = true;
  else delete PRICING.catalogSel[key];
  pricingCatalogUpdateCount();
}
function pricingCatalogUpdateCount() {
  const cat = PRICING.catalog;
  if (!cat) return;
  const n = (cat.models || []).filter(function (m) {
    return !!PRICING.catalogSel[m.provider + ':' + m.model];
  }).length;
  const countEl = $('#pricingCatSelCount');
  if (countEl) countEl.textContent = L('已选 ' + n + ' 个', n + ' selected');
  const btn = $('#pricingCatImportBtn');
  if (btn) btn.textContent = L('导入所选（' + n + '）', 'Import selected (' + n + ')');
}
function pricingCatSelectVisible(checked) {
  document.querySelectorAll('#pricingCatList .pr-cat-row').forEach(function (row) {
    if (row.hidden) return;
    const cb = row.querySelector('input[type="checkbox"]');
    if (cb) cb.checked = !!checked;
    const key = row.getAttribute('data-key') || '';
    if (key) {
      if (checked) PRICING.catalogSel[key] = true;
      else delete PRICING.catalogSel[key];
    }
  });
  pricingCatalogUpdateCount();
}
function pricingImportCatalog() {
  const cat = PRICING.catalog;
  if (!cat) return;
  const selected = (cat.models || []).filter(function (m) {
    return !!PRICING.catalogSel[m.provider + ':' + m.model];
  });
  if (!selected.length) {
    PRICING.error = L('请先勾选要导入的模型', 'Select at least one model to import');
    pricingRender();
    return;
  }
  const merged = PRICING.draft.map(function (r) { return Object.assign({}, r); });
  selected.forEach(function (m) {
    const norm = pricingNormModel(m.model);
    const row = {
      model: m.model,
      input: pricingFmt(m.input),
      output: pricingFmt(m.output),
      cache_read: pricingFmt(m.cache_read),
      cache_write: pricingFmt(m.cache_write),
      provider: m.provider || '',
      label: m.name || '',
    };
    const idx = merged.findIndex(function (r) { return pricingNormModel(r.model) === norm; });
    if (idx >= 0) merged[idx] = row;
    else merged.push(row);
  });
  PRICING.draft = merged;
  PRICING.error = '';
  pricingSave('models.dev');
}

