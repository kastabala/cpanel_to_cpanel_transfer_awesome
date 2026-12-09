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
