const { after, before, test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { chromium } = require('../frontend/node_modules/playwright');

const app = join(__dirname, '../app');
const origin = 'http://127.0.0.1:8090';
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'nonce-test-style'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";
let browser;

before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

test('the panel keeps the UI SDK Nova registry and aligned SDK packages', () => {
  const frontend = join(__dirname, '../frontend');
  const config = JSON.parse(readFileSync(join(frontend, 'components.json'), 'utf8'));
  const { dependencies } = JSON.parse(readFileSync(join(frontend, 'package.json'), 'utf8'));

  assert.equal(config.style, 'ui-sdk-nova');
  assert.equal(config.tailwind.css, 'src/index.css');
  assert.equal(config.tailwind.cssVariables, true);
  assert.match(dependencies['@ui-sdk/react'], /^\d+\.\d+\.\d+(?:-[\w.]+)?$/);
  assert.equal(dependencies['@ui-sdk/react'], dependencies['@ui-sdk/core']);
});

function reply(data, status = 200, token = 'old-token') {
  return { json: data, status, headers: { 'X-CSRF-Token': token } };
}

async function panel(t, handler, settings = false) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
  t.after(() => page.close());
  const pageErrors = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('console', message => {
    if (message.type() === 'error' && message.text().includes('Content Security Policy')) pageErrors.push(message.text());
  });
  t.after(() => assert.deepEqual(pageErrors, []));
  await page.addInitScript(() => {
    const setInterval = window.setInterval;
    window.setInterval = (fn, ms, ...args) => {
      if (ms !== 5000) return setInterval(fn, ms, ...args);
      window.pollPanel = fn;
      return 0;
    };
  });
  await page.route('**/*', async route => {
    const request = route.request();
    const { pathname, search } = new URL(request.url());
    if (pathname === '/' || pathname === '/settings') {
      const file = pathname === '/' ? 'index.html' : 'settings.html';
      return route.fulfill({
        contentType: 'text/html; charset=utf-8',
        body: readFileSync(join(app, file), 'utf8').replace('__TOKEN__', 'old-token').replace('__STYLE_NONCE__', 'test-style'),
        headers: { 'Content-Security-Policy': csp },
      });
    }
    if (pathname.startsWith('/static/sdk/')) return route.fulfill({ path: join(app, pathname) });
    const response = await handler(pathname + search, request);
    if (response === 'offline') return route.abort();
    return route.fulfill(response ?? reply(pathname === '/api/jobs' ? [] : {}));
  });
  await page.goto(origin + (settings ? '/settings' : '/'));
  await page.getByRole('heading', { name: settings ? 'Teknik ayarlar' : 'Aktarımlar', exact: true }).waitFor();
  if (!settings) await page.getByText(/Otomatik güncelleniyor/).waitFor();
  return page;
}

function button(page, name) { return page.getByRole('button', { name, exact: true }); }
const start = page => button(page, 'Aktarımı başlat');
const history = page => page.locator('#history');
const poll = page => page.evaluate(() => { window.pollPanel(); });
const requestToken = request => request.headers()['x-csrf-token'];

async function fillConnections(page) {
  for (const side of ['source', 'target']) {
    await page.locator('#' + side + '-host').fill(side + '.example.com');
    await page.locator('#' + side + '-username').fill('testuser');
    await page.locator('#' + side + '-password').fill('test-only-secret');
  }
}

test('an open page recovers after server restart; rejected start is retried once', async t => {
  let current = 'old-token', accepted = 0, attempts = 0;
  const page = await panel(t, (path, request) => {
    if (path === '/health') return reply({ status: 'ok' }, 200, current);
    if (path === '/api/transfers') {
      attempts++;
      if (requestToken(request) !== current) return reply({ code: 'csrf_expired' }, 403, '');
      accepted++;
      return reply({ id: 'new-job' }, 200, current);
    }
  });
  current = 'new-token';
  assert.equal(await button(page, 'Google bağlantısını kur').count(), 0);
  assert.equal(await button(page, 'Doğrulanan dosyaları hedefe yayınla').count(), 0);
  await fillConnections(page);
  await start(page).click();
  await page.getByText(/Aktarım başladı · new-job/).waitFor();
  assert.equal(attempts, 2);
  assert.equal(accepted, 1);
});

test('a failed origin check or lost response never replays a transfer', async t => {
  for (const failure of ['origin', 'network']) {
    let attempts = 0;
    const page = await panel(t, path => {
      if (path !== '/api/transfers') return;
      attempts++;
      return failure === 'network' ? 'offline' : reply({ detail: 'Geçersiz kaynak.' }, 403);
    });
    await fillConnections(page);
    await start(page).click();
    await page.getByText(failure === 'network' ? /İsteğin sonucu alınamadı/ : 'Geçersiz kaynak.').waitFor();
    await start(page).waitFor();
    assert.equal(attempts, 1);
  }
});

test('refreshing the history updates the token, heartbeat and changing progress automatically', async t => {
  let token = 'old-token', bytes = 10, received;
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([{
      id: 'example-job', stage: 'running', source_username: 'testuser', source_host: 'source.example.com',
      target_username: 'testuser', target_host: 'target.example.com', monitoring: true, last_checked_at: Date.now() / 1000,
      last_status: { source: { stage: 'archiving', bytes_done: bytes, total_bytes: 100 }, target: { stage: 'waiting_for_source' } },
    }], 200, token);
    if (path === '/api/hosts' && request.method() === 'PUT') return reply({}, 200, '');
    if (path === '/api/transfers') {
      received = requestToken(request);
      return reply({ id: 'new-job' });
    }
  });
  token = 'new-token';
  bytes = 70;
  await poll(page);
  await history(page).getByText(/70 B \/ 100 B/).waitFor();
  assert.match(await page.locator('#history-status').innerText(), /Son güncelleme/);
  await fillConnections(page);
  await start(page).click();
  await page.getByText(/Aktarım başladı/).waitFor();
  assert.equal(received, 'new-token');
});

test('start button shows pending state and prevents duplicate starts', async t => {
  let release, accepted = 0;
  const held = new Promise(resolve => { release = resolve; });
  const page = await panel(t, async path => {
    if (path !== '/api/transfers') return;
    accepted++;
    await held;
    return reply({ id: 'new-job' });
  });
  await fillConnections(page);
  await start(page).click();
  try {
    const busy = button(page, 'Kontrol ediliyor…');
    await busy.waitFor();
    assert.equal(await busy.isDisabled(), true);
    await page.locator('#transfer-form').dispatchEvent('submit', { cancelable: true, bubbles: true });
  } finally { release(); }
  await page.getByText(/Aktarım başladı/).waitFor();
  await start(page).waitFor();
  assert.equal(await start(page).isEnabled(), true);
  assert.equal(await page.locator('#source-password').inputValue(), '');
  assert.equal(accepted, 1);
});

test('a persistent token rejection is retried only once', async t => {
  let attempts = 0;
  const page = await panel(t, path => {
    if (path === '/api/transfers') { attempts++; return reply({ code: 'csrf_expired', detail: 'expired' }, 403, ''); }
    if (path === '/health') return reply({ status: 'ok' }, 200, 'fresh-token');
  });
  await fillConnections(page);
  await start(page).click();
  await page.locator('#form-status').getByText('expired').waitFor();
  assert.equal(attempts, 2);
});

test('history preserves records on disconnect and does not overlap polls', async t => {
  let failing = false, held, polls = 0;
  const page = await panel(t, async path => {
    if (path !== '/api/jobs') return;
    polls++;
    if (failing) return 'offline';
    await held?.promise;
    return reply([{ id: 'job', stage: 'complete', source_host: 'cached.example.com' }]);
  });
  failing = true;
  await poll(page);
  await page.getByText(/bağlantı kesildi/).waitFor();
  await history(page).getByText('cached.example.com').waitFor();
  failing = false;
  held = Promise.withResolvers();
  try {
    const request = page.waitForRequest('**/api/jobs');
    await poll(page);
    await request;
    assert.equal(await button(page, 'Güncelleniyor…').count(), 0);
    await button(page, 'Şimdi güncelle').click();
    await button(page, 'Güncelleniyor…').waitFor();
    await poll(page);
    assert.equal(await button(page, 'Güncelleniyor…').isDisabled(), true);
  } finally { held.resolve(); }
  await page.getByText(/Otomatik güncelleniyor/).waitFor();
  assert.equal(polls, 3);
});

test('a capacity failure says why the transfer did not start', async t => {
  const page = await panel(t, path => path === '/api/jobs' ? reply([{
    id: 'blocked-job', stage: 'failed', last_error: 'INSUFFICIENT_ACCOUNT_CAPACITY',
  }]) : undefined);
  assert.match(await history(page).innerText(), /Başlatılamadı/);
  assert.match(await history(page).innerText(), /disk.*inode.*kotası/);
  assert.doesNotMatch(await history(page).innerText(), /INSUFFICIENT_ACCOUNT_CAPACITY/);
});

test('history retry posts to the same job without passwords or a new transfer', async t => {
  const calls = [];
  const record = { id: 'job', stage: 'blocked', source_host: 'old.example.com', target_host: 'new.example.com', resume_ready: true };
  const page = await panel(t, (path, request) => {
    if (request.method() === 'POST') calls.push([path, request.postData()]);
    if (path === '/api/jobs') return reply([record]);
    if (path.startsWith('/api/jobs/job/files')) {
      const offset = Number(new URL(request.url()).searchParams.get('offset'));
      return reply({ offset, total: 101, entries: [{ path: offset ? 'mail/last' : 'public_html/index.html', type: 'file', size: 12 }] });
    }
  });
  await fillConnections(page);
  await button(page, 'Dosyalar').click();
  await page.getByText('public_html/index.html', { exact: true }).waitFor();
  await button(page, 'Sonraki').click();
  await page.getByText('mail/last', { exact: true }).waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  await page.waitForFunction(() => document.activeElement?.textContent === 'Dosyalar');
  await button(page, 'Durumu al').click();
  await button(page, 'Tekrar dene').click();
  await page.getByText('Mevcut aktarım yeniden başlatıldı.').waitFor();
  assert.equal(await page.locator('#target-password').inputValue(), 'test-only-secret');
  assert.deepEqual(calls, [['/api/jobs/job/retry', null]]);
});

test('saved connection reattaches monitoring without reading form passwords', async t => {
  const calls = [];
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([{ id: 'existing-job', stage: 'running', resume_ready: true, monitoring: false }]);
    if (request.method() === 'POST') calls.push([path, request.postData()]);
  });
  await button(page, 'İzlemeyi bağla').click();
  await page.getByText('Mevcut aktarım izleniyor.').waitFor();
  assert.deepEqual(calls, [['/api/jobs/existing-job/reconnect', null]]);
});

test('deletion sends a request only after confirmation', async t => {
  const calls = [];
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply(calls.length ? [] : [{ id: 'job', stage: 'complete', drive_backup_id: 'backup' }]);
    if (request.method() === 'DELETE') calls.push(request.postDataJSON());
  });
  await button(page, 'Sil').click();
  const dialog = page.getByRole('alertdialog', { name: 'Aktarımı sil' });
  await dialog.getByText(/Drive.*Çöp Kutusu/).waitFor();
  assert.equal(calls.length, 0);
  await button(dialog, 'İptal').click();
  await dialog.waitFor({ state: 'hidden' });
  assert.equal(calls.length, 0);
  await button(page, 'Sil').click();
  await button(dialog, 'Sil').click();
  await page.getByText('Aktarım kaydı silindi.').waitFor();
  assert.deepEqual(calls, [{ confirmed: true }]);
  await page.waitForFunction(() => document.activeElement?.id === 'refresh-history');
});

test('resuming a staged backup confirms before using the existing connection', async t => {
  const calls = [];
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([{
      id: 'blocked-job', stage: 'blocked', resume_ready: true,
      last_status: { target: { stage: 'publication_blocked', conflict_count: 1, conflicts: ['mail/mailbox_format.cpanel'] } },
    }]);
    if (request.method() === 'POST') calls.push([path, request.postData()]);
  });
  await button(page, 'Yedekten devam et').click();
  await button(page, 'İptal').click();
  assert.equal(calls.length, 0);
  await button(page, 'Yedekten devam et').click();
  await button(page, 'Devam et').click();
  await page.getByText('Hazır yedekten hedefe yerleştirme sürüyor.').waitFor();
  assert.deepEqual(calls, [['/api/jobs/blocked-job/resume-publication', null]]);
});

test('publication progress distinguishes fresh, stale and stopped snapshots', async t => {
  const record = { id: 'job', stage: 'running', monitoring: true, last_checked_at: Math.floor(Date.now() / 1000),
    last_status: { target: { stage: 'publishing', entries_done: 25, total_entries: 100, worker_running: true } } };
  const page = await panel(t, path => path === '/api/jobs' ? reply([record]) : undefined);
  assert.match(await history(page).innerText(), /Dosyalar hedefe yerleştiriliyor/);
  assert.match(await history(page).innerText(), /25 \/ 100 öğe · %25/);
  assert.match(await history(page).innerText(), /Son sunucu yanıtı/);
  record.last_checked_at -= 60;
  await poll(page);
  await history(page).getByText('Durum belirsiz').waitFor();
  record.last_status.target.worker_running = false;
  await poll(page);
  await history(page).getByText('İşlem durdu').waitFor();
  assert.doesNotMatch(await history(page).innerText(), /Aktarılıyor/);
});

test('retry waits on its row and only new terminal outcomes notify', async t => {
  const record = { id: 'job', stage: 'failed', resume_ready: true };
  const previous = { id: 'old', stage: 'complete', source_username: 'previous' };
  let release, calls = 0;
  const pending = new Promise(resolve => { release = resolve; });
  const page = await panel(t, async path => {
    if (path === '/api/jobs') return reply([record, previous]);
    if (path === '/api/jobs/job/retry') {
      calls++;
      await pending;
      record.stage = 'running';
      record.monitoring = true;
      return reply({ id: 'job', stage: 'running' });
    }
  });
  assert.equal(await page.getByText('Aktarım tamamlandı.', { exact: true }).count(), 0);
  await button(page, 'Tekrar dene').click();
  try {
    const busy = button(page, 'Yeniden deneniyor…');
    await busy.waitFor();
    assert.equal(await busy.isDisabled(), true);
    assert.equal(await start(page).isEnabled(), true);
  } finally { release(); }
  await history(page).getByText('Aktarılıyor', { exact: true }).waitFor();
  record.stage = 'files_complete';
  await poll(page);
  await history(page).getByText('Dosyalar doğrulandı · Posta kontrol ediliyor.').waitFor();
  assert.equal(await page.getByText('Aktarım tamamlandı.', { exact: true }).count(), 0);
  record.stage = 'verification_required';
  record.monitoring = false;
  await poll(page);
  await history(page).getByText('Doğrulama gerekli').waitFor();
  record.stage = 'complete';
  await poll(page);
  const toast = page.getByText('Aktarım tamamlandı.', { exact: true });
  await toast.waitFor();
  await poll(page);
  assert.equal(await toast.count(), 1);
  assert.equal(calls, 1);
});

test('stop reports request acceptance until the real result is known', async t => {
  const record = { id: 'job', stage: 'running', monitoring: true };
  const page = await panel(t, path => {
    if (path === '/api/jobs') return reply([record]);
    if (path === '/api/jobs/job/stop-active') return reply({});
  });
  await button(page, 'Durdur').click();
  await history(page).getByText('Durdurma isteği gönderildi. Sunucu sonucu bekleniyor.').waitFor();
  assert.equal(await button(page, 'Sunucu bekleniyor…').isDisabled(), true);
  assert.equal(await history(page).getByText('Durduruldu', { exact: true }).count(), 0);
  record.stage = 'complete';
  record.monitoring = false;
  await poll(page);
  await history(page).getByText('Tamamlandı', { exact: true }).waitFor();
  assert.equal(await history(page).getByText(/Durdurma isteği gönderildi/).count(), 0);
});

test('settings preserves SSH ports, selected scope and separate operator actions', async t => {
  const captured = [];
  const page = await panel(t, (path, request) => {
    if (request.method() === 'POST') captured.push([path, request.postDataJSON()]);
    if (path === '/api/jobs/prepare') return reply({ id: 'pilot-job' });
    if (path.endsWith('/publication-plan')) return reply({ conflict_count: 2 });
    if (path.endsWith('/publish')) return reply({});
    if (path === '/api/drive/client') return reply({ url: origin + '/oauth/example' });
  }, true);
  assert.equal(await start(page).count(), 1);
  assert.equal(await page.locator('#transfer-form').count(), 0);
  await fillConnections(page);
  const port = button(page, 'SSH bağlantı noktası').first();
  await port.click();
  await page.locator('#source-port').fill('2200');
  await port.click();
  await page.getByRole('checkbox', { name: 'etc' }).click();
  await button(page, 'Yalnızca ön kontrol yap').click();
  await page.getByText(/Hazır. Şifreli arşivi/).waitFor();
  assert.equal(captured[0][0], '/api/jobs/prepare');
  assert.deepEqual(captured[0][1].folders, ['public_html', 'mail']);
  assert.equal(captured[0][1].source.port, 2200);
  assert.equal(captured[0][1].target.port, 22);
  assert.equal(captured.length, 1);
  await button(page, 'Çakışmaları ve posta hesaplarını kontrol et').click();
  await page.getByText(/Çakışmalar var/).waitFor();
  await button(page, 'Doğrulanan dosyaları hedefe yayınla').click();
  await page.getByText(/Hedefte yayınlama ve doğrulama başladı/).waitFor();
  assert.deepEqual(captured.map(([path]) => path), ['/api/jobs/prepare', '/api/jobs/pilot-job/publication-plan', '/api/jobs/pilot-job/publish']);
  await button(page, 'Google bağlantısını kur').click();
  await page.getByLabel('OAuth istemci kimliği').fill('test-client');
  await page.getByLabel('OAuth istemci sırrı').fill('test-only-secret');
  await button(page, 'Google bağlantısını hazırla').click();
  await page.getByRole('link', { name: 'Google ile bağlan' }).waitFor();
  assert.equal(await page.getByLabel('OAuth istemci sırrı').inputValue(), '');
});
