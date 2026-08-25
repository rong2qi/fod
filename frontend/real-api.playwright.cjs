/* eslint-disable no-console */
// Run against a live FOD app: FOD_BASE_URL=http://127.0.0.1:8000 node frontend/real-api.playwright.cjs

const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright');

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

async function main() {
  const baseUrl = process.env.FOD_BASE_URL || 'http://127.0.0.1:8000/';
  const executablePath = browserExecutable();
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const consoleErrors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => consoleErrors.push(error.message));

  try {
    await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    await page.locator('#dataStatus').filter({ hasText: '数据已连接' }).waitFor();
    assert.notEqual((await page.locator('#metricPaid').textContent()).trim(), '—');
    assert.match(await page.locator('#teamRanking').textContent(), /zod/i);

    // This catches regressions where UI channel codes diverge from stored values.
    await page.selectOption('#channelSelect', '视频号');
    await page.locator('#dataStatus').filter({ hasText: '数据已连接' }).waitFor();
    assert.equal(await page.locator('#journeyState').evaluate((node) => node.classList.contains('visible')), false);
    const sourceConsistency = await page.evaluate(async () => {
      const query = new URLSearchParams({ period: 'day', project_group: 'zod', channel: '视频号' });
      const read = async (path) => {
        const response = await fetch(`./api/v1/${path}`);
        if (!response.ok) throw new Error(`${path} failed: ${response.status}`);
        return response.json();
      };
      const [overview, trend, rankings, alerts] = await Promise.all([
        read(`dashboard/overview?${query}`),
        read(`dashboard/trend?${query}&days=7`),
        read(`rankings?${query}`),
        read('alerts?source_project_group=zod&channel=%E8%A7%86%E9%A2%91%E5%8F%B7&page_size=100'),
      ]);
      return { overview, trend, rankings, alerts };
    });
    const activeSourceAlerts = sourceConsistency.alerts.items.filter((item) => (
      ['open', 'claimed', 'waiting_feedback', 'scheduled_callback'].includes(item.status)
    ));
    const trendAlerts = sourceConsistency.trend.series.find((series) => series.key === 'alerts');
    assert.equal(sourceConsistency.overview.metrics.open_alerts, activeSourceAlerts.length);
    assert.equal(trendAlerts.points.reduce((total, point) => total + point.value, 0), sourceConsistency.alerts.total);
    assert.ok(sourceConsistency.rankings.project_groups.some((row) => row.name === 'zod'));
    await page.selectOption('#channelSelect', 'all');
    await page.locator('#dataStatus').filter({ hasText: '数据已连接' }).waitFor();

    const openAction = page.locator('[data-alert-action]').filter({ hasText: '领取跟进' }).first();
    assert.equal(await openAction.count(), 1, 'expected at least one open alert');
    const alertId = await openAction.getAttribute('data-alert-action');
    await openAction.click();
    await page.locator('.mutation-popover').waitFor();
    const projectCode = await page.locator('#claimCode').inputValue();
    assert.match(projectCode, /od$/);
    await page.locator('.mutation-popover button[type="submit"]').click();
    await page.locator('#drawerTakeBtn').filter({ hasText: '更新跟进结果' }).waitFor();

    await page.locator('#drawerTakeBtn').click();
    await page.locator('[data-result="converted"]').click();
    await page.locator('.mutation-popover button[type="submit"]').click();
    await page.locator('#drawerTakeBtn').filter({ hasText: '跟进已结束' }).waitFor();

    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.locator('#dataStatus').filter({ hasText: '数据已连接' }).waitFor();
    const persistedRow = page.locator(`[data-alert="${alertId}"]`);
    await persistedRow.waitFor();
    assert.match(await persistedRow.textContent(), /已转化/);
    const detail = await page.evaluate(async (id) => {
      const response = await fetch(`./api/v1/alerts/${encodeURIComponent(id)}`);
      if (!response.ok) throw new Error(`detail request failed: ${response.status}`);
      return response.json();
    }, alertId);
    assert.equal(detail.status, 'converted');
    assert.ok(detail.timeline.some((item) => item.key === 'claim'));
    assert.ok(detail.timeline.some((item) => item.key === 'converted'));
    assert.deepEqual(consoleErrors, []);
    console.log(`Real API browser flow passed: ${alertId} -> ${detail.status}`);
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
