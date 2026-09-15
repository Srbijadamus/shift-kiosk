/* Offline browser regression: all HTTP/WebSocket traffic is replaced with fixtures.
   Run validate_dashboard.py --output <dir> first; requires local Playwright + Edge. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const output = process.argv[2];
assert(output, 'Pass the directory containing extracted dashboard.html');
const html = fs.readFileSync(path.join(output, 'dashboard.html'), 'utf8');
const today = new Date().toISOString().slice(0, 10);
const statuses = ['ACTIVE', 'SICK', 'DONE', 'EMERGENCY', 'NOT_CHECKED_IN', 'PAUSE'];
const agents = statuses.map((status, i) => ({
  agent_id: i + 1, id: i + 1, full_name: `Test Agent ${i + 1}`,
  team_leader: i < 3 ? 'Team North' : 'Team South', attendance_status: status,
  employee_id: `TEST${i + 1}`, windows_username: `test${i + 1}`, location: 'Test City',
  active: true, emergency_acked: false, status_log_id: 104,
  checkin_time: status === 'NOT_CHECKED_IN' ? null : `${today}T08:00:00`,
  checkout_time: status === 'DONE' ? `${today}T16:00:00` : null,
  minutes_on_shift: 480, work_location: 'WIC', status_note: 'Fixture note',
}));
const center = {
  id: 1, city: 'Test City', name: 'Test City', location: 'TEST-001', address: 'Test Street 1',
  monday: '09:00 - 17:00', tuesday: '09:00 - 17:00', wednesday: '09:00 - 17:00',
  thursday: '09:00 - 17:00', friday: '08:00 - 13:00', saturday: 'Closed', sunday: 'Closed',
};
const assignment = {
  name: 'Test Agent 1', team_leader: 'Team North', actual_wic_center_id: 1,
  actual_work_location: 'WIC', checkin: `${today}T08:00:00`, checkout: null,
  pause_minutes: 15, status: 'ON_SHIFT',
};
const summary = [{ full_name: 'Test Agent 1', team_leader: 'Team North', work_date: today,
  shift_start: `${today}T08:00:00`, shift_end: null, is_ongoing: true, duration_minutes: 180 }];
const worked = [{ full_name: 'Test Agent 1', team_leader: 'Team North', days_worked: 3,
  total_hours: 24, avg_hours_day: 8, auto_logouts: 1 }];
const logout = ['SELF', 'MANUAL', 'AUTO', 'OPEN'].map((type, i) => ({
  full_name: `Test Agent ${i + 1}`, team_leader: 'Team North', wic_center: 'Test City',
  date: today, check_in: `${today}T08:00:00`, check_out: type === 'OPEN' ? null : `${today}T16:00:00`,
  minutes_worked: 480, logout_type: type, closed_by: type === 'MANUAL' ? 'Supervisor' : '',
}));
const wicReport = [{ full_name: 'Test Agent 1', team_leader: 'Team North', center_name: 'Test City',
  event_date: today, arrival_ts: `${today}T08:00:00`, departure_ts: null, worked_minutes: 180, pause_minutes: 15 }];
const coverage = { wic: center, date: today, hours_str: '09:00 - 17:00',
  agents: [{ ...agents[0], covered: true, wic_open: '09:00', wic_close: '17:00' }] };
const bodies = {
  live: 'liveBody', summary: 'summaryBody', worked: 'workedBody', audit: 'auditBody',
  import: 'agentListBody', wic: 'wicCoverageBody', wicagents: 'wicAgentsBody', wicreport: 'wicRptBody',
};

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  const errors = [];
  const writes = [];
  const reads = [];
  let failWrite = false;
  let options = [{ id: 1, name: 'Test City', role: 'MAIN' }];
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
  await context.addInitScript(() => {
    window.testIntervals = [];
    const schedule = window.setInterval;
    window.setInterval = (callback, delay, ...args) => {
      window.testIntervals.push({ callback, delay });
      return schedule(callback, delay, ...args);
    };
    window.testExports = [];
    window.open = url => { window.testExports.push(url); return null; };
    window.WebSocket = class {
      constructor() { window.testSocket = this; setTimeout(() => this.onopen?.(), 20); }
      close() { this.onclose?.(); }
      send() {}
    };
  });
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    assert.equal(url.hostname, '127.0.0.1', 'No external requests allowed');
    if (url.pathname === '/dashboard') return route.fulfill({ contentType: 'text/html', body: html });
    if (request.method() !== 'GET') {
      writes.push({ url: url.pathname, method: request.method(), body: request.postData() });
      if (failWrite) return route.fulfill({ status: 503, body: 'Fixture unavailable' });
      return route.fulfill({ json: url.pathname === '/api/import-agents'
        ? { inserted: 1, updated: 2, skipped: 0, errors: ['Fixture warning'] } : { success: true } });
    }
    reads.push(url.pathname);
    const responses = {
      '/api/session': { token: 'fixture-session-token' }, '/api/attendance': agents,
      '/api/teams': ['Team North', 'Team South'], '/api/agents': agents,
      '/api/summary': summary, '/api/worked-report': worked, '/api/logout-audit': logout,
      '/api/audit-log': [{ agent_full_name: 'Test Agent 1', performed_at: `${today}T08:00:00`,
        action: 'MANUAL_CHECKIN', performed_by: 'Supervisor', note: 'Fixture note' }],
      '/api/wic-centers': [center], '/api/wic-coverage': coverage,
      '/api/wic-agents': [{ ...center, hours: ['Mon - Fri 09:00 - 17:00'],
        main: [assignment], backup: [{ ...assignment, name: 'Test Backup', actual_wic_center_id: null }],
        regional: [{ ...assignment, name: 'Test Regional', actual_wic_center_id: 2 }] }],
      '/api/wic-attendance': wicReport, '/api/agent-location-options': { wic_centers: options },
    };
    assert(Object.hasOwn(responses, url.pathname), `Unexpected GET ${url.pathname}`);
    await route.fulfill({ json: responses[url.pathname] });
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  const visible = selector => page.locator(selector).isVisible();
  async function tab(name) {
    if (page.viewportSize().width <= 900) await page.click('#menuBtn');
    await page.click(`#tab-btn-${name}`);
    await page.waitForSelector(`#tab-${name}.active`);
    if (name === 'wic') {
      await page.selectOption('#wicSelect', '1');
      await page.click('#tab-wic button.btn-primary');
    }
    await page.waitForFunction(id => document.getElementById(id).children.length > 0, bodies[name]);
    assert.equal(await page.locator('.tab.active').getAttribute('id'), `tab-btn-${name}`);
    assert.equal(await page.locator('.tab-content.active').count(), 1);
    assert.equal(await page.locator('#topbarTitle').textContent(), await page.locator('#pageTitle').textContent());
  }
  async function fit(selector) {
    const rect = await page.locator(selector).first().boundingBox();
    assert(rect, `${selector} not visible`);
    assert(rect.x >= -1 && rect.x + rect.width <= page.viewportSize().width + 1,
      `${selector} overflows viewport: ${JSON.stringify(rect)}`);
  }
  try {
    await page.goto('http://127.0.0.1:7999/dashboard');
    await page.waitForFunction(() => document.querySelectorAll('#liveBody tr').length === 6);
    assert.equal(await page.locator('.sidebar').evaluate(el => el.getBoundingClientRect().width), 248);
    assert.equal(await page.locator('.sidebar .tab').count(), 8);
    assert.equal(await page.locator('#clock').count(), 1);
    assert.equal(await visible('#err-toast'), false);
    assert.equal(await page.locator('#cnt-on').textContent(), '1');
    assert.equal(await page.locator('#liveBody td').first().evaluate(el => getComputedStyle(el).fontSize), '12px');

    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 1440 ? 1000 : 844 });
      for (const theme of ['light', 'dark']) {
        await page.click(theme === 'light' ? '#btnLight' : '#btnDark');
        for (const lang of ['en', 'de']) {
          await page.click(lang === 'de' ? '#btnDE' : '#btnEN');
          for (const name of Object.keys(bodies)) {
            await tab(name);
            assert.equal(await page.locator('html').getAttribute('lang'), lang);
            await fit('.app-column');
            await fit('.tab-content.active .toolbar');
            await fit(`#tab-${name} .table-wrap`);
            assert.equal(await page.locator('.sidebar').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(14, 17, 26)');
            assert.equal(await page.locator('.page-scroll').evaluate(el => el.scrollWidth <= el.clientWidth), true,
              `Page overflow: ${width}/${theme}/${lang}/${name}`);
            const missing = await page.locator('[data-i18n]').evaluateAll(elements =>
              elements.filter(el => el.textContent.startsWith('[')).map(el => el.dataset.i18n));
            assert.deepEqual(missing, []);
            if (lang === 'en') await page.screenshot({ path: path.join(output, `${width}-${theme}-${name}.png`) });
          }
        }
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.click('#btnEN');
    await tab('live');
    await page.click('#collapseBtn');
    assert.equal(await page.locator('.sidebar').evaluate(el => el.getBoundingClientRect().width < 249), true);
    await page.waitForFunction(() => document.querySelector('.sidebar').getBoundingClientRect().width === 64);
    assert.equal(await page.locator('#collapseBtn').getAttribute('aria-label'), 'Expand sidebar');
    await page.click('#collapseBtn');

    await page.click('[data-status="ACTIVE"]');
    assert.equal(await page.locator('#liveBody tr').count(), 1);
    assert.equal(await page.locator('[data-status="ACTIVE"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await visible('#emerg-banner'), true, 'Emergency must remain visible through filters');
    await page.selectOption('#statusFilter', '');
    await page.selectOption('#tlFilter', 'Team North');
    await page.fill('#agentFilter', 'Agent 2');
    assert.equal(await page.locator('#liveBody tr').count(), 1);
    await page.fill('#agentFilter', 'No match');
    assert.equal(await page.locator('#liveBody').textContent(), 'No data');
    await page.fill('#agentFilter', '');
    await page.selectOption('#tlFilter', '');
    await page.click('#muteBtn');
    assert.equal(await page.locator('#muteBtn').getAttribute('aria-pressed'), 'true');
    await page.click('#refreshBtn');
    await page.evaluate(() => window.testSocket.onmessage({ data: JSON.stringify({ agents: [{ ...allAgents[0], full_name: 'WS Fixture' }] }) }));
    assert.match(await page.locator('#liveBody').textContent(), /WS Fixture/);
    await page.click('#refreshBtn');
    await page.waitForFunction(() => document.querySelectorAll('#liveBody tr').length === 6);
    const attendanceReads = reads.filter(url => url === '/api/attendance').length;
    await page.evaluate(() => window.testIntervals.find(timer => timer.delay === 60000).callback());
    await page.waitForTimeout(100);
    assert(reads.filter(url => url === '/api/attendance').length > attendanceReads, '60-second polling must remain wired');
    assert(await page.evaluate(() => window.testIntervals.some(timer => timer.delay === 25200000)), '7-hour token refresh must remain wired');
    await page.evaluate(() => window.testSocket.onclose());
    assert.equal(await visible('#reconnect-banner'), true);
    await page.waitForFunction(() => document.getElementById('reconnect-banner').style.display === 'none');

    // Real click paths, but every mutation is captured by the fixture router.
    await page.fill('#performedBy', 'Alex Example');
    await page.click('#liveBody .btn-checkin');
    await page.waitForSelector('#locationDialog[open]');
    await page.screenshot({ path: path.join(output, 'location-dialog.png') });
    await page.keyboard.press('Escape');
    assert.equal(writes.length, 0);
    await page.click('#liveBody .btn-checkin');
    await page.click('#lmConfirm');
    await page.waitForSelector('#confirmDialog[open]');
    await page.click('#confirmAccept');
    await page.waitForFunction(() => !document.getElementById('confirmDialog').open);
    await page.waitForTimeout(50);
    assert.deepEqual(JSON.parse(writes.at(-1).body), {
      agent_id: 5, performed_by: 'Alex Example', work_location: 'WIC', wic_center_id: 1,
    });
    options = [{ id: 1, name: 'Test City', role: 'MAIN' }, { id: 2, name: 'Test City 2', role: 'BACKUP' }];
    await page.click('#liveBody .btn-checkin');
    await page.selectOption('#lmSelect', 'ho');
    await page.click('#lmConfirm');
    await page.click('#confirmAccept');
    await page.waitForTimeout(50);
    assert.equal(JSON.parse(writes.at(-1).body).work_location, 'HOME_OFFICE');
    options = [];
    await page.click('#liveBody .btn-checkin');
    await page.waitForSelector('#confirmDialog[open]');
    await page.keyboard.press('Escape');
    await page.locator('#liveBody .btn-logout').first().click();
    await page.click('#confirmAccept');
    await page.waitForTimeout(50);
    assert.equal(writes.at(-1).url, '/api/manual-logout');
    await page.click('#liveBody .btn-ack');
    await page.screenshot({ path: path.join(output, 'emergency-dialog.png') });
    await page.click('#confirmAccept');
    await page.waitForTimeout(50);
    assert.equal(writes.at(-1).url, '/api/emergency/ack/104');

    await tab('import');
    await page.click('#tab-import [onclick="showWicForm()"]');
    await page.click('#wicForm .btn-primary');
    assert.equal(await page.locator('#wicFormError').textContent(), 'City is required');
    await page.fill('#wicCity', 'New fixture');
    failWrite = true;
    await page.click('#wicForm .btn-primary');
    await page.waitForFunction(() => document.getElementById('wicFormError').textContent.includes('Fixture unavailable'));
    assert.equal(await page.locator('#wicSaveBtn').isEnabled(), true);
    failWrite = false;
    await page.screenshot({ path: path.join(output, 'wic-form.png') });
    await page.click('#wicForm .btn-primary');
    await page.waitForTimeout(50);
    assert.equal(writes.at(-1).url, '/api/wic-centers');
    await page.click('#wicCentersBody [onclick="editWicCenter(1)"]');
    assert.equal(await page.inputValue('#wicCity'), 'Test City');
    await page.fill('#wicCity', 'Updated fixture');
    await page.click('#wicForm .btn-primary');
    await page.waitForTimeout(50);
    assert.equal(writes.at(-1).method, 'PUT');
    await page.click('#wicCentersBody [onclick="deleteWicCenter(1)"]');
    await page.click('#confirmAccept');
    await page.waitForTimeout(50);
    assert.equal(writes.at(-1).method, 'DELETE');
    await page.setInputFiles('#agentImportFile', { name: 'fixture.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('fixture only') });
    await page.click('#agentImportBtn');
    await page.click('#confirmAccept');
    await page.waitForSelector('#importResult:not([hidden])');
    assert.match(await page.locator('#importResult').textContent(), /Inserted: 1.*Updated: 2.*Fixture warning/);
    assert.equal(writes.at(-1).url, '/api/import-agents');
    failWrite = true;
    await page.click('#agentImportBtn');
    await page.click('#confirmAccept');
    await page.waitForSelector('#err-toast', { state: 'visible' });
    assert.match(await page.locator('#err-toast-msg').textContent(), /Fixture unavailable/);
    assert.equal(await page.locator('#agentImportBtn').isEnabled(), true);
    assert.equal(await visible('#importResult'), false, 'Failed import must not look successful');
    failWrite = false;
    await page.click('#err-toast button');

    await tab('wicagents');
    await page.fill('#wicAgentsFilter', 'Test Backup');
    assert.equal(await page.locator('#wicAgentsBody tr').count(), 1);
    await page.locator('#wicAgentsBody button').first().click();
    await fit('#waPopup');
    await page.screenshot({ path: path.join(output, 'wic-popup.png') });
    await page.keyboard.press('Escape');
    assert.equal(await visible('#waPopup'), false);
    await tab('wicreport');
    await page.click('#wicRptBtnCenter');
    assert.equal(await page.locator('#wicRptBody tr').count(), 2);
    await page.click('#btnDE');
    assert.equal(await page.locator('#wicRptBtnCenter').getAttribute('class'), 'btn-toggle active');
    await tab('worked');
    await page.waitForSelector('#laBody tr');
    await page.click('#laKpiOpen');
    assert.equal(await page.locator('#laBody tr').count(), 1);
    await page.click('#btnEN');
    assert.equal(await page.locator('#laBody tr').count(), 1);
    assert.match(await page.locator('#laBody').textContent(), /Never logged out/);
    await page.click('[onclick="exportWorkedCSV()"]');
    await page.click('[onclick="exportLaCSV()"]');
    await page.click('[onclick="exportLaXLSX()"]');
    await tab('live');
    await page.selectOption('#tlFilter', 'Team North');
    await page.click('[onclick="exportAttendanceCSV()"]');
    await tab('summary');
    await page.selectOption('#summaryTLFilter', 'Team North');
    await page.click('[onclick="exportSummaryCSV()"]');
    await tab('import');
    await page.selectOption('#agentTLFilter', 'Team North');
    await page.check('#showInactive');
    await page.click('[onclick="exportAgentsCSV()"]');
    await page.click('#agentImportForm button[type="button"]');
    await tab('wicreport');
    await page.selectOption('#wicRptCenter', '1');
    await page.click('[onclick="exportWicRptCSV()"]');
    await page.click('[onclick="exportWicRptXLSX()"]');
    await tab('wic');
    await page.click('[onclick="exportWicXlsx()"]');
    const exports = await page.evaluate(() => window.testExports);
    assert.equal(exports.length, 10);
    assert(exports.filter(url => url !== '/api/agents-template').every(url => url.includes('token=fixture-session-token')));
    assert(exports.some(url => url.includes('/api/logout-audit/csv?') && url.includes('type=OPEN')));
    assert(exports.some(url => url.includes('/api/agents/export/csv?') && url.includes('active=false')));
    assert(exports.some(url => url.includes('/api/export/attendance/csv?') && url.includes('tl=Team%20North')));
    assert(exports.some(url => url.includes('/api/wic-attendance/xlsx?') && url.includes('center_id=1')));

    for (const width of [320, 768, 900, 1024]) {
      await page.setViewportSize({ width, height: 900 });
      await tab('import');
      await page.click('#tab-import [onclick="showWicForm()"]');
      await fit('#wicForm');
      assert.equal(await page.locator('#wicForm').evaluate(el => el.scrollWidth <= el.clientWidth), true);
      await page.keyboard.press('Escape');
      if (width <= 900) {
        await page.click('#menuBtn');
        await page.keyboard.press('Escape');
        assert.equal(await page.locator('#menuBtn').getAttribute('aria-expanded'), 'false');
        assert.equal(await page.locator('#sidebar').evaluate(el => el.inert), true);
      }
    }
    await page.goto('http://127.0.0.1:7999/dashboard?theme=light&tab=worked&filter=OPEN');
    await page.waitForFunction(() => document.getElementById('laKpiOpen').classList.contains('active'));
    assert.equal(await page.locator('body').getAttribute('class'), 'light');
    assert.equal(await page.locator('#tab-worked').getAttribute('class'), 'tab-content active');
    assert.equal(await page.locator('#laBody tr').count(), 1);
    assert.deepEqual(errors, []);
    console.log('PASS: 64 tab/theme/language/viewport combinations, navigation, filters, dialogs, fixture writes/errors, exports, WebSocket/reconnect, polling and deep links.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
