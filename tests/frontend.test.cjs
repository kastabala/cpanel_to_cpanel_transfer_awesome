const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor() { this.value = ''; this.content = 'old-token'; this.textContent = ''; this.children = []; this.events = {}; this.hidden = false; }
  addEventListener(name, callback) { this.events[name] = callback; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute() {}
  scrollIntoView() {}
  querySelectorAll() { return []; }
  get text() { return this.textContent + this.children.map(node => node.text || '').join(' '); }
}
async function panel(handler) {
  const nodes = new Map(), timers = [];
  const node = key => { if (!nodes.has(key)) nodes.set(key, new Element()); return nodes.get(key); };
  const form = node('#transfer-form'); form.elements = {};
  for (const side of ['source', 'target']) for (const key of ['host', 'username', 'password', 'port'])
    form.elements[side + '.' + key] = Object.assign(new Element(), {value: key === 'port' ? '22' : key === 'host' ? side + '.example.com' : key === 'password' ? 'test-only-secret' : 'testuser'});
  const reply = (data, status = 200, token = 'old-token') => new Response(JSON.stringify(data), {status, headers: {'X-CSRF-Token': token}});
  const fetch = async (path, options = {}) => {
    const response = await handler(path, options, reply);
    if (response) return response;
    return reply(path === '/api/jobs' ? [] : {});
  };
  const context = vm.createContext({document: {querySelector: node, createElement: () => new Element()},
    fetch, console, Intl, Date, AbortController, setTimeout, clearTimeout,
    setInterval: (fn, ms) => { timers.push({fn, ms}); return timers.length; }, clearInterval: () => {},
    window: {addEventListener() {}}});
  if (fs.existsSync('app/static/api.js')) vm.runInContext(fs.readFileSync('app/static/api.js', 'utf8'), context);
  vm.runInContext(fs.readFileSync('app/static/app.js', 'utf8') + '\nglobalThis.request = api;', context);
  await new Promise(setImmediate);
  return {nodes, timers, form, request: context.request, context, reply};
}

test('an open page recovers after server restart; rejected start is retried once', async () => {
  let current = 'old-token', accepted = 0, attempts = 0;
  const p = await panel((path, options, reply) => {
    if (path === '/health') return reply({status: 'ok'}, 200, current);
    if (path === '/api/transfers') {
      attempts++;
      if (options.headers['X-CSRF-Token'] !== current) return reply({detail: 'Paneli yenileyin.', code: 'csrf_expired'}, 403, '');
      accepted++; return reply({id: 'new-job', stage: 'running'}, 200, current);
    }
  });
  current = 'new-token';
  const result = await p.request('/api/transfers', 'POST', {account: 'test'});
  assert.equal(result.id, 'new-job'); assert.equal(accepted, 1); assert.equal(attempts, 2);
});

test('a failed origin check or lost response never replays a transfer', async () => {
  for (const failure of ['origin', 'network']) {
    let attempts = 0;
    const p = await panel((path, options, reply) => {
      if (path !== '/api/transfers') return;
      attempts++;
      if (failure === 'network') throw new TypeError('connection lost');
      return reply({detail: 'Geçersiz kaynak.'}, 403);
    });
    await assert.rejects(p.request('/api/transfers', 'POST', {}));
    assert.equal(attempts, 1);
  }
});

test('refreshing the history updates the token, heartbeat and changing progress automatically', async () => {
  let token = 'old-token', bytes = 10;
  const p = await panel((path, options, reply) => path === '/api/jobs' ? reply([{
    id: 'example-job', stage: 'running', source_username: 'testuser', source_host: 'source.example.com',
    target_username: 'testuser', target_host: 'target.example.com', monitoring: true,
    last_status: {source: {stage: 'archiving', bytes_done: bytes, total_bytes: 100}, target: {stage: 'waiting_for_source'}}
  }], 200, token) : path === '/api/transfers' ? reply({tokenUsed: options.headers['X-CSRF-Token']}) : undefined);
  token = 'new-token'; bytes = 70;
  await p.timers[0].fn();
  assert.match(p.nodes.get('#history-status').textContent, /Otomatik|Son güncelleme/);
  assert.match(p.nodes.get('#history').text, /70 B/);
  assert.equal((await p.request('/api/transfers', 'POST', {})).tokenUsed, 'new-token');
});

test('start button shows pending state, prevents duplicate starts, then confirms the job', async () => {
  let release, accepted = 0;
  const p = await panel((path, options, reply) => {
    if (path === '/api/transfers') { accepted++; return new Promise(resolve => { release = () => resolve(reply({id: 'new-job', stage: 'running'})); }); }
  });
  const submit = p.form.events.submit;
  const pending = submit({preventDefault() {}});
  await new Promise(setImmediate);
  assert.equal(p.nodes.get('#start').disabled, true);
  assert.match(p.nodes.get('#start').textContent, /Başlatılıyor|Kontrol ediliyor/);
  await submit({preventDefault() {}}); assert.equal(accepted, 1);
  release(); await pending;
  assert.match(p.nodes.get('#form-status').textContent, /başladı/);
  assert.equal(p.nodes.get('#start').disabled, false);
});

test('a persistent token rejection is retried only once', async () => {
  let attempts = 0;
  const p = await panel((path, options, reply) => {
    if (path === '/api/transfers') { attempts++; return reply({code: 'csrf_expired', detail: 'expired'}, 403, ''); }
    if (path === '/health') return reply({status: 'ok'}, 200, 'fresh-token');
  });
  await assert.rejects(p.request('/api/transfers', 'POST', {}));
  assert.equal(attempts, 2);
});

test('history reports disconnection, recovers and does not overlap polls', async () => {
  let failing = false, pending = false, release, polls = 0;
  const p = await panel((path, options, reply) => {
    if (path !== '/api/jobs') return;
    polls++;
    if (failing) throw new TypeError('offline');
    if (pending) return new Promise(resolve => { release = () => resolve(reply([])); });
    return reply([]);
  });
  failing = true; await p.timers[0].fn();
  assert.match(p.nodes.get('#history-status').textContent, /bağlantı kesildi/);
  failing = false; pending = true;
  const first = p.timers[0].fn(); await new Promise(setImmediate);
  const count = polls; await p.timers[0].fn(); assert.equal(polls, count);
  release(); await first;
  assert.match(p.nodes.get('#history-status').textContent, /Otomatik güncelleniyor/);
});

test('a capacity failure says why the transfer did not start', async () => {
  const p = await panel((path, options, reply) => path === '/api/jobs' ? reply([{
    id: 'blocked-job', stage: 'failed', source_username: 'testuser', source_host: 'source.example.com',
    target_username: 'testuser', target_host: 'target.example.com', last_error: 'INSUFFICIENT_ACCOUNT_CAPACITY'
  }]) : undefined);
  assert.match(p.nodes.get('#history').text, /Başlatılamadı/);
  assert.match(p.nodes.get('#history').text, /disk.*inode.*kotası/);
  assert.doesNotMatch(p.nodes.get('#history').text, /INSUFFICIENT_ACCOUNT_CAPACITY/);
});

test('history retry posts to the same job without passwords or a new transfer', async () => {
  const calls = [];
  const record = {id: 'job', stage: 'blocked', source_host: 'old.example.com', target_host: 'new.example.com',
    source_username: 'demo', target_username: 'demo', resume_ready: true};
  const p = await panel((path, options, reply) => {
    calls.push([path, options.method, options.body]);
    if (path === '/api/jobs') return reply([record]);
    if (path.endsWith('/retry')) return reply({id: 'job', stage: 'running'});
    if (path.startsWith('/api/jobs/job/files')) return reply({offset: 0, total: 1,
      entries: [{path: 'public_html/index.html', type: 'file', size: 12}]});
  });
  const actions = p.nodes.get('#history').children[0].children.at(-1).children[0].children;
  await actions.find(button => button.textContent === 'Dosyalar').events.click();
  assert.match(p.nodes.get('#file-list').text, /public_html\/index.html/);
  await actions.find(button => button.textContent === 'Durumu al').events.click();
  const formPassword = p.form.elements['target.password'].value;
  await actions.find(button => button.textContent === 'Tekrar dene').events.click();
  assert.equal(p.form.elements['target.password'].value, formPassword);
  assert.deepEqual(calls.filter(([, method]) => method === 'POST'), [['/api/jobs/job/retry', 'POST', undefined]]);
  assert.equal(p.nodes.get('#history').children.length, 1);
});

test('saved connection reattaches monitoring without reading form passwords', async () => {
  const requests = [];
  const record = {id: 'existing-job', stage: 'running', resume_ready: true, monitoring: false};
  const p = await panel((path, options, reply) => {
    if (path === '/api/jobs') return reply([record]);
    if (path.endsWith('/reconnect')) {
      requests.push([path, options.method, options.body]);
      return reply({id: record.id, stage: 'running'});
    }
  });
  const actions = p.nodes.get('#history').children[0].children.at(-1).children[0].children;
  await actions.find(button => button.textContent === 'İzlemeyi bağla').events.click();
  assert.deepEqual(requests, [['/api/jobs/existing-job/reconnect', 'POST', undefined]]);
});

test('deletion sends a request only after confirmation', async () => {
  const requests = [];
  const record = {id: 'job', stage: 'complete', source_username: 'demo', target_username: 'demo', drive_backup_id: 'backup'};
  const p = await panel((path, options, reply) => {
    if (path === '/api/jobs') return reply([record]);
    if (options.method === 'DELETE') { requests.push(JSON.parse(options.body)); return reply({deleted: true}); }
  });
  const dialog = p.nodes.get('#delete-dialog');
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  p.nodes.get('#refresh-history').focus = () => {};
  const actions = p.nodes.get('#history').children[0].children.at(-1).children[0].children;
  actions.find(button => button.textContent === 'Sil').events.click();
  assert.equal(dialog.open, true);
  assert.match(p.nodes.get('#delete-description').textContent, /Drive.*Çöp Kutusu/);
  assert.equal(requests.length, 0);
  p.nodes.get('#cancel-delete').events.click();
  assert.equal(requests.length, 0);
  actions.find(button => button.textContent === 'Sil').events.click();
  await p.nodes.get('#confirm-delete').events.click();
  assert.deepEqual(requests, [{confirmed: true}]);
});

test('resuming a staged backup uses the existing connection without sending passwords', async () => {
  const sent = [];
  const record = {id: 'blocked-job', stage: 'blocked', resume_ready: true,
    last_status: {target: {stage: 'publication_blocked', conflict_count: 1, conflicts: ['mail/mailbox_format.cpanel']}}};
  const p = await panel((path, options, reply) => {
    if (path === '/api/jobs') return reply([record]);
    if (path.endsWith('/resume-publication')) {
      sent.push({method: options.method, body: options.body});
      return reply({stage: 'running'});
    }
  });
  const actions = p.nodes.get('#history').children[0].children.at(-1).children[0].children;
  const resume = actions.find(button => button.textContent === 'Yedekten devam et');
  p.context.window.confirm = () => false;
  await resume.events.click();
  assert.equal(sent.length, 0);
  p.context.window.confirm = () => true;
  await resume.events.click();
  assert.deepEqual(sent, [{method: 'POST', body: undefined}]);
});

test('publication progress distinguishes server activity from stale or stopped snapshots', async () => {
  const record = {id: 'job', stage: 'running', monitoring: true, last_checked_at: Math.floor(Date.now() / 1000),
    last_status: {target: {stage: 'publishing', entries_done: 25, total_entries: 100, worker_running: true}}};
  const p = await panel((path, options, reply) => path === '/api/jobs' ? reply([record]) : undefined);
  const history = p.nodes.get('#history');
  assert.match(history.text, /Dosyalar hedefe yerleştiriliyor/);
  assert.match(history.text, /25 \/ 100 öğe · %25/);
  assert.match(history.text, /Son sunucu yanıtı/);
  record.last_checked_at -= 60;
  await p.timers[0].fn();
  assert.match(history.text, /Durum belirsiz/);
  record.last_status.target.worker_running = false;
  await p.timers[0].fn();
  assert.match(history.text, /İşlem durdu/);
  assert.doesNotMatch(history.text, /Aktarılıyor/);
});
