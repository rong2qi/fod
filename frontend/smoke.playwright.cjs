/* eslint-disable no-console */
// Run from the repository root with: node frontend/smoke.playwright.cjs
// Optional: PLAYWRIGHT_EXECUTABLE_PATH=/path/to/chrome node frontend/smoke.playwright.cjs

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

const FRONTEND_DIR = __dirname;
const STATIC_FILES = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/auth/login', ['index.html', 'text/html; charset=utf-8']],
  ['/index.html', ['index.html', 'text/html; charset=utf-8']],
  ['/styles.css', ['styles.css', 'text/css; charset=utf-8']],
  ['/app.js', ['app.js', 'text/javascript; charset=utf-8']],
  ['/api.js', ['api.js', 'text/javascript; charset=utf-8']],
]);

function browserExecutable() {
  const candidates = [
    process.env.PLAYWRIGHT_EXECUTABLE_PATH,
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  ].filter(Boolean);
  return candidates.find((candidate) => fs.existsSync(candidate));
}

function startStaticServer() {
  const server = http.createServer((request, response) => {
    const pathname = new URL(request.url, 'http://127.0.0.1').pathname;
    const entry = STATIC_FILES.get(pathname);
    if (!entry) {
      response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('Not found');
      return;
    }
    const [fileName, contentType] = entry;
    response.writeHead(200, { 'Content-Type': contentType, 'Cache-Control': 'no-store' });
    fs.createReadStream(path.join(FRONTEND_DIR, fileName)).pipe(response);
  });
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${address.port}/` });
    });
  });
}

function normalOverview() {
  return {
    period: 'day',
    timezone: 'Asia/Shanghai',
    updated_at: '2026-08-19T02:00:00Z',
    funnel: [
      { key: 'poster_scan', label: '海报扫码', count: 120, step_conversion_rate: 100, overall_conversion_rate: 100, dropoff_count: 0 },
      { key: 'register', label: '完成注册', count: 80, step_conversion_rate: 66.7, overall_conversion_rate: 66.7, dropoff_count: 40 },
      { key: 'deposit', label: '完成入金', count: 48, step_conversion_rate: 60, overall_conversion_rate: 40, dropoff_count: 32 },
      { key: 'paid', label: '支付成功', count: 31, step_conversion_rate: 64.6, overall_conversion_rate: 25.8, dropoff_count: 17 },
    ],
    metrics: {
      paid_customers: 31,
      scan_to_payment_rate: 25.8,
      open_alerts: 1,
      p0_alerts: 1,
      recovered_amount: 2680,
      recovery_rate: 50,
    },
    comparisons: {
      paid_customers_delta: 10,
      scan_to_payment_rate_delta: 2.3,
      open_alerts_delta: -5,
      recovered_amount_delta: 12,
    },
  };
}

function emptyOverview() {
  const overview = normalOverview();
  overview.funnel = overview.funnel.map((step) => ({
    ...step,
    count: 0,
    step_conversion_rate: 0,
    overall_conversion_rate: 0,
    dropoff_count: 0,
  }));
  overview.metrics = {
    paid_customers: 0,
    scan_to_payment_rate: 0,
    open_alerts: 0,
    p0_alerts: 0,
    recovered_amount: 0,
    recovery_rate: 0,
  };
  return overview;
}

function normalTrend(empty = false) {
  const value = (amount) => empty ? 0 : amount;
  return {
    period: 'day',
    timezone: 'Asia/Shanghai',
    series: [
      { key: 'payments', label: '支付客户', points: [{ date: '2026-08-17', value: value(22) }, { date: '2026-08-18', value: value(25) }, { date: '2026-08-19', value: value(31) }] },
      { key: 'registrations', label: '注册客户', points: [{ date: '2026-08-17', value: value(58) }, { date: '2026-08-18', value: value(67) }, { date: '2026-08-19', value: value(80) }] },
      { key: 'alerts', label: '新增预警', points: [{ date: '2026-08-17', value: value(5) }, { date: '2026-08-18', value: value(3) }, { date: '2026-08-19', value: value(2) }] },
    ],
  };
}

function rankings(empty = false) {
  if (empty) return { period: 'day', project_groups: [], contents: [], channels: [] };
  return {
    period: 'day',
    project_groups: [
      { rank: 1, name: 'zod', conversion_rate: 32, revenue: 22000, is_champion: true },
      { rank: 2, name: 'fod', conversion_rate: 27, revenue: 18000, is_champion: false },
    ],
    contents: [{ rank: 1, name: 'flow-poster-01', conversion_rate: 31, revenue: 12000, is_champion: true }],
    channels: [{ rank: 1, name: '视频号', conversion_rate: 29, revenue: 15000, is_champion: true }],
  };
}

function alertRecord(status = 'open') {
  const claimed = status !== 'open';
  return {
    id: 'a1',
    customer_key: 'cus_focus_001',
    alert_type: 'payment_failed',
    reason: '支付失败后仍未完成',
    priority: 'P0',
    status,
    score: 96,
    source_name: '视频号',
    amount: 2680,
    currency: 'CNY',
    project_group: claimed ? 'fod' : null,
    project_code: claimed ? 'pay-001od' : null,
    recommended_project_code: 'pay-001od',
    claimed_by: claimed ? 'smoke' : null,
    next_followup_at: null,
    version: claimed ? 2 : 1,
    created_at: '2026-08-19T01:00:00Z',
    updated_at: '2026-08-19T01:00:00Z',
    timeline: [{
      kind: 'customer_event', key: 'payment_failed', label: '支付失败',
      occurred_at: '2026-08-19T01:00:00Z', note: '支付通道超时', amount: 2680, currency: 'CNY',
    }],
  };
}

const RESULT_STATUS = {
  continue_followup: 'claimed',
  waiting_feedback: 'waiting_feedback',
  scheduled_callback: 'scheduled_callback',
  converted: 'converted',
  closed: 'closed',
};

function apiController({ mode = 'normal', delay = 0, alertStatus = 'open', failRefreshAfterMutation = false, profile, meStatus = 200, forbiddenPath = null } = {}) {
  return {
    mode,
    delay,
    failAll: false,
    failRefreshAfterMutation,
    refreshFailurePending: false,
    alert: alertRecord(alertStatus),
    mutations: [],
    requests: [],
    profile: profile || { id: 'smoke-user', email: 'smoke@example.test', display_name: 'Smoke Operator', roles: ['ops_admin'], capabilities: ['aggregate.read', 'business.read', 'business.write'], csrf_token: 'smoke-csrf' },
    meStatus,
    forbiddenPath,
  };
}

async function fulfillJson(route, status, payload) {
  await route.fulfill({ status, contentType: 'application/json; charset=utf-8', body: JSON.stringify(payload) });
}

function installApi(page, controller) {
  const apiRoute = page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    controller.requests.push({
      method: request.method(),
      pathname: url.pathname,
      query: Object.fromEntries(url.searchParams),
    });
    if (controller.delay) await new Promise((resolve) => setTimeout(resolve, controller.delay));
    if (controller.failAll) {
      await fulfillJson(route, 503, { error: { code: 'service_down', message: '服务暂不可用，请稍后重试。' } });
      return;
    }

    if (url.pathname.endsWith('/auth/me')) {
      await fulfillJson(route, controller.meStatus, controller.meStatus === 200 ? controller.profile : { error: { code: 'authentication_required', message: '需要登录' } });
      return;
    }

    if (controller.forbiddenPath && url.pathname.endsWith(controller.forbiddenPath)) {
      await fulfillJson(route, 403, { error: { code: 'permission_denied', message: '当前账号没有此操作权限' } });
      return;
    }

    if (controller.refreshFailurePending && url.pathname.endsWith('/rankings')) {
      controller.refreshFailurePending = false;
      await fulfillJson(route, 503, { error: { code: 'ranking_refresh_failed', message: '榜单刷新失败' } });
      return;
    }

    if (url.pathname.endsWith('/dashboard/overview')) {
      await fulfillJson(route, 200, controller.mode === 'empty' ? emptyOverview() : normalOverview());
      return;
    }
    if (url.pathname.endsWith('/dashboard/trend')) {
      await fulfillJson(route, 200, normalTrend(controller.mode === 'empty'));
      return;
    }
    if (url.pathname.endsWith('/rankings')) {
      await fulfillJson(route, 200, rankings(controller.mode === 'empty'));
      return;
    }
    if (url.pathname.endsWith('/alerts/a1/claim') && request.method() === 'POST') {
      const payload = request.postDataJSON();
      controller.mutations.push({ kind: 'claim', payload });
      controller.alert = {
        ...controller.alert,
        status: 'claimed',
        project_group: payload.project_group,
        project_code: payload.project_code,
        claimed_by: 'smoke',
        version: controller.alert.version + 1,
        timeline: [...controller.alert.timeline, {
          kind: 'claim', key: 'claim', label: '领取跟进', occurred_at: '2026-08-19T02:00:00Z',
          note: `${payload.project_group} · ${payload.project_code}`, amount: null, currency: null,
        }],
      };
      if (controller.failRefreshAfterMutation) controller.refreshFailurePending = true;
      await fulfillJson(route, 200, controller.alert);
      return;
    }
    if (url.pathname.endsWith('/alerts/a1/result') && request.method() === 'PATCH') {
      const payload = request.postDataJSON();
      controller.mutations.push({ kind: 'result', payload });
      controller.alert = {
        ...controller.alert,
        status: RESULT_STATUS[payload.result],
        next_followup_at: payload.next_followup_at,
        version: controller.alert.version + 1,
        timeline: [...controller.alert.timeline, {
          kind: 'followup', key: payload.result, label: payload.result, occurred_at: '2026-08-19T03:00:00Z',
          note: payload.note, amount: null, currency: null,
        }],
      };
      await fulfillJson(route, 200, controller.alert);
      return;
    }
    if (url.pathname.endsWith('/alerts/a1')) {
      await fulfillJson(route, 200, controller.alert);
      return;
    }
    if (url.pathname.endsWith('/alerts')) {
      const items = controller.mode === 'empty' ? [] : [controller.alert];
      await fulfillJson(route, 200, { items, total: items.length, page: 1, page_size: 50 });
      return;
    }
    await fulfillJson(route, 404, { error: { code: 'not_found', message: 'Not found' } });
  });
  const logoutRoute = page.route('**/auth/logout', async (route) => {
    controller.requests.push({ method: route.request().method(), pathname: new URL(route.request().url()).pathname, csrf: route.request().headers()['x-csrf-token'] });
    await route.fulfill({ status: 204 });
  });
  return Promise.all([apiRoute, logoutRoute]);
}

async function waitConnected(page) {
  await page.waitForFunction(() => document.querySelector('#dataStatus')?.textContent.includes('数据已连接'));
}

async function openPage(browser, baseUrl, controller, viewport = { width: 1280, height: 900 }) {
  const page = await browser.newPage({ viewport });
  await installApi(page, controller);
  await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  return page;
}

async function testStates(browser, baseUrl) {
  const controller = apiController({ delay: 550 });
  const page = await openPage(browser, baseUrl, controller);
  await page.waitForFunction(() => document.querySelector('#dataStatus')?.textContent.includes('同步中'));
  assert.match(await page.locator('#journeyState').innerText(), /正在同步客户行为链路/);
  assert.match(await page.locator('#alertRows').innerText(), /正在同步预警队列/);
  assert.equal(await page.locator('#metricPaid').innerText(), '—');
  await waitConnected(page);

  controller.delay = 0;
  controller.mode = 'empty';
  await page.locator('#refreshBtn').click();
  await waitConnected(page);
  assert.match(await page.locator('#journeyState').innerText(), /当前筛选暂无链路数据/);
  assert.match(await page.locator('#trendState').innerText(), /当前范围暂无趋势数据/);
  assert.match(await page.locator('#alertRows').innerText(), /当前筛选暂无预警/);

  controller.mode = 'normal';
  controller.failAll = true;
  await page.locator('#refreshBtn').click();
  await page.waitForFunction(() => document.querySelector('#dataStatus')?.textContent.includes('连接失败'));
  assert.match(await page.locator('#journeyState').innerText(), /服务暂不可用，请稍后重试/);
  assert.equal(await page.locator('#metricPaid').innerText(), '—');
  assert.match(await page.locator('#aiFinding').innerText(), /暂不展示上一范围/);

  controller.failAll = false;
  await page.locator('#retryJourney').click();
  await waitConnected(page);
  assert.equal(await page.locator('#metricPaid').innerText(), '31');

  controller.requests.length = 0;
  await page.selectOption('#channelSelect', '视频号');
  await waitConnected(page);
  const overviewRequest = controller.requests.find((request) => request.pathname.endsWith('/dashboard/overview'));
  assert.equal(overviewRequest.query.channel, '视频号');
  await page.close();
  console.log('✓ loading / empty / error / retry');
}

async function testClaimAndRecovery(browser, baseUrl) {
  const controller = apiController({ failRefreshAfterMutation: true });
  const page = await openPage(browser, baseUrl, controller);
  await waitConnected(page);
  await page.locator('[data-alert-action="a1"]').click();
  await page.locator('#claimGroup').waitFor();
  await page.locator('.mutation-popover button[type="submit"]').click();
  await page.locator('.mutation-popover').waitFor({ state: 'detached' });
  await page.locator('#syncRecovery').waitFor({ state: 'visible' });
  assert.match(await page.locator('#syncRecovery').innerText(), /操作已保存/);
  assert.equal(controller.mutations[0].payload.project_group, 'fod');
  assert.equal(controller.mutations[0].payload.expected_version, 1);

  await page.locator('#retrySyncBtn').click();
  await page.locator('#syncRecovery').waitFor({ state: 'hidden' });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await waitConnected(page);
  assert.match(await page.locator('tr[data-alert="a1"]').innerText(), /fod 组/);
  assert.match(await page.locator('tr[data-alert="a1"]').innerText(), /跟进中/);
  await page.close();
  console.log('✓ claim / failed refresh recovery / reload persistence');
}

async function testFollowupResults(browser, baseUrl) {
  const expectedLabels = {
    continue_followup: '跟进中',
    waiting_feedback: '等待反馈',
    scheduled_callback: '待回访',
    converted: '已转化',
    closed: '已关闭',
  };

  for (const result of Object.keys(RESULT_STATUS)) {
    const controller = apiController({ alertStatus: 'claimed' });
    const page = await openPage(browser, baseUrl, controller, { width: 1024, height: 900 });
    await waitConnected(page);
    await page.locator('[data-alert-action="a1"]').click();
    await page.locator('#drawerTakeBtn').waitFor();
    await page.waitForFunction(() => {
      const button = document.querySelector('#drawerTakeBtn');
      return button && !button.disabled && button.textContent.includes('更新跟进结果');
    });

    await page.locator('#drawerTakeBtn').focus();
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement?.id), 'closeDrawer');

    await page.locator('#drawerTakeBtn').click();
    await page.locator('.mutation-popover').waitFor();
    assert.equal(await page.locator('.result-option').count(), 5);
    await page.locator(`[data-result="${result}"]`).click();
    if (result === 'scheduled_callback') await page.locator('#callbackAt').fill('2099-08-20T10:00');
    await page.locator('#resultNote').fill(`smoke-${result}`);
    await page.locator('.mutation-popover button[type="submit"]').click();
    await page.locator('.mutation-popover').waitFor({ state: 'detached' });
    assert.equal(controller.mutations[0].payload.result, result);
    assert.equal(controller.mutations[0].payload.expected_version, 2);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitConnected(page);
    assert.match(await page.locator('tr[data-alert="a1"]').innerText(), new RegExp(expectedLabels[result]));
    await page.close();
  }
  console.log('✓ five follow-up results / reload persistence / drawer focus trap');
}

async function testResponsive(browser, baseUrl) {
  for (const width of [1600, 1440, 1280, 1024, 768]) {
    const controller = apiController();
    const page = await openPage(browser, baseUrl, controller, { width, height: 900 });
    await waitConnected(page);
    const layout = await page.evaluate(() => {
      const insight = document.querySelector('.insight-panel').getBoundingClientRect();
      const controls = [
        '#refreshBtn', '#periodSelect', '#projectSelect', '#channelSelect', '#exportBtn',
        '#priorityFilter button', '#alertSearch', '[data-alert-action]',
      ].flatMap((selector) => [...document.querySelectorAll(selector)])
        .filter((element) => getComputedStyle(element).display !== 'none')
        .map((element) => element.getBoundingClientRect().height);
      return {
        overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        insightWidth: insight.width,
        minimumControlHeight: Math.min(...controls),
      };
    });
    assert.equal(layout.overflow, 0, `${width}px has page-level horizontal overflow`);
    if (width === 1280) assert.ok(layout.insightWidth >= 300, `1280px AI panel is ${layout.insightWidth}px`);
    if (width === 768) assert.ok(layout.minimumControlHeight >= 44, `768px control is ${layout.minimumControlHeight}px high`);
    await page.close();
  }
  console.log('✓ responsive 1600 / 1440 / 1280 / 1024 / 768');
}

async function testAuthCapabilities(browser, baseUrl) {
  const viewer = apiController({ profile: { id: 'viewer', email: 'viewer@example.test', display_name: 'Viewer', roles: ['viewer'], capabilities: ['aggregate.read'], csrf_token: 'viewer-csrf' } });
  const viewerPage = await openPage(browser, baseUrl, viewer);
  await waitConnected(viewerPage);
  assert.equal(viewer.requests.some((item) => item.pathname?.endsWith('/alerts')), false);
  assert.equal(await viewerPage.locator('[data-alert-action]').count(), 0);
  await viewerPage.close();
  const admin = apiController({ profile: { id: 'admin', email: 'admin@example.test', display_name: 'Admin', roles: ['app_admin'], capabilities: ['security.manage'], csrf_token: 'admin-csrf' } });
  const adminPage = await openPage(browser, baseUrl, admin);
  await adminPage.locator('#dataStatus').filter({ hasText: '安全管理' }).waitFor();
  assert.equal(admin.requests.filter((item) => item.pathname?.includes('/api/v1/') && !item.pathname.endsWith('/auth/me')).length, 0);
  await adminPage.close();
  const denied = apiController({ meStatus: 401 });
  const deniedPage = await openPage(browser, baseUrl, denied);
  await deniedPage.waitForTimeout(300);
  assert.match(deniedPage.url(), /\/auth\/login$/);
  await deniedPage.close();
  console.log('✓ auth redirect / viewer scope / app-admin empty state');
}

async function testAuthorizationFailureAndLogout(browser, baseUrl) {
  const forbidden = apiController({ forbiddenPath: '/alerts' });
  const forbiddenPage = await openPage(browser, baseUrl, forbidden);
  await forbiddenPage.waitForFunction(() => document.querySelector('#dataStatus')?.textContent.includes('权限受限'));
  assert.match(await forbiddenPage.locator('#dataStatus').innerText(), /权限受限/);
  assert.doesNotMatch(await forbiddenPage.locator('#dataStatus').innerText(), /连接失败/);
  await forbiddenPage.close();

  const logout = apiController();
  const logoutPage = await openPage(browser, baseUrl, logout);
  await waitConnected(logoutPage);
  await logoutPage.locator('#logoutBtn').click();
  await logoutPage.waitForURL(/\/auth\/login$/);
  const logoutRequest = logout.requests.find((item) => item.pathname === '/auth/logout');
  assert.deepEqual(logoutRequest, { method: 'POST', pathname: '/auth/logout', csrf: 'smoke-csrf' });
  await logoutPage.close();
  console.log('✓ 403 authorization state / logout CSRF token / auth redirect');
}

(async () => {
  const { server, baseUrl } = await startStaticServer();
  const executablePath = browserExecutable();
  const launchOptions = { headless: true, ...(executablePath ? { executablePath } : {}) };
  let browser;
  try {
    browser = await chromium.launch(launchOptions);
    await testStates(browser, baseUrl);
    await testClaimAndRecovery(browser, baseUrl);
    await testFollowupResults(browser, baseUrl);
    await testResponsive(browser, baseUrl);
    await testAuthCapabilities(browser, baseUrl);
    await testAuthorizationFailureAndLogout(browser, baseUrl);
    console.log('All frontend smoke checks passed.');
  } finally {
    await browser?.close();
    await new Promise((resolve) => server.close(resolve));
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
