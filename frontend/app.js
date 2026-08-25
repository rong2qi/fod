import { api, ApiError } from './api.js';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const PERIOD_LABELS = { day: '今日', week: '近 7 日', month: '近 30 日' };
const PROJECT_LABELS = { all: '全部项目组', fod: 'fod 组', zod: 'zod 组', sod: 'sod 组', cod: 'cod 组', kod: 'kod 组' };
const CHANNEL_LABELS = { all: '全部渠道', 视频号: '视频号', 宣讲会: '线下宣讲', 伙伴转介: '伙伴转介' };
const FOCUSABLE_SELECTOR = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const STAGE_META = {
  poster_scan: {
    short: 'SC',
    advice: '比较内容与渠道的有效扫码质量，优先复用能带来后续支付的入口。',
  },
  website_visit: {
    short: 'VI',
    advice: '定位高停留但未继续的客户，检查下一步入口是否清楚。',
  },
  app_stay: {
    short: 'VI',
    advice: '定位高停留但未继续的客户，检查下一步入口是否清楚。',
  },
  register: {
    short: 'RG',
    advice: '优先分配注册后仍未入金的客户，并记录首次联系结果。',
  },
  trial_credit: {
    short: 'EX',
    advice: '不要只按发放量评估体验金，继续观察领取后的入金和支付。',
  },
  deposit: {
    short: 'DP',
    advice: '拆分入金阻塞，并把高意向未支付客户纳入专项跟进。',
  },
  paid: {
    short: 'PY',
    advice: '支付失败客户意向最强，先处理 P0 预警并记录 72 小时挽回结果。',
  },
  payment_success: {
    short: 'PY',
    advice: '支付失败客户意向最强，先处理 P0 预警并记录 72 小时挽回结果。',
  },
};

const ALERT_ADVICE = {
  payment_failed: '优先确认失败原因与可重试时间；完成联系后及时更新挽回结果。',
  registered_no_deposit: '确认客户卡点，必要时预约回访并明确下次联系时间。',
  trial_no_conversion: '核对体验金使用情况，判断是产品理解还是支付环节阻塞。',
  high_stay_no_register: '客户已表现出高兴趣，先解决注册入口或资料填写问题。',
};

const STATUS_META = {
  open: { label: '待领取', className: 'p2' },
  claimed: { label: '跟进中', className: 'progress' },
  waiting_feedback: { label: '等待反馈', className: 'waiting' },
  scheduled_callback: { label: '待回访', className: 'scheduled' },
  converted: { label: '已转化', className: 'done' },
  closed: { label: '已关闭', className: 'closed' },
};

const FOLLOWUP_RESULTS = [
  { id: 'continue_followup', icon: '↻', label: '继续跟进', note: '客户已接通，继续保持沟通' },
  { id: 'waiting_feedback', icon: '…', label: '等待客户反馈', note: '客户正在考虑或补充资料' },
  { id: 'scheduled_callback', icon: '◷', label: '预约再次联系', note: '记录明确的下一次回访时间' },
  { id: 'converted', icon: '✓', label: '转化成功', note: '记录挽回成功并关闭预警' },
  { id: 'closed', icon: '×', label: '关闭跟进', note: '确认无意向或无法继续' },
];

const state = {
  user: null,
  filters: {
    period: 'day',
    project: 'all',
    channel: 'all',
    priority: 'all',
    page: 1,
    pageSize: 50,
  },
  overview: null,
  trend: null,
  rankings: null,
  alerts: null,
  selectedStageKey: 'paid',
  chartKey: 'paid_customers',
  search: '',
  currentAlert: null,
  currentAlertId: null,
  lastDrawerTrigger: null,
  requestController: null,
  alertsController: null,
  detailController: null,
  refreshSequence: 0,
};

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function numberValue(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function filterContext() {
  return `${PERIOD_LABELS[state.filters.period]} · ${PROJECT_LABELS[state.filters.project] || state.filters.project} · ${CHANNEL_LABELS[state.filters.channel] || state.filters.channel}`;
}

function funnelHasData(funnel = []) {
  return funnel.length > 0 && funnel.some((step) => numberValue(step.count) > 0);
}

function trendHasData(points = []) {
  return points.length > 0 && points.some((point) => numberValue(point.value) !== 0);
}

function formatNumber(value, maximumFractionDigits = 0) {
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits }).format(numberValue(value));
}

function formatPercent(value) {
  return `${formatNumber(value, 1)}%`;
}

function formatMoney(value, currency = 'CNY') {
  const amount = numberValue(value);
  try {
    return new Intl.NumberFormat('zh-CN', {
      style: 'currency', currency: currency || 'CNY', maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `¥${formatNumber(amount)}`;
  }
}

function formatDateTime(value, { short = false } = {}) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat('zh-CN', short
    ? { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }
    : { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }
  ).format(date);
}

function formatTrendDate(value, count) {
  const date = new Date(`${value}T00:00:00+08:00`);
  if (Number.isNaN(date.getTime())) return String(value);
  const options = count > 10 ? { month: 'numeric', day: 'numeric' } : { month: '2-digit', day: '2-digit' };
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', ...options }).format(date);
}

function waitLabel(alert) {
  if (['converted', 'closed'].includes(alert.status)) return '已关闭';
  if (alert.status === 'scheduled_callback' && alert.next_followup_at) {
    return `回访 ${formatDateTime(alert.next_followup_at, { short: true })}`;
  }
  const created = new Date(alert.created_at).getTime();
  if (!Number.isFinite(created)) return '—';
  const minutes = Math.max(0, Math.floor((Date.now() - created) / 60_000));
  if (minutes < 60) return `${minutes} 分钟`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)}小时${String(minutes % 60).padStart(2, '0')}分`;
  return `${Math.floor(minutes / 1440)} 天`;
}

function statusMeta(status) {
  return STATUS_META[status] || { label: status || '未知', className: 'closed' };
}

function stageMeta(key) {
  return STAGE_META[key] || { short: String(key || 'ST').slice(0, 2).toUpperCase(), advice: '结合当前流失量与转化率，确定下一步负责人和处理时限。' };
}

function setConnectionStatus(mode, text) {
  const badge = $('#dataStatus');
  const dot = $('#systemDot');
  badge.classList.remove('loading', 'error');
  dot.classList.remove('loading', 'error');
  if (mode !== 'ready') {
    badge.classList.add(mode);
    dot.classList.add(mode);
  }
  badge.lastChild.textContent = text;
  $('#systemText').textContent = text;
}

function announce(message) {
  $('#liveRegion').textContent = '';
  window.setTimeout(() => { $('#liveRegion').textContent = message; }, 10);
}

function showToast(message, type = 'success') {
  const toast = $('#toast');
  toast.textContent = message;
  toast.classList.toggle('error', type === 'error');
  toast.classList.add('show');
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => toast.classList.remove('show'), 3200);
}

function showSyncRecovery(modules = []) {
  const recovery = $('#syncRecovery');
  $('#syncRecoveryText').textContent = modules.length
    ? `${modules.join('、')}刷新失败；已保存的操作不会丢失。`
    : '相关数据刷新失败；已保存的操作不会丢失。';
  recovery.hidden = false;
}

function hideSyncRecovery() {
  $('#syncRecovery').hidden = true;
}

function comparisonElement(id, value, { inverse = false, points = false } = {}) {
  const element = $(id);
  const delta = numberValue(value);
  const positive = delta >= 0;
  element.textContent = `${positive ? '↑' : '↓'} ${formatNumber(Math.abs(delta), 1)}${points ? ' 个百分点' : '%'}`;
  const harmful = inverse ? positive : !positive;
  element.classList.toggle('negative', harmful && delta !== 0);
}

function resetMetricView(mode = 'loading') {
  const status = mode === 'error' ? '同步失败' : '同步中';
  ['#metricPaid', '#metricConversion', '#metricAlerts', '#metricRecovered'].forEach((id) => { $(id).textContent = '—'; });
  ['#metricPaidDelta', '#metricConversionDelta', '#metricAlertsDelta', '#metricRecoveredDelta'].forEach((id) => {
    const element = $(id);
    element.textContent = status;
    element.classList.remove('negative');
  });
  $('#recoveryRate').textContent = mode === 'error' ? '挽回率同步失败' : '挽回率 —';
}

function resetInsightView(mode = 'loading', detail = '') {
  $('#aiContext').textContent = `${filterContext()} · ${mode === 'error' ? '数据异常' : '正在同步'}`;
  $('#aiFinding').textContent = mode === 'error'
    ? '当前筛选的数据读取失败，暂不展示上一范围的建议。'
    : '正在读取当前筛选的数据，完成后再应用固定运营规则。';
  $('#aiEvidence').innerHTML = `<li>${escapeHtml(detail || (mode === 'error' ? '请重新同步后再做判断' : '等待当前接口汇总完成'))}</li>`;
  $('#actionP0').textContent = '—';
  $('#actionDropoff').textContent = '—';
  $('#actionFailed').textContent = '—';
}

function clearDashboardDataForRefresh() {
  state.overview = null;
  state.trend = null;
  state.rankings = null;
  state.alerts = null;
  resetMetricView('loading');
  resetInsightView('loading');
  $('#journeyTrack').innerHTML = '';
  $('#journeyFocus').innerHTML = '';
  $('#journeyScope').textContent = `${filterContext()} · 正在同步`;
  $('#trendChart').innerHTML = '';
  $('#sourceList').innerHTML = '';
  $('#teamRanking').innerHTML = '';
  $('#contentRanking').innerHTML = '';
  $('#alertSummary').textContent = '';
}

function renderMetrics() {
  const data = state.overview;
  if (!data?.metrics) return;
  const metrics = data.metrics;
  const comparisons = data.comparisons || {};
  $('#metricPaid').textContent = formatNumber(metrics.paid_customers);
  $('#metricConversion').textContent = formatPercent(metrics.scan_to_payment_rate);
  $('#metricAlerts').textContent = formatNumber(metrics.open_alerts);
  $('#metricRecovered').textContent = formatMoney(metrics.recovered_amount);
  $('#metricAlertsDelta').textContent = `P0 ${formatNumber(metrics.p0_alerts)} 条`;
  $('#recoveryRate').textContent = `挽回率 ${formatPercent(metrics.recovery_rate)}`;
  comparisonElement('#metricPaidDelta', comparisons.paid_customers_delta);
  comparisonElement('#metricConversionDelta', comparisons.scan_to_payment_rate_delta, { points: true });
  comparisonElement('#metricRecoveredDelta', comparisons.recovered_amount_delta);
  $('#actionP0').textContent = formatNumber(metrics.p0_alerts);
}

function showJourneyState(kind, message, detail = '') {
  const panel = $('#journeyState');
  if (kind === 'ready') {
    panel.classList.remove('visible');
    $('#journeyCard').setAttribute('aria-busy', 'false');
    return;
  }
  $('#journeyCard').setAttribute('aria-busy', kind === 'loading' ? 'true' : 'false');
  panel.classList.add('visible');
  if (kind === 'loading') {
    panel.innerHTML = `<div class="loading-ring" aria-hidden="true"></div><strong>${escapeHtml(message)}</strong><span>${escapeHtml(detail)}</span>`;
  } else if (kind === 'empty') {
    panel.innerHTML = `<strong>${escapeHtml(message)}</strong><span>${escapeHtml(detail)}</span><button class="btn primary" id="resetJourneyFilters" type="button">查看全部数据</button>`;
    $('#resetJourneyFilters').addEventListener('click', resetFilters);
  } else {
    panel.innerHTML = `<strong>${escapeHtml(message)}</strong><span>${escapeHtml(detail)}</span><button class="btn primary" id="retryJourney" type="button">重新同步</button>`;
    $('#retryJourney').addEventListener('click', () => loadDashboard({ announceResult: true }));
  }
}

function renderJourney() {
  const funnel = state.overview?.funnel || [];
  if (!funnelHasData(funnel)) {
    $('#journeyTrack').innerHTML = '';
    $('#journeyFocus').innerHTML = '';
    showJourneyState('empty', '当前筛选暂无链路数据', '切换时间、项目组或渠道后重新查看。');
    renderInsights();
    return;
  }
  if (!funnel.some((step) => step.key === state.selectedStageKey)) {
    state.selectedStageKey = funnel.at(-1)?.key || funnel[0].key;
  }

  const track = $('#journeyTrack');
  track.innerHTML = '';
  funnel.forEach((step, index) => {
    if (index > 0) {
      const link = document.createElement('div');
      link.className = 'journey-link';
      link.innerHTML = `<span class="link-rate">${escapeHtml(formatPercent(step.step_conversion_rate))}</span>`;
      track.appendChild(link);
    }
    const meta = stageMeta(step.key);
    const button = document.createElement('button');
    const active = step.key === state.selectedStageKey;
    button.type = 'button';
    button.className = `journey-step${active ? ' active' : ''}`;
    button.dataset.stage = step.key;
    button.setAttribute('aria-pressed', String(active));
    button.innerHTML = `<span class="journey-node">${escapeHtml(meta.short)}</span><span class="journey-name">${escapeHtml(step.label)}</span><span class="journey-value">${escapeHtml(formatNumber(step.count))}</span><span class="journey-loss">${index ? `流失 ${escapeHtml(formatNumber(step.dropoff_count))}` : '链路起点'}</span>`;
    button.addEventListener('click', () => {
      state.selectedStageKey = step.key;
      renderJourney();
    });
    track.appendChild(button);
  });

  const selected = funnel.find((step) => step.key === state.selectedStageKey) || funnel.at(-1);
  const meta = stageMeta(selected.key);
  const dropoffRate = selected.step_conversion_rate > 0 ? Math.max(0, 100 - selected.step_conversion_rate) : 0;
  $('#journeyFocus').innerHTML = `
    <div><div class="focus-label">当前聚焦</div><div class="focus-main">${escapeHtml(selected.label)}</div></div>
    <div><div class="focus-label">本环节转化率</div><div class="focus-number">${escapeHtml(formatPercent(selected.step_conversion_rate))}</div></div>
    <div><div class="focus-label">环节流失率</div><div class="focus-number">${escapeHtml(formatPercent(dropoffRate))}</div></div>
    <div><div class="focus-label">下一步动作</div><div class="focus-note">${escapeHtml(meta.advice)}</div></div>
    <button class="btn primary" type="button" id="focusAlerts">按规则查看预警</button>`;
  $('#focusAlerts').addEventListener('click', () => {
    state.filters.priority = selected.key === 'paid' || selected.key === 'payment_success' ? 'P0' : 'all';
    syncPriorityButtons();
    loadAlerts({ scroll: true });
  });
  $('#journeyScope').textContent = filterContext();
  showJourneyState('ready');
  renderInsights();
}

function renderInsights() {
  const funnel = state.overview?.funnel || [];
  const selected = funnelHasData(funnel)
    ? (funnel.find((step) => step.key === state.selectedStageKey) || funnel.at(-1))
    : null;
  const meta = stageMeta(selected?.key);
  const metrics = state.overview?.metrics;
  $('#aiContext').textContent = `${filterContext()}${selected ? ` · ${selected.label}` : ''}`;
  $('#actionP0').textContent = metrics ? formatNumber(metrics.p0_alerts) : '—';
  $('#actionFailed').textContent = metrics ? formatNumber(metrics.open_alerts) : '—';
  if (!selected) {
    $('#aiFinding').textContent = '当前筛选没有行为链路数据，固定运营规则暂不触发。';
    $('#aiEvidence').innerHTML = '<li>调整时间、项目组或渠道后重新读取接口汇总</li>';
    $('#actionDropoff').textContent = '—';
    return;
  }
  $('#aiFinding').textContent = `固定运营规则：${meta.advice}`;
  $('#aiEvidence').innerHTML = [
    `${selected.label}本环节转化率为 ${formatPercent(selected.step_conversion_rate)}`,
    `较上一步流失 ${formatNumber(selected.dropoff_count)} 位客户`,
    `从扫码起累计转化率为 ${formatPercent(selected.overall_conversion_rate)}`,
  ].map((item) => `<li>${escapeHtml(item)}</li>`).join('');
  const worst = funnel.reduce((result, step) => step.dropoff_count > (result?.dropoff_count || -1) ? step : result, null);
  $('#actionDropoff').textContent = worst ? formatNumber(worst.dropoff_count) : '—';
}

function seriesFor(key) {
  const series = state.trend?.series || [];
  const aliases = {
    paid_customers: ['paid_customers', 'payments', 'paid', 'payment_success'],
    registrations: ['registrations', 'register', 'registered_customers'],
    alerts: ['alerts', 'new_alerts'],
  };
  return series.find((item) => (aliases[key] || [key]).includes(item.key));
}

function showInlineState(id, kind, message, retry) {
  const panel = $(id);
  if (kind === 'ready') {
    panel.classList.remove('visible');
    panel.innerHTML = '';
    return;
  }
  panel.classList.add('visible');
  if (kind === 'loading') {
    panel.innerHTML = `<span class="loading-ring small" aria-hidden="true"></span><span>${escapeHtml(message)}</span>`;
  } else {
    panel.innerHTML = `<strong>${escapeHtml(message)}</strong>${retry ? '<button class="btn compact" type="button">重试</button>' : ''}`;
    if (retry) $('button', panel).addEventListener('click', retry);
  }
}

function renderChart() {
  const series = seriesFor(state.chartKey);
  const points = series?.points || [];
  if (!trendHasData(points)) {
    $('#trendChart').innerHTML = '';
    showInlineState('#trendState', 'empty', '当前范围暂无趋势数据');
    return;
  }
  showInlineState('#trendState', 'ready');
  const values = points.map((point) => numberValue(point.value));
  const labels = points.map((point) => formatTrendDate(point.date, points.length));
  const svg = $('#trendChart');
  const W = 640;
  const H = 220;
  const pad = { l: 38, r: 18, t: 18, b: 32 };
  const max = Math.max(1, ...values) * 1.18;
  const x = (index) => pad.l + index * ((W - pad.l - pad.r) / Math.max(1, values.length - 1));
  const y = (value) => pad.t + (max - value) / max * (H - pad.t - pad.b);
  const line = values.map((value, index) => `${index ? 'L' : 'M'} ${x(index).toFixed(1)} ${y(value).toFixed(1)}`).join(' ');
  const area = `${line} L ${x(values.length - 1)} ${H - pad.b} L ${x(0)} ${H - pad.b} Z`;
  let grid = '';
  for (let index = 0; index < 4; index += 1) {
    const gridY = pad.t + index * ((H - pad.t - pad.b) / 3);
    const gridValue = Math.round(max - max * index / 3);
    grid += `<line class="grid-line" x1="${pad.l}" y1="${gridY}" x2="${W - pad.r}" y2="${gridY}"/><text class="chart-label" x="2" y="${gridY + 4}">${escapeHtml(formatNumber(gridValue))}</text>`;
  }
  const dots = values.map((value, index) => {
    const tooltipX = Math.min(W - 92, Math.max(4, x(index) - 40));
    const tooltipTextX = Math.min(W - 51, Math.max(45, x(index) + 1));
    return `<g class="point" tabindex="0" role="img" aria-label="${escapeHtml(labels[index])} ${escapeHtml(formatNumber(value, 1))}"><circle class="chart-dot" cx="${x(index)}" cy="${y(value)}" r="4"/><circle fill="transparent" cx="${x(index)}" cy="${y(value)}" r="13"/><g class="chart-tooltip"><rect x="${tooltipX}" y="${Math.max(2, y(value) - 46)}" width="82" height="32" rx="7" fill="#14213d"/><text x="${tooltipTextX}" y="${Math.max(22, y(value) - 25)}" fill="white" text-anchor="middle" style="font:11px var(--mono)">${escapeHtml(formatNumber(value, 1))}</text></g></g>`;
  }).join('');
  const xLabels = labels.map((label, index) => {
    if (labels.length > 12 && index % Math.ceil(labels.length / 7) !== 0 && index !== labels.length - 1) return '';
    return `<text class="chart-label" x="${x(index)}" y="${H - 8}" text-anchor="middle">${escapeHtml(label)}</text>`;
  }).join('');
  svg.innerHTML = `<defs><linearGradient id="chartFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2864ff" stop-opacity=".22"/><stop offset="1" stop-color="#2864ff" stop-opacity=".015"/></linearGradient></defs>${grid}<path class="chart-area" d="${area}"/><path class="chart-line" d="${line}"/>${dots}${xLabels}`;
  $$('.point', svg).forEach((point) => {
    const tooltip = $('.chart-tooltip', point);
    ['mouseenter', 'focus'].forEach((event) => point.addEventListener(event, () => tooltip.classList.add('visible')));
    ['mouseleave', 'blur'].forEach((event) => point.addEventListener(event, () => tooltip.classList.remove('visible')));
  });
  $('#chartLegend').textContent = series.label;
  $('#trendDescription').textContent = `${PERIOD_LABELS[state.filters.period]}${series.label}趋势`;
}

function renderSources() {
  const rankings = state.rankings;
  const rows = (rankings?.channels?.length ? rankings.channels : rankings?.contents) || [];
  if (!rows.length) {
    $('#sourceList').innerHTML = '';
    showInlineState('#sourceState', 'empty', '当前范围暂无来源数据');
    return;
  }
  showInlineState('#sourceState', 'ready');
  const visible = rows.slice(0, 5);
  const max = Math.max(1, ...visible.map((row) => numberValue(row.conversion_rate)));
  $('#sourceList').innerHTML = visible.map((row, index) => `
    <div class="source-row">
      <div class="source-name"><span class="source-rank">${String(row.rank || index + 1).padStart(2, '0')}</span><span>${escapeHtml(row.name)}</span></div>
      <div class="source-score">${escapeHtml(formatPercent(row.conversion_rate))}</div>
      <div class="source-bar" aria-label="转化率 ${escapeHtml(formatPercent(row.conversion_rate))}"><span style="width:${Math.max(0, Math.min(100, numberValue(row.conversion_rate) / max * 100))}%"></span></div>
    </div>`).join('');
}

function renderRankRows(rows, { projects = false } = {}) {
  return rows.slice(0, 8).map((row, index) => {
    const rank = row.rank || index + 1;
    const name = String(row.name || '未命名');
    const champion = Boolean(row.is_champion ?? rank === 1);
    const zodChampion = projects && champion && name.toLowerCase() === 'zod';
    const nameMarkup = zodChampion
      ? '<span class="zod-name"><span class="zod-trophy" aria-label="冠军">🏆</span><span class="zod-word">zod</span></span>'
      : escapeHtml(name);
    return `<div class="rank-row${zodChampion ? ' zod-row' : ''}"><span class="rank-no">${String(rank).padStart(2, '0')}</span><span class="rank-name">${nameMarkup}</span><span class="rank-conv">${escapeHtml(formatPercent(row.conversion_rate))}</span><span class="rank-amount">${escapeHtml(formatMoney(row.revenue))}</span></div>`;
  }).join('');
}

function renderRankings() {
  const groups = state.rankings?.project_groups || [];
  const contents = state.rankings?.contents || [];
  $('#teamRanking').innerHTML = groups.length ? renderRankRows(groups, { projects: true }) : '';
  $('#contentRanking').innerHTML = contents.length ? renderRankRows(contents) : '';
  showInlineState('#teamRankState', groups.length ? 'ready' : 'empty', '当前范围暂无项目组排名');
  showInlineState('#contentRankState', contents.length ? 'ready' : 'empty', '当前范围暂无内容排名');
}

function alertItemsForView() {
  const query = state.search.trim().toLowerCase();
  const items = state.alerts?.items || [];
  if (!query) return items;
  return items.filter((alert) => [
    alert.customer_key, alert.reason, alert.project_group, alert.project_code,
    alert.recommended_project_code, alert.source_name,
  ].filter(Boolean).join(' ').toLowerCase().includes(query));
}

function renderAlerts() {
  const tbody = $('#alertRows');
  const items = alertItemsForView();
  $('#retryAlerts').hidden = true;
  if (!items.length) {
    tbody.innerHTML = `<tr><td class="empty-row" colspan="8">${state.search ? '没有符合搜索条件的预警。' : '当前筛选暂无预警。'}</td></tr>`;
  } else {
    tbody.innerHTML = items.map((alert) => {
      const status = statusMeta(alert.status);
      const customer = alert.customer_key || alert.id;
      const code = alert.project_code || alert.recommended_project_code || recommendCode(alert);
      const group = alert.project_group ? `${alert.project_group} 组` : '待分配项目组';
      const action = alert.status === 'open' ? '领取跟进' : '查看详情';
      return `<tr data-alert="${escapeHtml(alert.id)}">
        <td><button class="client-cell" type="button" data-detail="${escapeHtml(alert.id)}"><span class="client-id">${escapeHtml(String(customer).slice(-2).toUpperCase())}</span>${escapeHtml(customer)}</button></td>
        <td>${escapeHtml(alert.reason)}</td>
        <td><span class="code-chip">${escapeHtml(code)}</span></td>
        <td>${escapeHtml(group)}</td>
        <td>${escapeHtml(waitLabel(alert))}</td>
        <td><span class="status ${escapeHtml(String(alert.priority).toLowerCase())}">${escapeHtml(alert.priority)}</span></td>
        <td><span class="status ${status.className}">${escapeHtml(status.label)}</span></td>
        <td><button class="row-action" type="button" data-alert-action="${escapeHtml(alert.id)}"${alert.status === 'open' && !state.user?.capabilities?.includes('business.write') ? ' hidden' : ''}>${action}</button></td>
      </tr>`;
    }).join('');
  }
  const visible = items.length;
  const total = numberValue(state.alerts?.total);
  $('#alertSummary').textContent = state.search ? `当前页匹配 ${visible} 条 · 接口返回 ${state.alerts?.items?.length || 0} 条` : `共 ${formatNumber(total)} 条预警`;
  $$('[data-detail]', tbody).forEach((button) => button.addEventListener('click', () => openDrawer(button.dataset.detail, button)));
  $$('[data-alert-action]', tbody).forEach((button) => button.addEventListener('click', () => {
    const alert = (state.alerts?.items || []).find((item) => item.id === button.dataset.alertAction);
    if (alert?.status === 'open') {
      openDrawer(alert.id, button, { openClaimAfterLoad: true });
    } else {
      openDrawer(button.dataset.alertAction, button);
    }
  }));
}

function renderAlertsError(error) {
  $('#alertRows').innerHTML = `<tr><td class="empty-row" colspan="8">${escapeHtml(error.message || '预警队列同步失败')}</td></tr>`;
  $('#alertSummary').textContent = '';
  $('#retryAlerts').hidden = false;
}

function recommendCode(alert) {
  if (alert.project_code) return alert.project_code;
  if (alert.recommended_project_code) return alert.recommended_project_code;
  const source = String(alert.customer_key || alert.id || 'flow').replace(/[^a-zA-Z0-9]/g, '').toLowerCase().slice(-4) || 'flow';
  const prefix = alert.alert_type === 'payment_failed' ? 'pay' : alert.alert_type === 'registered_no_deposit' ? 'reg' : alert.alert_type === 'trial_no_conversion' ? 'trial' : 'flow';
  return `${prefix}-${source}od`.slice(0, 32);
}

function timelineMarkup(timeline = []) {
  if (!timeline.length) return '<div class="empty-row">还没有可展示的客户行为记录。</div>';
  return timeline.map((item) => {
    const failed = String(item.key).includes('fail');
    const amount = item.amount !== null && item.amount !== undefined ? ` · ${formatMoney(item.amount, item.currency)}` : '';
    return `<div class="timeline-item${failed ? ' fail' : ''}"><div class="timeline-time">${escapeHtml(formatDateTime(item.occurred_at))}</div><div class="timeline-name">${escapeHtml(item.label)}</div><div class="timeline-note">${escapeHtml(item.note || '')}${escapeHtml(amount)}</div></div>`;
  }).join('');
}

function renderDrawerDetail(alert) {
  const status = statusMeta(alert.status);
  const customer = alert.customer_key || alert.id;
  const code = alert.project_code || alert.recommended_project_code || recommendCode(alert);
  const amount = alert.amount === null || alert.amount === undefined ? '暂未形成金额' : formatMoney(alert.amount, alert.currency);
  $('#drawerBody').innerHTML = `
    <div class="client-summary">
      <span class="client-id">${escapeHtml(String(customer).slice(-2).toUpperCase())}</span>
      <div><strong>${escapeHtml(customer)}</strong><div class="card-desc">${escapeHtml(alert.project_group ? `${alert.project_group} 组` : '待分配项目组')} · 来源 ${escapeHtml(alert.source_name || '未归因')}</div><span class="code-chip" style="margin-top:7px">${escapeHtml(code)}</span></div>
      <div class="summary-status"><span class="status ${escapeHtml(String(alert.priority).toLowerCase())}">${escapeHtml(alert.priority)}</span><span class="status ${status.className}">${escapeHtml(status.label)}</span></div>
    </div>
    <div class="timeline">${timelineMarkup(alert.timeline)}</div>
    <div class="drawer-advice"><strong>建议下一步</strong><div style="margin-top:5px">${escapeHtml(ALERT_ADVICE[alert.alert_type] || '结合客户行为链路确认下一步负责人、动作和处理时限。')}</div><div class="card-desc" style="margin-top:8px">专项代号：${escapeHtml(code)} · 潜在转化金额：${escapeHtml(amount)} · 版本 ${escapeHtml(alert.version)}</div></div>`;

  const terminal = ['converted', 'closed'].includes(alert.status);
  const mayWrite = state.user?.capabilities?.includes('business.write');
  $('#drawerTakeBtn').disabled = terminal || !mayWrite;
  $('#drawerTakeBtn').hidden = !mayWrite;
  $('#drawerTakeBtn').textContent = terminal ? '跟进已结束' : alert.status === 'open' ? '领取并跟进' : '更新跟进结果 ▾';
  $('#markIgnoreBtn').hidden = terminal || alert.status === 'open' || !mayWrite;
  $('#drawerTitle').textContent = `${customer} · 客户行为链路`;
}

async function openDrawer(id, trigger, { openClaimAfterLoad = false } = {}) {
  state.currentAlertId = id;
  state.currentAlert = null;
  state.lastDrawerTrigger = trigger || document.activeElement;
  closePopover();
  $('#detailDrawer').classList.add('open');
  $('#detailDrawer').setAttribute('aria-hidden', 'false');
  $('#drawerBackdrop').classList.add('open');
  document.body.classList.add('modal-open');
  $('#drawerBody').innerHTML = '<div class="drawer-loading"><span class="loading-ring" aria-hidden="true"></span>正在读取客户链路</div>';
  $('#drawerTakeBtn').disabled = true;
  $('#markIgnoreBtn').hidden = true;
  $('#closeDrawer').focus();

  state.detailController?.abort();
  const controller = new AbortController();
  state.detailController = controller;
  try {
    const detail = await api.alert(id, { signal: controller.signal });
    if (state.currentAlertId !== id) return;
    state.currentAlert = detail;
    renderDrawerDetail(detail);
    if (openClaimAfterLoad && detail.status === 'open') openClaimPopover($('#drawerTakeBtn'));
  } catch (error) {
    if (controller.signal.aborted) return;
    $('#drawerBody').innerHTML = `<div class="drawer-error"><strong>客户链路读取失败</strong><span>${escapeHtml(error.message)}</span><button class="btn primary" id="retryDetail" type="button">重新读取</button></div>`;
    $('#retryDetail').addEventListener('click', () => openDrawer(id, trigger, { openClaimAfterLoad }));
    showToast(error.message, 'error');
  }
}

function closeDrawer() {
  closePopover();
  state.detailController?.abort();
  $('#detailDrawer').classList.remove('open');
  $('#detailDrawer').setAttribute('aria-hidden', 'true');
  $('#drawerBackdrop').classList.remove('open');
  document.body.classList.remove('modal-open');
  state.lastDrawerTrigger?.focus?.();
}

function positionPopover(popover, anchor, preferAbove = false) {
  document.body.appendChild(popover);
  if (window.matchMedia('(max-width: 820px)').matches) return;
  const rect = anchor.getBoundingClientRect();
  const width = popover.offsetWidth;
  const height = popover.offsetHeight;
  const left = Math.min(window.innerWidth - width - 12, Math.max(12, rect.right - width));
  let top = preferAbove ? rect.top - height - 10 : rect.bottom + 9;
  if (top < 12) top = rect.bottom + 9;
  if (top + height > window.innerHeight - 12) top = Math.max(12, rect.top - height - 9);
  Object.assign(popover.style, { left: `${left}px`, top: `${top}px` });
}

function closePopover({ restoreFocus = false } = {}) {
  const popover = $('.mutation-popover');
  const anchor = popover?._anchor;
  popover?.remove();
  if (restoreFocus) anchor?.focus?.();
}

function focusableElements(container) {
  return $$(FOCUSABLE_SELECTOR, container).filter((element) => {
    const style = window.getComputedStyle(element);
    return !element.hidden && element.getAttribute('aria-hidden') !== 'true'
      && style.display !== 'none' && style.visibility !== 'hidden' && element.getClientRects().length > 0;
  });
}

function trapFocus(event, container) {
  const focusable = focusableElements(container);
  if (!focusable.length) {
    event.preventDefault();
    container.focus?.();
    return;
  }
  const first = focusable[0];
  const last = focusable.at(-1);
  if (event.shiftKey && (document.activeElement === first || !container.contains(document.activeElement))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || !container.contains(document.activeElement))) {
    event.preventDefault();
    first.focus();
  }
}

async function refreshAfterMutation() {
  const [overviewResult, rankingsResult, alertsResult] = await Promise.allSettled([
    api.overview(state.filters),
    api.rankings(state.filters),
    api.alerts(state.filters),
  ]);
  const failedModules = [];
  if (overviewResult.status === 'fulfilled') {
    state.overview = overviewResult.value;
    renderMetrics();
    renderJourney();
    updateSyncTime(overviewResult.value.updated_at);
  } else {
    failedModules.push('经营指标');
    state.overview = null;
    resetMetricView('error');
    resetInsightView('error', overviewResult.reason.message);
    $('#journeyTrack').innerHTML = '';
    $('#journeyFocus').innerHTML = '';
    showJourneyState('error', '经营指标刷新失败', overviewResult.reason.message);
  }
  if (rankingsResult.status === 'fulfilled') {
    state.rankings = rankingsResult.value;
    renderRankings();
    renderSources();
  } else {
    failedModules.push('贡献榜单');
    state.rankings = null;
    $('#sourceList').innerHTML = '';
    $('#teamRanking').innerHTML = '';
    $('#contentRanking').innerHTML = '';
    showInlineState('#sourceState', 'error', rankingsResult.reason.message, () => loadDashboard({ announceResult: true }));
    showInlineState('#teamRankState', 'error', rankingsResult.reason.message, () => loadDashboard({ announceResult: true }));
    showInlineState('#contentRankState', 'error', rankingsResult.reason.message, () => loadDashboard({ announceResult: true }));
  }
  if (alertsResult.status === 'fulfilled') {
    state.alerts = alertsResult.value;
    renderAlerts();
  } else {
    failedModules.push('预警队列');
    state.alerts = null;
    renderAlertsError(alertsResult.reason);
  }
  if (failedModules.length) {
    setConnectionStatus('error', '更新待同步');
    showSyncRecovery(failedModules);
    showToast('操作已保存，但部分看板尚未同步。', 'error');
  } else {
    setConnectionStatus('ready', '数据已连接');
    hideSyncRecovery();
  }
  return failedModules;
}

async function reloadCurrentAlert() {
  if (!state.currentAlertId) return;
  const detail = await api.alert(state.currentAlertId);
  state.currentAlert = detail;
  renderDrawerDetail(detail);
}

function openClaimPopover(anchor) {
  const alert = state.currentAlert;
  if (!alert || alert.status !== 'open') return;
  closePopover();
  const popover = document.createElement('form');
  popover.className = 'mutation-popover';
  popover.setAttribute('role', 'dialog');
  popover.setAttribute('aria-modal', 'true');
  popover.setAttribute('aria-label', '分配跟进项目组');
  popover._anchor = anchor;
  const groups = ['fod', 'zod', 'sod', 'cod', 'kod'];
  popover.innerHTML = `
    <div class="popover-title">分配跟进项目</div>
    <div class="popover-sub">选择领取项目组，并确认这位客户的专项代号。</div>
    <div class="form-field"><label for="claimGroup">领取项目组</label><select id="claimGroup">${groups.map((group) => `<option value="${group}"${group === 'fod' ? ' selected' : ''}>${group} 组${group === 'fod' ? ' · 默认领取组（固定运营规则）' : ''}</option>`).join('')}</select></div>
    <div class="form-field"><label for="claimCode">推荐专项代号</label><input id="claimCode" value="${escapeHtml(recommendCode(alert))}" maxlength="32" spellcheck="false" autocomplete="off"><div class="field-note">一客一项目；代号只能使用字母、数字、下划线或连字符，并以小写“od”结尾。</div></div>
    <div class="field-error" id="claimError" role="alert"></div>
    <div class="popover-actions"><button class="btn ghost" type="button" data-cancel>取消</button><button class="btn primary" type="submit">确认分配</button></div>`;
  positionPopover(popover, anchor);
  $('[data-cancel]', popover).addEventListener('click', () => closePopover({ restoreFocus: true }));
  popover.addEventListener('submit', async (event) => {
    event.preventDefault();
    const group = $('#claimGroup', popover).value;
    const code = $('#claimCode', popover).value.trim();
    const errorNode = $('#claimError', popover);
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,29}od$/.test(code)) {
      errorNode.textContent = '专项代号格式不正确，请确认以小写“od”结尾。';
      $('#claimCode', popover).focus();
      return;
    }
    const submit = $('button[type="submit"]', popover);
    submit.disabled = true;
    submit.textContent = '正在分配…';
    errorNode.textContent = '';
    try {
      const detail = await api.claimAlert(alert.id, {
        project_group: group,
        project_code: code,
        expected_version: alert.version,
      });
      state.currentAlert = detail;
      closePopover();
      renderDrawerDetail(detail);
      showToast(`${detail.customer_key} 已分配给 ${group} 组 · ${code}`);
      announce('预警分配成功，客户时间线已同步更新。');
      await refreshAfterMutation();
    } catch (error) {
      errorNode.textContent = error.message;
      submit.disabled = false;
      submit.textContent = '确认分配';
      if (error instanceof ApiError && error.status === 409) {
        try { await reloadCurrentAlert(); } catch { /* Keep the conflict message visible. */ }
      }
    }
  });
  $('#claimGroup', popover).focus();
}

function localDateTimeMinimum() {
  const date = new Date(Date.now() + 5 * 60_000);
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

function openResultPopover(anchor, initialResult = 'continue_followup') {
  const alert = state.currentAlert;
  if (!alert || alert.status === 'open' || ['converted', 'closed'].includes(alert.status)) return;
  closePopover();
  const popover = document.createElement('form');
  popover.className = 'mutation-popover';
  popover.setAttribute('role', 'dialog');
  popover.setAttribute('aria-modal', 'true');
  popover.setAttribute('aria-label', '更新客户跟进结果');
  popover._anchor = anchor;
  popover.innerHTML = `
    <div class="popover-title">更新跟进结果</div>
    <div class="popover-sub">保存后将同步更新预警状态、版本和客户行为时间线。</div>
    <div class="result-options" role="radiogroup" aria-label="跟进结果">${FOLLOWUP_RESULTS.map((result) => `<button class="result-option${result.id === initialResult ? ' selected' : ''}" type="button" role="radio" aria-checked="${result.id === initialResult}" data-result="${result.id}"><span class="result-icon">${result.icon}</span><span><span class="result-label">${result.label}</span><span class="result-note">${result.note}</span></span><span class="result-check">✓</span></button>`).join('')}</div>
    <div class="form-field" id="callbackField"${initialResult === 'scheduled_callback' ? '' : ' hidden'}><label for="callbackAt">下次回访时间</label><input id="callbackAt" type="datetime-local" min="${localDateTimeMinimum()}"></div>
    <div class="form-field"><label for="resultNote">跟进备注（可选）</label><textarea id="resultNote" maxlength="1000" placeholder="记录客户反馈、阻塞原因或下一步约定"></textarea></div>
    <div class="field-error" id="resultError" role="alert"></div>
    <div class="popover-actions"><button class="btn ghost" type="button" data-cancel>取消</button><button class="btn primary" type="submit">保存跟进结果</button></div>`;
  positionPopover(popover, anchor, true);
  let selectedResult = initialResult;
  $$('.result-option', popover).forEach((button) => button.addEventListener('click', () => {
    selectedResult = button.dataset.result;
    $$('.result-option', popover).forEach((option) => {
      const selected = option === button;
      option.classList.toggle('selected', selected);
      option.setAttribute('aria-checked', String(selected));
    });
    $('#callbackField', popover).hidden = selectedResult !== 'scheduled_callback';
    if (selectedResult === 'scheduled_callback') $('#callbackAt', popover).focus();
  }));
  $('[data-cancel]', popover).addEventListener('click', () => closePopover({ restoreFocus: true }));
  popover.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorNode = $('#resultError', popover);
    const callbackValue = $('#callbackAt', popover).value;
    if (selectedResult === 'scheduled_callback' && !callbackValue) {
      errorNode.textContent = '预约回访需要填写下次回访时间。';
      $('#callbackAt', popover).focus();
      return;
    }
    const submit = $('button[type="submit"]', popover);
    submit.disabled = true;
    submit.textContent = '正在保存…';
    errorNode.textContent = '';
    try {
      const detail = await api.updateAlertResult(alert.id, {
        result: selectedResult,
        note: $('#resultNote', popover).value.trim() || null,
        next_followup_at: selectedResult === 'scheduled_callback' ? new Date(callbackValue).toISOString() : null,
        expected_version: alert.version,
      });
      state.currentAlert = detail;
      closePopover();
      renderDrawerDetail(detail);
      showToast(`${detail.customer_key} 的跟进结果已保存`);
      announce('跟进结果已保存，客户时间线已同步更新。');
      await refreshAfterMutation();
    } catch (error) {
      errorNode.textContent = error.message;
      submit.disabled = false;
      submit.textContent = '保存跟进结果';
      if (error instanceof ApiError && error.status === 409) {
        try { await reloadCurrentAlert(); } catch { /* Keep the conflict message visible. */ }
      }
    }
  });
  $('.result-option.selected', popover)?.focus();
}

function updateSyncTime(value) {
  const display = value ? formatDateTime(value, { short: true }) : formatDateTime(new Date(), { short: true });
  $('#syncTime').textContent = `SYNC ${display}`;
}

async function loadDashboard({ announceResult = false } = {}) {
  const canBusinessRead = state.user?.capabilities?.includes('business.read');
  const sequence = ++state.refreshSequence;
  state.requestController?.abort();
  state.alertsController?.abort();
  const controller = new AbortController();
  state.requestController = controller;
  clearDashboardDataForRefresh();
  setConnectionStatus('loading', '同步中');
  $('#refreshBtn').classList.add('spinning');
  showJourneyState('loading', '正在同步客户行为链路', '核对扫码、注册、入金和支付事件');
  showInlineState('#trendState', 'loading', '正在同步趋势');
  showInlineState('#sourceState', 'loading', '正在同步来源');
  showInlineState('#teamRankState', 'loading', '正在同步排名');
  showInlineState('#contentRankState', 'loading', '正在同步排名');
  $('#alertRows').innerHTML = canBusinessRead ? '<tr><td class="empty-row" colspan="8"><span class="loading-ring small" aria-hidden="true"></span>正在同步预警队列</td></tr>' : '<tr><td class="empty-row" colspan="8">当前角色无预警队列访问权限。</td></tr>';
  $('#retryAlerts').hidden = true;

  const results = await Promise.allSettled([
    api.overview(state.filters, { signal: controller.signal }),
    api.trend(state.filters, { signal: controller.signal }),
    api.rankings(state.filters, { signal: controller.signal }),
    canBusinessRead ? api.alerts(state.filters, { signal: controller.signal }) : Promise.resolve(null),
  ]);
  if (controller.signal.aborted || sequence !== state.refreshSequence) return null;

  const [overviewResult, trendResult, rankingsResult, alertsResult] = results;
  let failures = 0;
  if (overviewResult.status === 'fulfilled') {
    state.overview = overviewResult.value;
    renderMetrics();
    renderJourney();
    updateSyncTime(overviewResult.value.updated_at);
  } else {
    failures += 1;
    resetMetricView('error');
    resetInsightView('error', overviewResult.reason.message);
    showJourneyState('error', '客户链路同步失败', overviewResult.reason.message);
  }
  if (trendResult.status === 'fulfilled') {
    state.trend = trendResult.value;
    renderChart();
  } else {
    failures += 1;
    showInlineState('#trendState', 'error', trendResult.reason.message, () => loadDashboard());
  }
  if (rankingsResult.status === 'fulfilled') {
    state.rankings = rankingsResult.value;
    renderRankings();
    renderSources();
  } else {
    failures += 1;
    showInlineState('#sourceState', 'error', rankingsResult.reason.message, () => loadDashboard());
    showInlineState('#teamRankState', 'error', rankingsResult.reason.message, () => loadDashboard());
    showInlineState('#contentRankState', 'error', rankingsResult.reason.message, () => loadDashboard());
  }
  if (!canBusinessRead) {
    state.alerts = null;
  } else if (alertsResult.status === 'fulfilled') {
    state.alerts = alertsResult.value;
    renderAlerts();
  } else {
    failures += 1;
    renderAlertsError(alertsResult.reason);
  }

  $('#refreshBtn').classList.remove('spinning');
  if (failures === 0) {
    setConnectionStatus('ready', '数据已连接');
    hideSyncRecovery();
    if (announceResult) showToast('数据已刷新至最新状态');
  } else if (results.some((result) => result.status === 'rejected' && result.reason instanceof ApiError && result.reason.status === 403)) {
    setConnectionStatus('ready', '权限受限');
    hideSyncRecovery();
    if (announceResult) showToast('部分数据不在当前账号的授权范围内。', 'error');
  } else if (failures < 4) {
    setConnectionStatus('error', '部分数据异常');
    if (announceResult) showToast('部分数据同步失败，可在对应区域重试。', 'error');
  } else {
    setConnectionStatus('error', '连接失败');
    if (announceResult) showToast('数据服务暂时无法连接，请重试。', 'error');
  }
  return failures;
}

async function loadAlerts({ scroll = false } = {}) {
  if (!state.user?.capabilities?.includes('business.read')) {
    state.alerts = null;
    $('#alertRows').innerHTML = '<tr><td class="empty-row" colspan="8">当前角色无预警队列访问权限。</td></tr>';
    return;
  }
  state.alertsController?.abort();
  const controller = new AbortController();
  state.alertsController = controller;
  $('#alertRows').innerHTML = '<tr><td class="empty-row" colspan="8"><span class="loading-ring small" aria-hidden="true"></span>正在同步预警队列</td></tr>';
  $('#retryAlerts').hidden = true;
  if (scroll) $('#alerts').scrollIntoView({ behavior: 'smooth', block: 'start' });
  try {
    state.alerts = await api.alerts(state.filters, { signal: controller.signal });
    renderAlerts();
  } catch (error) {
    if (controller.signal.aborted) return;
    renderAlertsError(error);
  }
}

function resetFilters() {
  Object.assign(state.filters, { period: 'day', project: 'all', channel: 'all', priority: 'all', page: 1 });
  $('#periodSelect').value = 'day';
  $('#projectSelect').value = 'all';
  $('#channelSelect').value = 'all';
  syncPriorityButtons();
  loadDashboard({ announceResult: true });
}

function syncPriorityButtons() {
  $$('#priorityFilter button').forEach((button) => button.classList.toggle('active', button.dataset.priority === state.filters.priority));
}

function exportSummary() {
  if (!state.overview) {
    showToast('链路数据尚未加载，暂时无法导出。', 'error');
    return;
  }
  const rows = [
    ['范围', PERIOD_LABELS[state.filters.period]],
    ['项目组', PROJECT_LABELS[state.filters.project] || state.filters.project],
    ['渠道', CHANNEL_LABELS[state.filters.channel] || state.filters.channel],
    ...state.overview.funnel.map((step) => [step.label, step.count]),
    ['扫码至支付转化率', `${state.overview.metrics.scan_to_payment_rate}%`],
    ['待处理预警', state.overview.metrics.open_alerts],
    ['72 小时挽回金额', state.overview.metrics.recovered_amount],
    ['数据更新时间', formatDateTime(state.overview.updated_at)],
  ];
  const csv = `\ufeff${rows.map((row) => row.map((value) => `"${String(value).replaceAll('"', '""')}"`).join(',')).join('\n')}`;
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `KAI-FLOW-${state.filters.period}-${new Date().toISOString().slice(0, 10)}.csv`;
  link.click();
  URL.revokeObjectURL(url);
  showToast('经营摘要已导出');
}

function setupMetricDeck() {
  const deck = $('#metricDeck');
  const grid = $('#metricGrid');
  let metricIndex = 0;
  let wheelLock = false;
  const goToMetric = (index, behavior = 'smooth') => {
    metricIndex = Math.max(0, Math.min(3, index));
    grid.scrollTo({ left: metricIndex * grid.clientWidth, behavior });
    $$('[data-metric-page]').forEach((button, buttonIndex) => button.classList.toggle('active', buttonIndex === metricIndex));
    $('#metricPageCurrent').textContent = String(metricIndex + 1).padStart(2, '0');
  };
  deck.addEventListener('wheel', (event) => {
    if (Math.abs(event.deltaY) < Math.abs(event.deltaX) || Math.abs(event.deltaY) < 8) return;
    const direction = event.deltaY > 0 ? 1 : -1;
    if ((direction > 0 && metricIndex === 3) || (direction < 0 && metricIndex === 0)) return;
    event.preventDefault();
    if (wheelLock) return;
    wheelLock = true;
    goToMetric(metricIndex + direction);
    window.setTimeout(() => { wheelLock = false; }, 520);
  }, { passive: false });
  deck.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowRight') { event.preventDefault(); goToMetric(metricIndex + 1); }
    if (event.key === 'ArrowLeft') { event.preventDefault(); goToMetric(metricIndex - 1); }
  });
  grid.addEventListener('scroll', () => {
    const next = Math.round(grid.scrollLeft / Math.max(1, grid.clientWidth));
    if (next !== metricIndex) {
      metricIndex = next;
      $$('[data-metric-page]').forEach((button, buttonIndex) => button.classList.toggle('active', buttonIndex === metricIndex));
      $('#metricPageCurrent').textContent = String(metricIndex + 1).padStart(2, '0');
    }
  }, { passive: true });
  $$('[data-metric-page]').forEach((button) => button.addEventListener('click', () => goToMetric(Number(button.dataset.metricPage))));
  window.addEventListener('resize', () => goToMetric(metricIndex, 'auto'));
}

function setupNavigation() {
  $$('[data-scroll]').forEach((button) => button.addEventListener('click', () => {
    const target = document.getElementById(button.dataset.scroll);
    target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    $$('.topnav button').forEach((item) => item.classList.toggle('active', item.dataset.scroll === button.dataset.scroll));
    $$('.side-nav button').forEach((item) => item.classList.toggle('active', item.dataset.scroll === button.dataset.scroll));
  }));
}

function setupEvents() {
  $('#periodSelect').addEventListener('change', (event) => {
    state.filters.period = event.target.value;
    loadDashboard();
  });
  $('#projectSelect').addEventListener('change', (event) => {
    state.filters.project = event.target.value;
    loadDashboard();
  });
  $('#channelSelect').addEventListener('change', (event) => {
    state.filters.channel = event.target.value;
    loadDashboard();
  });
  $('#chartMetric').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-chart]');
    if (!button) return;
    state.chartKey = button.dataset.chart;
    $$('#chartMetric button').forEach((item) => item.classList.toggle('active', item === button));
    renderChart();
  });
  $('#priorityFilter').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-priority]');
    if (!button) return;
    state.filters.priority = button.dataset.priority;
    syncPriorityButtons();
    loadAlerts();
  });
  let searchTimer;
  $('#alertSearch').addEventListener('input', (event) => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      state.search = event.target.value;
      renderAlerts();
    }, 180);
  });
  $('#retryAlerts').addEventListener('click', () => loadAlerts());
  $('#refreshBtn').addEventListener('click', () => loadDashboard({ announceResult: true }));
  $('#retrySyncBtn').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = '正在同步…';
    const failures = await loadDashboard({ announceResult: true });
    if (failures && failures > 0) showSyncRecovery();
    button.disabled = false;
    button.textContent = '重新同步看板';
  });
  $('#exportBtn').addEventListener('click', exportSummary);
  $('#logoutBtn').addEventListener('click', async () => {
    try { await api.logout(); } finally { window.location.assign(api.loginUrl()); }
  });
  $('#focusP0Btn').addEventListener('click', () => {
    state.filters.priority = 'P0';
    syncPriorityButtons();
    loadAlerts({ scroll: true });
  });
  $('#closeDrawer').addEventListener('click', closeDrawer);
  $('#drawerBackdrop').addEventListener('click', closeDrawer);
  $('#drawerTakeBtn').addEventListener('click', (event) => {
    if (state.currentAlert?.status === 'open') openClaimPopover(event.currentTarget);
    else openResultPopover(event.currentTarget);
  });
  $('#markIgnoreBtn').addEventListener('click', (event) => openResultPopover(event.currentTarget, 'closed'));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Tab') {
      const popover = $('.mutation-popover');
      const drawer = $('#detailDrawer');
      const activeLayer = popover || (drawer.classList.contains('open') ? drawer : null);
      if (activeLayer) trapFocus(event, activeLayer);
      return;
    }
    if (event.key !== 'Escape') return;
    if ($('.mutation-popover')) closePopover({ restoreFocus: true });
    else if ($('#detailDrawer').classList.contains('open')) closeDrawer();
  });
  document.addEventListener('pointerdown', (event) => {
    const popover = $('.mutation-popover');
    if (!popover || popover.contains(event.target) || event.target === popover._anchor || popover._anchor?.contains?.(event.target)) return;
    closePopover();
  });
}

async function init() {
  setupMetricDeck();
  setupNavigation();
  setupEvents();
  try {
    state.user = await api.me();
    $('#currentUser').textContent = `${state.user.display_name} · ${state.user.roles.join(', ')}`;
    $('#logoutBtn').hidden = false;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      window.location.assign(api.loginUrl());
      return;
    }
    showToast('无法确认登录状态，请稍后重试。', 'error');
    return;
  }
  if (state.user.capabilities.includes('security.manage') && !state.user.capabilities.includes('aggregate.read')) {
    setConnectionStatus('ready', '安全管理');
    $('#journeyState').textContent = '安全管理员不访问客户经营数据。';
    $('#journeyState').classList.add('visible');
    $('#alertRows').innerHTML = '<tr><td class="empty-row" colspan="8">安全管理角色不展示客户数据。</td></tr>';
    return;
  }
  loadDashboard();
}

init();
