// Exercise the shipped service worker and desktop scripts without a browser or network.
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';

const root = new URL('../module/core/ui/', import.meta.url);
const swSource = readFileSync(new URL('sw.js', root), 'utf8');
const appSource = readFileSync(new URL('app.js', root), 'utf8');
const sidebarSource = readFileSync(new URL('sidebar-layout.js', root), 'utf8');
const earlyTheme = readFileSync(new URL('index.html', root), 'utf8').split('<script>')[1].split('</script>')[0];
const css = readFileSync(new URL('m/mobile.css', root), 'utf8');
const origin = 'https://gateway.example.test:3065';

function worker({ fetchImpl = async () => new Response('network'), openError = false, oldKeys = [], active = null } = {}) {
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
    registration: { active },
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
    if (item === './assets/app-icon-192.png') throw new Error('one optional asset missing');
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

function lifecycle(w, type) {
  let pending;
  w.handlers.get(type)({ waitUntil(p) { pending = p; } });
  assert.ok(pending, type + ' must extend its lifetime');
  return pending;
}

test('incomplete updates leave the active worker intact; optional assets do not block updates', async () => {
  for (const missing of ['./m.html', './m/mobile.js', './m/mobile.css', './i18n.js', './m/manifest.webmanifest']) {
    const w = worker({ active: {}, oldKeys: ['agent2api-mobile-old'], fetchImpl: async item => {
      if (item !== missing) return fakeResponse(item);
      if (item === './m.html') return fakeResponse('redirect', { redirected: true });
      if (item === './i18n.js') return new Response('<html>', { headers: { 'content-type': 'text/html; charset=utf-8' } });
      return new Response('failed', { status: 503 });
    } });
    if (missing === './m/manifest.webmanifest') {
      await lifecycle(w, 'install');
      await lifecycle(w, 'activate');
      assert.deepEqual(w.deleted, ['agent2api-mobile-old']);
    } else {
      await assert.rejects(lifecycle(w, 'install'), /Incomplete mobile shell/);
      assert.deepEqual(w.deleted, []);
      assert.equal(w.stored.has(missing.slice(1)), false);
    }
  }
});

test('partial first install preserves old caches and serves an offline explanation, not a broken document', async () => {
  const w = worker({ oldKeys: ['agent2api-mobile-old', 'other'], fetchImpl: async item => {
    if (typeof item !== 'string') throw new Error('network unavailable');
    return item === './m/mobile.js' ? new Response('missing', { status: 503 }) : fakeResponse(item);
  } });
  await lifecycle(w, 'install');
  assert.ok(w.stored.has('/m.html'));
  await lifecycle(w, 'activate');
  assert.deepEqual(w.deleted, []);
  const nav = fireFetch(w, '/m', { mode: 'navigate' });
  assert.match(await (await nav.response).text(), /Offline · 离线/);
  await assert.rejects(fireFetch(w, '/m/mobile.js').response, /network unavailable/);
  await Promise.all(w.waiters);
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
  for (const key of ['./m/mobile.js', './m/mobile.css', './i18n.js']) {
    assert.match(await (await fireFetch(offline, '/m', { mode: 'navigate' }).response).text(), /Offline · 离线/);
    await offline.cache.put(key, fakeResponse(key));
  }
  assert.equal(await (await fireFetch(offline, '/m?test=1', { mode: 'navigate' }).response).text(), 'saved home');
  offline.stored.delete('/m/mobile.js');
  assert.match(await (await fireFetch(offline, '/m.html', { mode: 'navigate' }).response).text(), /Offline · 离线/);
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
    readPreference: () => 'dark',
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

const pageKey = appSource.match(/const PAGE_KEY = '([^']+)'/)[1];
const pluginKey = 'plugin:example:sample';
const snapshot = { packs: [{ id: 'example', ui: [{ id: 'sample', url: '/example', group: 'g-forward' }] }] };

// Run the unmodified startup sequence with a fake shell and bridge. No iframe load,
// poll timer, external request or browser storage is involved.
function desktop({ storage = 'normal', saved = 'overview', checkUpdate = false } = {}) {
  const values = new Map([[pageKey, saved], ['workbuddy-desktop-theme', 'system']]);
  const frames = [], renders = [], saves = [], zoom = [], timers = [];
  const localStorage = {
    getItem(key) {
      if (storage === 'blocked') throw new Error('access denied');
      return values.get(key) ?? null;
    },
    setItem(key, value) {
      if (storage !== 'normal') throw new Error('quota exceeded');
      values.set(key, value);
    },
  };
  class CustomEvent extends Event {
    constructor(type, options) { super(type); this.detail = options?.detail; }
  }
  const media = new EventTarget();
  const host = { querySelector: () => null, appendChild: frame => frames.push(frame) };
  const document = Object.assign(new EventTarget(), {
    readyState: 'loading', documentElement: { dataset: {}, style: {} },
    getElementById: () => null, querySelectorAll: () => [], querySelector: () => host,
    createElement: () => ({ dataset: {}, setAttribute() {}, addEventListener() {} }),
  });
  const bridge = {
    onStateChanged() {}, getState: () => new Promise(() => {}), setZoom: value => zoom.push(value),
    saveSidebarLayout: layout => saves.push(layout),
  };
  if (checkUpdate) bridge.takeTrayUpdateCheck = async () => true;
  const window = Object.assign(new EventTarget(), {
    matchMedia: () => media, workbuddyDesktop: bridge,
    wbShell: { sidebar: groups => renders.push(groups), page() {}, status() {}, closeNavigation() {}, theme() {} },
    setTimeout: fn => timers.push(fn), clearTimeout() {},
  });
  const context = vm.createContext({
    window, document, localStorage, CustomEvent, Event, URL, wbI18n: { t: text => text },
    setInterval() {}, setTimeout() {},
  });
  vm.runInContext(earlyTheme, context);
  vm.runInContext(sidebarSource, context);
  vm.runInContext(appSource, context);
  const ready = new Promise(resolve => window.addEventListener('wb:app-ready', resolve, { once: true }));
  document.dispatchEvent(new Event('DOMContentLoaded'));
  async function startMenus() {
    // A tray check may complete after several cross-context microtasks.
    await ready;
    const pending = [];
    while (timers.length) pending.push(timers.shift()());
    return Promise.all(pending);
  }
  return { app: window.wbApp, sidebar: window.wbSidebarLayout, bridge, values, frames, renders,
    saves, media, zoom, document, context, startMenus };
}

test('desktop startup, display preferences and navigation tolerate blocked reads and full storage', async () => {
  for (const storage of ['normal', 'blocked', 'full']) {
    const d = desktop({ storage, saved: 'docs' });
    assert.equal(d.renders.length, 1);
    assert.equal(d.app.currentPage, storage === 'blocked' ? 'overview' : 'docs');
    assert.equal(d.zoom.at(-1), 1);
    d.app.applyTheme('dark');
    d.media.dispatchEvent(new Event('change'));
    assert.equal(d.document.documentElement.dataset.theme, 'dark');
    d.app.applyZoom(117);
    assert.equal(d.zoom.at(-1), 1.15);
    assert.equal(vm.runInContext('storedZoom()', d.context), 115);
    d.app.showPage('settings');
    assert.equal(d.app.currentPage, 'settings');
    await d.app.refreshPluginPages(snapshot);
    d.app.showPage(pluginKey);
    assert.equal(d.frames.at(-1).dataset.pluginPage, pluginKey);
    assert.equal(d.values.get(pageKey), storage === 'normal' ? pluginKey : 'docs');
  }
});

function customLayout(sidebar, hidden = true) {
  const layout = sidebar.defaultLayout();
  layout.groups[2].items.splice(1, 0, pluginKey);
  if (hidden) layout.hidden.push(pluginKey);
  return layout;
}

function assertPosition(layout, hidden) {
  assert.equal(layout.groups[2].items[1], pluginKey);
  assert.equal(layout.hidden.includes(pluginKey), hidden);
  assert.equal(layout.groups.flatMap(group => group.items).filter(key => key === pluginKey).length, 1);
}

test('remote layout and plugin list may arrive in either order, even without writable storage', async () => {
  for (const storage of ['normal', 'blocked', 'full']) {
    for (const layoutFirst of [true, false]) {
      const { app, sidebar, bridge, saves } = desktop({ storage });
      bridge.getSidebarLayout = async () => ({ layout: customLayout(sidebar) });
      if (!layoutFirst) await app.refreshPluginPages(snapshot);
      assert.equal(await sidebar.syncFromServer(), true);
      if (layoutFirst) {
        assertPosition(sidebar.readLayout(), true);
        assert.equal(sidebar.menuOf(pluginKey), undefined);
        await app.refreshPluginPages(snapshot);
      }
      assert.equal(sidebar.menuOf(pluginKey).key, pluginKey);
      assertPosition(sidebar.readLayout(), true);
      assert.equal(sidebar.isVisible(sidebar.readLayout(), pluginKey), false);
      assert.equal(await sidebar.syncFromServer(), false);
      assert.equal(saves.length, 0);
      sidebar.writeLayout(sidebar.setItemHidden(sidebar.readLayout(), pluginKey, false));
      assertPosition(sidebar.readLayout(), false);
      assertPosition(saves[0], false);
    }
  }
});

test('migration preserves pending plugin entries; partial and failed requests do not imply removal', async () => {
  const { sidebar, app, bridge, values, saves } = desktop();
  values.set(sidebar.STORAGE_KEY, JSON.stringify(customLayout(sidebar)));
  bridge.getSidebarLayout = async () => ({});
  await sidebar.syncFromServer();
  assert.equal(saves.length, 0);
  bridge.getSidebarLayout = async () => ({ layout: null });
  bridge.getPlugins = async () => { throw new Error('unavailable'); };
  await app.refreshPluginPages();
  await app.refreshPluginPages({ unchanged: true });
  await app.refreshPluginPages({ updates: [] });
  await sidebar.syncFromServer();
  assertPosition(saves[0], true);
  await app.refreshPluginPages({ packs: [] });
  assert.equal(sidebar.locate(sidebar.readLayout(), pluginKey), null);
  assert.equal(sidebar.readLayout().hidden.includes(pluginKey), false);
});

test('removing the current plugin drops its menu and exits the plugin page', async () => {
  const { app, sidebar } = desktop();
  await app.refreshPluginPages(snapshot);
  app.showPage(pluginKey);
  await app.refreshPluginPages({ updates: [] });
  assert.equal(app.currentPage, pluginKey);
  await app.refreshPluginPages({ packs: [] });
  assert.equal(app.currentPage, 'overview');
  assert.equal(sidebar.menuOf(pluginKey), undefined);
  assert.equal(sidebar.locate(sidebar.readLayout(), pluginKey), null);
});

test('initial plugin restoration waits for both responses and respects hiding, navigation and tray intent', async () => {
  for (const scenario of ['visible', 'hidden', 'hiddenGroup', 'navigated', 'tray']) {
    for (const layoutFirst of [true, false]) {
      const d = desktop({ saved: pluginKey, checkUpdate: scenario === 'tray' });
      const layout = customLayout(d.sidebar, scenario === 'hidden');
      if (scenario === 'hiddenGroup') layout.groups[2].hidden = true;
      layout.hidden.push('assistant'); // the provisional first page also changes when layout arrives
      let sendLayout, sendPlugins;
      d.bridge.getSidebarLayout = () => new Promise(resolve => { sendLayout = () => resolve({ layout }); });
      d.bridge.getPlugins = () => new Promise(resolve => { sendPlugins = () => resolve(snapshot); });
      const done = d.startMenus();
      await new Promise(resolve => setImmediate(resolve));
      const [first, second] = layoutFirst ? [sendLayout, sendPlugins] : [sendPlugins, sendLayout];
      first();
      await new Promise(resolve => setImmediate(resolve));
      assert.equal(d.frames.length, 0);
      if (scenario === 'navigated') d.app.showPage('docs');
      second();
      await done;
      assert.equal(d.frames.length, scenario === 'visible' ? 1 : 0);
      const expected = { visible: pluginKey, hidden: 'overview', hiddenGroup: 'overview', navigated: 'docs', tray: 'settings' };
      assert.equal(d.app.currentPage, expected[scenario]);
      assert.equal(d.values.get(pageKey), scenario === 'navigated' ? 'docs' : pluginKey);
    }
  }
});
