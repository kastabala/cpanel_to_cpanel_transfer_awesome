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

const backup = {
  id: '1'.repeat(24), stage: 'complete', created_at: 1700000000,
  source_host: 'offline.example.com', source_username: 'source',
  target_host: 'original.example.com', target_username: 'first', target_port: 2200,
  drive_backup_id: 'drive-id', backup_name: 'ilk-yedek', bytes: 2048, folders: ['public_html', 'mail'],
  original_ready: true, replay_available: true,
};
const attempt = {
  ...backup, kind: 'replay', id: '2'.repeat(24), origin_job_id: backup.id, version: 2,
  original_host: backup.target_host, original_username: backup.target_username, original_port: backup.target_port,
  stage: 'awaiting_approval', monitoring: false, target_ready: true, alternate: false, cleaned: false,
  preview: { digest: 'a'.repeat(64), additions: 1, identical: 42, conflict_count: 0, conflicts: [],
    mailboxes: [{ email: 'new@example.com', exists: false }], format_change: true, quotas: ['new@example.com 512 MiB'] },
};
const linked = { ...backup, replay_ids: [attempt.id] };

for (const width of [375, 1280]) {
  test(`replay needs separate preparation and publication approval at ${width}px`, async t => {
    let jobs = [backup];
    const calls = [];
    const held = Promise.withResolvers();
    const page = await panel(t, async (path, request) => {
      if (path === '/api/jobs') return reply(jobs);
      if (request.method() !== 'POST') return;
      calls.push([path, request.postDataJSON()]);
      if (path.endsWith('/replay')) {
        await held.promise;
        jobs = [attempt, linked];
      } else jobs = [{ ...attempt, stage: 'publishing', monitoring: true }, linked];
      return reply({ id: attempt.id, stage: jobs[0].stage });
    });
    page.setDefaultTimeout(4000);
    await page.setViewportSize({ width, height: 740 });
    const trigger = button(page, 'Yedekten tekrar aktar');
    assert.equal(await trigger.count(), 1);
    await trigger.press('Enter');
    const dialog = page.getByRole('dialog');
    await dialog.getByText(/İlk aktarım başlangıcı/).waitFor();
    assert.match(await dialog.innerText(), /ilk-yedek/);
    assert.match(await dialog.innerText(), /public_html, mail/);
    assert.match(await dialog.innerText(), /2 KB/);
    assert.match(await dialog.innerText(), /first@original.example.com:2200/);
    assert.match(await dialog.innerText(), /drive\.file/);
    assert.equal(await dialog.locator('input[type=password]').count(), 0);
    assert.doesNotMatch(await dialog.innerText(), /İlk hedef şifresi/);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.activeElement?.textContent === 'Yedekten tekrar aktar');
    await page.keyboard.press('Enter');
    const prepare = button(dialog, 'Hazırlığı başlat');
    assert.equal(await prepare.isDisabled(), true);
    await dialog.getByRole('checkbox', { name: /Hazırlığa/ }).press('Space');
    await prepare.click();
    try {
      const busy = button(dialog, 'Gönderiliyor…');
      assert.equal(await busy.isDisabled(), true);
      await dialog.locator('form').dispatchEvent('submit', { cancelable: true, bubbles: true });
    } finally { held.resolve(); }
    await button(page, 'Planı incele').waitFor();
    assert.equal(calls.length, 1);
    const { request_id, ...body } = calls[0][1];
    assert.match(request_id, /^[0-9a-f]{32}$/);
    assert.deepEqual([calls[0][0], body], [`/api/jobs/${backup.id}/replay`, { confirmed: true }]);
    await page.reload();
    await button(page, 'Planı incele').click();
    assert.match(await dialog.innerText(), /1 .*eklenecek.*42 .*korunacak/);
    assert.match(await dialog.innerText(), /new@example.com.*oluşturulacak/);
    assert.match(await dialog.innerText(), /512 MiB/);
    assert.match(await dialog.innerText(), /biçimi değiştirilecek/);
    assert.doesNotMatch(await dialog.innerText(), /İlk hedef şifresi/);
    const publish = button(dialog, 'Yayını onayla');
    assert.equal(await publish.isDisabled(), true);
    await dialog.getByRole('checkbox', { name: /Posta teslimini/ }).press('Space');
    assert.equal(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth), true);
    assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth), true);
    await publish.press('Enter');
    await history(page).getByText('Yayınlanıyor').waitFor();
    assert.deepEqual(calls.slice(1), [[`/api/jobs/${attempt.id}/replay/approve`, {
      version: 2, confirmed: true, writes_paused: true, digest: attempt.preview.digest,
    }]]);
  });
}

test('another target requires fresh consent and only the missing credentials', async t => {
  const calls = [];
  const job = { ...backup, original_ready: false };
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([job]);
    if (request.method() === 'POST') {
      calls.push(request.postDataJSON());
      return reply({ detail: 'İlk hedefin anahtarı bulunamadı.' }, 409);
    }
  });
  page.setDefaultTimeout(4000);
  await page.setViewportSize({ width: 375, height: 667 });
  await button(page, 'Yedekten tekrar aktar').click();
  const dialog = page.getByRole('dialog');
  assert.equal(await dialog.locator('input[type=password]').count(), 1);
  assert.match(await dialog.innerText(), /kayıtlı şifre bulunamadı/);
  const consent = dialog.getByRole('checkbox', { name: /Hazırlığa/ });
  await consent.click();
  await dialog.getByRole('checkbox', { name: 'Farklı hedef kullan' }).press('Space');
  assert.equal(await consent.isChecked(), false);
  assert.match(await dialog.innerText(), /iki kez/);
  await dialog.getByLabel('İlk hedef şifresi').fill('first-secret');
  await dialog.getByLabel('Yeni hedef adresi').fill('second.example.com');
  await dialog.getByLabel('Yeni kullanıcı adı').fill('second');
  await dialog.getByLabel('Yeni hedef şifresi').fill('wrong-secret');
  await consent.click();
  await dialog.getByLabel('SSH portu').fill('2222');
  assert.equal(await consent.isChecked(), false);
  assert.equal(await dialog.getByLabel('Yeni hedef şifresi').inputValue(), '');
  await dialog.getByLabel('Yeni hedef şifresi').fill('second-secret');
  await consent.click();
  await button(dialog, 'Hazırlığı başlat').click();
  await dialog.getByText(/İlk hedefin anahtarı bulunamadı/).waitFor();
  assert.equal(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth), true);
  assert.deepEqual(await dialog.locator('input[type=password]').evaluateAll(nodes => nodes.map(n => n.value)), ['', '']);
  assert.equal(await consent.isChecked(), false);
  const { request_id, ...body } = calls[0];
  assert.deepEqual(body, { confirmed: true, original_password: 'first-secret',
    target: { host: 'second.example.com', port: 2222, username: 'second', password: 'second-secret' } });
  assert.doesNotMatch(await page.content(), /first-secret|second-secret/);
});

for (const width of [375, 1280]) {
  test(`grouped attempts allow deleting a cleaned blocked replay without trashing the backup at ${width}px`, async t => {
    const calls = [];
    const blocked = { ...attempt, stage: 'blocked', preview: undefined, cleaned: true,
      last_error: 'İlk hedefte aktarım dizini bulunamadı.' };
    const older = { ...attempt, stage: 'stopped', cleaned: true, id: '3'.repeat(24), target_username: 'older' };
    const other = { ...backup, id: '4'.repeat(24), target_username: 'unrelated' };
    const page = await panel(t, (path, request) => {
      if (path === '/api/jobs') return reply(calls.length
        ? [other, older, { ...backup, replay_ids: [older.id] }]
        : [blocked, other, older, { ...backup, replay_ids: [blocked.id, older.id] }]);
      if (request.method() !== 'GET') calls.push([request.method(), path, request.postDataJSON()]);
    });
    page.setDefaultTimeout(4000);
    await page.setViewportSize({ width, height: 850 });
    const group = button(page, 'Tekrar aktarımlar (2)');
    const child = page.locator('#job-' + blocked.id);
    assert.deepEqual(await history(page).locator('[id^=job-]').evaluateAll(nodes => nodes.map(n => n.id)),
      [backup, blocked, older, other].map(job => 'job-' + job.id));
    assert.equal(await button(page, 'İlk aktarımı sil').isDisabled(), true);
    assert.equal(await history(page).getByRole('link', { name: 'Drive’da aç' }).count(), 2);
    assert.match(await child.innerText(), /Yayın engellendi.*İlk hedefte aktarım dizini bulunamadı/s);
    assert.equal(await child.evaluate(el => el.getBoundingClientRect().right <= innerWidth && el.scrollWidth <= el.clientWidth), true);
    await group.press('Enter');
    await child.waitFor({ state: 'hidden' });
    await poll(page);
    assert.equal(await group.getAttribute('aria-expanded'), 'false');
    await group.press('Space');
    await button(child, 'Sil').press('Enter');
    const dialog = page.getByRole('alertdialog', { name: 'Denemeyi sil' });
    await dialog.getByText(/ortak Drive yedeği korunacak/).waitFor();
    await button(dialog, 'İptal').click();
    assert.deepEqual(calls, []);
    await button(child, 'Sil').click();
    await button(dialog, 'Sil').click();
    await button(page, 'Tekrar aktarımlar (1)').waitFor();
    assert.deepEqual(calls, [['DELETE', '/api/jobs/' + blocked.id, { confirmed: true }]]);
    await history(page).getByText(/older@/).waitFor();
    assert.equal(await button(page, 'İlk aktarımı sil').isDisabled(), true);
  });
}

test('a stale plan and new mail prevent approval, cancellation leaves the linked backup intact', async t => {
  const calls = [];
  let job = attempt;
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply(job ? [job, linked] : [backup]);
    if (request.method() === 'POST') {
      calls.push([path, request.postDataJSON()]);
      job = { ...job, stage: 'stopped', cleaned: true };
      return reply(job);
    }
    if (request.method() === 'DELETE') {
      calls.push([path, request.postDataJSON()]);
      job = null;
    }
  });
  page.setDefaultTimeout(4000);
  assert.equal(await button(page, 'Sil').isDisabled(), true);
  await history(page).getByText('Silmek için önce denemeyi durdurun.').waitFor();
  assert.equal(await button(page, 'Yedekten tekrar aktar').count(), 1);
  await button(page, 'Planı incele').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox', { name: /Posta teslimini/ }).click();
  job = { ...attempt, stage: 'blocked', version: 3, last_error: 'Hedefte yeni posta var.',
    preview: { ...attempt.preview, conflict_count: 1, conflicts: ['mail/new/message'] } };
  await poll(page);
  await dialog.getByText(/Kayıt değişti/).waitFor();
  assert.equal(await button(dialog, 'Yayını onayla').isDisabled(), true);
  await button(dialog, 'İptal').click();
  await button(page, 'Planı incele').click();
  assert.match(await dialog.innerText(), /mail\/new\/message/);
  assert.match(await dialog.innerText(), /yeni posta/);
  assert.equal(await button(dialog, 'Yayını onayla').isDisabled(), true);
  await page.keyboard.press('Escape');
  assert.equal(await button(page, 'Tekrar dene').count(), 0);
  assert.equal(await button(page, 'Yedekten devam et').count(), 0);
  await button(page, 'Denemeyi durdur').click();
  await button(dialog, 'Durdur').click();
  await button(page, 'Sil').click();
  const alert = page.getByRole('alertdialog');
  assert.match(await alert.innerText(), /Drive yedeği korunacak/);
  assert.doesNotMatch(await alert.innerText(), /Çöp Kutusu/);
  await button(alert, 'Sil').click();
  await page.getByText('Aktarım kaydı silindi.').waitFor();
  assert.deepEqual(calls, [[`/api/jobs/${attempt.id}/replay/stop`, { version: 3 }],
    [`/api/jobs/${attempt.id}`, { confirmed: true }]]);
  assert.equal(await page.getByRole('link', { name: 'Drive’da aç' }).count(), 1);
});

test('alternate replay rechecks only its fixed target, recovers, reviews and cleans up the same attempt', async t => {
  const calls = [];
  let job = { ...attempt, alternate: true, target_username: 'second', target_host: 'second.example.com',
    target_ready: false, stage: 'blocked', last_error: 'Hedefte yeni posta var.' };
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([job, linked]);
    if (request.method() !== 'POST') return;
    const action = path.split('/').at(-1);
    calls.push([path, request.postDataJSON()]);
    const next = {
      recheck: { stage: 'preparing', target_ready: true, monitoring: true },
      reconnect: { stage: 'verification_required', partial: false },
      verify: { partial: true, review: { added: 4, missing: 5, changed: 2, mailboxes_created: 1 } },
      close: { stage: 'failed' },
      cleanup: { cleaned: true },
    };
    job = { ...job, version: job.version + 1, ...next[action] };
    return reply({ id: job.id, stage: job.stage });
  });
  page.setDefaultTimeout(4000);
  const dialog = page.getByRole('dialog');
  await button(page, 'Yeniden kontrol et').click();
  assert.equal(await dialog.getByRole('checkbox', { name: 'Farklı hedef kullan' }).count(), 0);
  assert.match(await dialog.innerText(), /second@second.example.com/);
  assert.match(await dialog.innerText(), /first@original.example.com/);
  assert.equal(await dialog.locator('input[type=password]').count(), 1);
  await dialog.getByLabel('Yeni hedef şifresi').fill('replacement');
  await dialog.getByRole('checkbox', { name: /Hazırlığa/ }).press('Space');
  await button(dialog, 'Hazırlığı yenile').click();
  await history(page).getByText('Hazırlanıyor').waitFor();
  assert.equal(await button(page, 'Yeniden bağlan').count(), 0);
  assert.equal(await button(page, 'Denemeyi durdur').count(), 1);
  job = { ...job, monitoring: false };
  await poll(page);
  await button(page, 'Yeniden bağlan').click();
  await button(dialog, 'Bağlan').click();
  await button(page, 'Sonucu doğrula').waitFor();
  assert.equal(await button(page, 'İncelemeyi kapat').count(), 0);
  await button(page, 'Sonucu doğrula').click();
  await button(dialog, 'Doğrula').click();
  await button(page, 'İncelemeyi kapat').click();
  assert.match(await dialog.innerText(), /4 öğe eklendi.*5 eksik.*2 farklı.*1 posta kutusu/);
  const close = button(dialog, 'Başarısız olarak kapat');
  assert.equal(await close.isDisabled(), true);
  await dialog.getByRole('checkbox', { name: /Kısmi sonucu/ }).press('Space');
  await close.click();
  await history(page).getByText('Başarısız', { exact: true }).waitFor();
  assert.equal(await button(page, 'Sil').isDisabled(), true);
  await history(page).getByText('Önce geçici kopyaları temizleyin.').waitFor();
  await button(page, 'Geçici kopyaları temizle').click();
  await button(dialog, 'Kopyaları temizle').click();
  await history(page).getByText('Önce geçici kopyaları temizleyin.').waitFor({ state: 'hidden' });
  assert.equal(await button(page, 'Sil').isEnabled(), true);
  assert.deepEqual(calls, [
    ['recheck', { version: 2, confirmed: true, target_password: 'replacement' }],
    ['reconnect', { version: 3 }], ['verify', { version: 4 }],
    ['close', { version: 5, confirmed: true }], ['cleanup', { version: 6 }],
  ].map(([action, data]) => [`/api/jobs/${job.id}/replay/${action}`, data]));
});

test('late action responses never supersede a newer result, or reopen a stale approval', async t => {
  let job = attempt;
  const held = Promise.withResolvers();
  const page = await panel(t, async (path, request) => {
    if (path === '/api/jobs') return reply([job, linked]);
    if (request.method() === 'POST') {
      await held.promise;
      return reply({ id: job.id, stage: 'publishing' });
    }
  });
  page.setDefaultTimeout(4000);
  await button(page, 'Planı incele').click();
  const dialog = page.getByRole('dialog');
  const paused = dialog.getByRole('checkbox', { name: /Posta teslimini/ });
  await paused.click();
  await button(dialog, 'Yayını onayla').click();
  try {
    await button(dialog, 'Gönderiliyor…').waitFor();
    assert.equal(await paused.isDisabled(), true);
    job = { ...job, version: 4, stage: 'complete', completed_at: 1700010000 };
    await poll(page);
    await history(page).getByText(/Doğrulanan bitiş/).waitFor();
  } finally { held.resolve(); }
  await dialog.waitFor({ state: 'hidden' });
  assert.equal(await button(page, 'Planı incele').count(), 0);
  assert.doesNotMatch(await history(page).innerText(), /Yayınlanıyor/);
});

test('legacy records explain unavailable replay, and a lost preparation response is never auto-submitted again', async t => {
  let calls = 0;
  const ineligible = { ...backup, id: '3'.repeat(24), replay_available: false, replay_reason: 'Posta kanıtı eksik.' };
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply([ineligible, backup]);
    if (request.method() === 'POST') { calls++; return 'offline'; }
  });
  page.setDefaultTimeout(4000);
  assert.equal(await button(page, 'Yedekten tekrar aktar').count(), 1);
  assert.match(await history(page).innerText(), /Posta kanıtı eksik/);
  await button(page, 'Yedekten tekrar aktar').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox', { name: /Hazırlığa/ }).click();
  await button(dialog, 'Hazırlığı başlat').click();
  await dialog.getByText(/İsteğin sonucu alınamadı/).waitFor();
  await poll(page);
  assert.equal(await button(dialog, 'Hazırlığı başlat').isDisabled(), true);
  assert.equal(calls, 1);
});

test('switching a prepared target starts a separate attempt with its own approvals', async t => {
  const calls = [];
  const next = { ...attempt, id: '4'.repeat(24), alternate: true, target_username: 'second',
    target_host: 'other.example.com', target_port: 22, preview: { ...attempt.preview, digest: 'b'.repeat(64) } };
  const stopped = { ...attempt, stage: 'stopped', cleaned: true };
  const both = { ...backup, replay_ids: [attempt.id, next.id] };
  let jobs = [attempt, linked];
  const page = await panel(t, (path, request) => {
    if (path === '/api/jobs') return reply(jobs);
    if (request.method() !== 'POST') return;
    calls.push([path, request.postDataJSON()]);
    if (path.endsWith('/stop')) jobs = [stopped, linked];
    if (path.endsWith('/replay')) jobs = [next, stopped, both];
    if (path.endsWith('/approve')) jobs = [{ ...next, stage: 'complete', completed_at: 1700020000 }, stopped, both];
    return reply({ id: jobs[0].id, stage: jobs[0].stage });
  });
  page.setDefaultTimeout(4000);
  const dialog = page.getByRole('dialog');
  await button(page, 'Denemeyi durdur').click();
  await button(dialog, 'Durdur').click();
  await history(page).getByText('Durduruldu', { exact: true }).waitFor();
  await button(page, 'Yedekten tekrar aktar').click();
  await dialog.getByRole('checkbox', { name: 'Farklı hedef kullan' }).click();
  await dialog.getByLabel('Yeni hedef adresi').fill(next.target_host);
  await dialog.getByLabel('Yeni kullanıcı adı').fill(next.target_username);
  await dialog.getByLabel('Yeni hedef şifresi').fill('second-secret');
  assert.equal(await button(dialog, 'Hazırlığı başlat').isDisabled(), true);
  await dialog.getByRole('checkbox', { name: /Hazırlığa/ }).click();
  await button(dialog, 'Hazırlığı başlat').click();
  await button(page, 'Planı incele').waitFor();
  await page.waitForFunction(id => document.activeElement?.id === 'job-' + id, next.id);
  await button(page, 'Planı incele').press('Enter');
  await dialog.getByText(/second@other.example.com/).waitFor();
  assert.equal(await button(dialog, 'Yayını onayla').isDisabled(), true);
  await dialog.getByRole('checkbox', { name: /Posta teslimini/ }).click();
  await button(dialog, 'Yayını onayla').click();
  await history(page).getByText(/Doğrulanan bitiş/).waitFor();
  assert.equal(await history(page).getByText('Tamamlandı', { exact: true }).count(), 2);
  assert.deepEqual(calls.map(([path]) => path), [`/api/jobs/${attempt.id}/replay/stop`,
    `/api/jobs/${backup.id}/replay`, `/api/jobs/${next.id}/replay/approve`]);
  assert.equal(calls[2][1].digest, next.preview.digest);
});
