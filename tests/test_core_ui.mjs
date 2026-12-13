// Exercise the shipped service worker and theme bridge without a browser or network.
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';

const root = new URL('../module/core/ui/', import.meta.url);
const swSource = readFileSync(new URL('sw.js', root), 'utf8');
const appSource = readFileSync(new URL('app.js', root), 'utf8');
const css = readFileSync(new URL('m/mobile.css', root), 'utf8');
const origin = 'https://gateway.example.test:3065';

function worker({ fetchImpl = async () => new Response('network'), openError = false, oldKeys = [] } = {}) {
  const handlers = new Map(), stored = new Map(), deleted = [], waiters = [];
  const norm = key => new URL(typeof key === 'string' ? key : key.url, origin).href.slice(origin.length);
  const cache = {
    async put(key, response) { stored.set(norm(key), response.clone()); },
    async match(key) { return stored.get(norm(key))?.clone(); },
  };
  const caches = {
    async open(name) { if (openError) throw new Error('cache disabled'); caches.name = name; return cache; },
    async keys() { return [...oldKeys, ...(caches.name ? [caches.name] : [])]; },
    async delete(key) { deleted.push(key); return true; },
    async match(key, options) { assert.equal(options.cacheName, caches.name); return cache.match(key); },
  };
  const self = {
    location: { origin }, clients: { async claim() { self.claimed = true; } },
    async skipWaiting() { self.skipped = true; },
    addEventListener(type, fn) { handlers.set(type, fn); },
  };
  vm.runInNewContext(swSource, { self, caches, fetch: fetchImpl, URL, Response, Promise });
  return { handlers, caches, cache, self, stored, deleted, waiters };
}

function fireFetch(w, url, { method = 'GET', mode = 'no-cors' } = {}) {
  let response;
  const event = {
    request: { url: new URL(url, origin).href, method, mode },
    respondWith(p) { response = Promise.resolve(p); },
    waitUntil(p) { w.waiters.push(Promise.resolve(p)); },
  };
  w.handlers.get('fetch')(event);
  return { intercepted: response !== undefined, response };
}

function fakeResponse(body, { ok = true, redirected = false, status = ok ? 200 : 500 } = {}) {
  const response = new Response(body, { status });
  Object.defineProperty(response, 'ok', { value: ok });
  Object.defineProperty(response, 'redirected', { value: redirected });
  return response;
}

test('install waits for per-file precache and never stores a redirected login page', async () => {
  let calls = 0;
  const w = worker({ fetchImpl: async item => {
    calls++;
    if (item === './m.html') return fakeResponse('login', { redirected: true });
    if (item === './i18n.js') throw new Error('one optional asset missing');
    return fakeResponse(item);
  } });
  let settled;
  w.handlers.get('install')({ waitUntil(p) { settled = p; } });
  assert.ok(settled, 'install must extend its lifetime');
  await settled;
  assert.equal(calls, 9);
  assert.equal(w.stored.has('/m.html'), false);
  assert.equal(w.stored.has('/m/mobile.js'), true);
});

test('activate deletes only this mobile worker cache family and claims clients', async () => {
  const w = worker({ oldKeys: ['agent2api-mobile-old', 'unrelated-cache', 'agent2api-desktop-old'] });
  let settled;
  w.handlers.get('install')({ waitUntil(p) { settled = p; } });
  await settled;
  assert.match(w.caches.name, /^agent2api-mobile-/);
  assert.ok(!w.self.skipped);
  w.handlers.get('message')({ data: { type: 'SKIP_WAITING' } });
  assert.ok(w.self.skipped);
  w.handlers.get('activate')({ waitUntil(p) { settled = p; } });
  await settled;
  assert.deepEqual(w.deleted, ['agent2api-mobile-old']);
  assert.equal(w.self.claimed, true);
});

test('network-first entry caches only direct success and offline falls back safely', async () => {
  const w = worker({ fetchImpl: async () => fakeResponse('<main>new</main>') });
  const nav = fireFetch(w, '/m.html?from=test', { mode: 'navigate' });
  assert.equal(nav.intercepted, true);
  assert.match(await (await nav.response).text(), /new/);
  await Promise.all(w.waiters);
  assert.match(await (await w.cache.match('./m.html')).text(), /new/);

  const redirected = worker({ fetchImpl: async () => fakeResponse('login', { redirected: true }) });
  const login = fireFetch(redirected, '/m', { mode: 'navigate' });
  await login.response;
  await Promise.all(redirected.waiters);
  assert.equal(redirected.stored.has('/m.html'), false);

  const offline = worker({ fetchImpl: async () => { throw new Error('offline'); } });
  offline.caches.name = w.caches.name;
  const firstVisit = fireFetch(offline, '/m.html', { mode: 'navigate' });
  const fallback = await firstVisit.response;
  assert.match(await fallback.text(), /Offline · 离线/);
  assert.match(fallback.headers.get('content-type'), /text\/html/);
  await offline.cache.put('./m.html', fakeResponse('saved home'));
  assert.equal(await (await fireFetch(offline, '/m?test=1', { mode: 'navigate' }).response).text(), 'saved home');
});

test('cached shell responds before refresh, extends lifetime and preserves the last direct success', async () => {
  let resolveRefresh;
  const w = worker({ fetchImpl: () => new Promise(resolve => { resolveRefresh = resolve; }) });
  const key = '/m/mobile.js?v=12';
  await w.cache.put(key, fakeResponse('old'));
  for (const [before, next, after] of [
    ['old', fakeResponse('new'), 'new'],
    ['new', fakeResponse('login', { redirected: true }), 'new'],
    ['new', fakeResponse('failed', { ok: false }), 'new'],
  ]) {
    const response = await fireFetch(w, key).response;
    assert.equal(await response.text(), before);
    assert.equal(w.waiters.length, 1);
    resolveRefresh(next);
    await w.waiters.pop();
    assert.equal(await (await w.cache.match(key)).text(), after);
  }
});

test('mobile translation cache survives a redirect and network failure', async () => {
  const replies = [fakeResponse('translated'), fakeResponse('login', { redirected: true })];
  const w = worker({fetchImpl: async () => {
    if (replies.length) return replies.shift();
    throw new Error('offline');
  }});
  for (const expected of ['translated', 'login', 'translated']) {
    const result = await fireFetch(w, '/i18n/combined/en.js').response;
    assert.equal(await result.text(), expected);
    await Promise.all(w.waiters);
  }
});

test('shell cache failures degrade to network; APIs and foreign origins are untouched', async () => {
  let requests = 0;
  const w = worker({ openError: true, fetchImpl: async request => { requests++; return fakeResponse(request.url); } });
  const shell = fireFetch(w, '/m/mobile.js');
  assert.equal(shell.intercepted, true);
  assert.match(await (await shell.response).text(), /mobile\.js/);
  await Promise.all(w.waiters);
  const api = fireFetch(w, '/api/status');
  const foreign = fireFetch(w, 'https://other.example.test/m/mobile.js');
  assert.equal(api.intercepted, false);
  assert.equal(foreign.intercepted, false);
  assert.equal(fireFetch(w, '/v1/models').intercepted, false);
  assert.equal(fireFetch(w, '/m/mobile.js', { method: 'POST' }).intercepted, false);
  assert.equal(fireFetch(w, '/index.html', { mode: 'navigate' }).intercepted, false);
  assert.equal(requests, 1);
});

test('plugin theme is sent only to the current iframe at the gateway origin', () => {
  const match = appSource.match(/function pushPanelTheme\(target\) \{[\s\S]*?^\}/m);
  assert.ok(match, 'theme bridge source exists');
  const sent = [], frame = { postMessage: (...args) => sent.push(args) };
  let hosted = frame;
  const context = vm.createContext({
    pluginPageHost: () => ({ querySelector: () => hosted ? { contentWindow: hosted } : null }),
    localStorage: { getItem: () => 'dark' },
    api: { target: { base: origin + '/' } },
    window: { location: { href: origin + '/index.html' } }, URL,
  });
  vm.runInContext(match[0], context);
  context.pushPanelTheme(frame);
  assert.equal(sent.length, 1);
  assert.deepEqual({ ...sent[0][0] }, { type: 'agent2api:panel-theme', theme: 'dark' });
  assert.equal(sent[0][1], origin);
  context.pushPanelTheme({ postMessage: (...args) => sent.push(args) });
  hosted = null;
  context.pushPanelTheme(frame);
  assert.equal(sent.length, 1);
});

test('mobile theme defines the tokens consumed by upstream mobile styles', () => {
  for (const token of ['--fc-line', '--fc-text-dim', '--fc-text-muted']) {
    assert.match(css, new RegExp(`${token.replaceAll('-', '\\-')}\\s*:`), `missing definition: ${token}`);
    assert.match(css, new RegExp(`var\\(${token.replaceAll('-', '\\-')}\\)`), `unused compatibility token: ${token}`);
  }
});
