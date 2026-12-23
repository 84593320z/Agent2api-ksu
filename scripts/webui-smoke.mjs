// Optional standalone render test. From the repo root (Node 20+, local Linux Chrome):
//   node scripts/webui-smoke.mjs
//   node scripts/webui-smoke.mjs --required
//   CHROME_BIN=/absolute/path/to/chrome node scripts/webui-smoke.mjs --required
// Exit 0: PASS, or explicit SKIP if no executable was found. --required turns that
// skip into exit 1. Once a browser is found, launch/protocol/assertion errors always
// exit 1. No npm install, downloads, device, existing browser session or CI hook.

import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { EventEmitter, once } from 'node:events';
import { constants } from 'node:fs';
import { access, mkdtemp, readFile, rm, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { delimiter, isAbsolute, join } from 'node:path';

async function findChrome() {
  const dirs = (process.env.PATH || '').split(delimiter).filter(isAbsolute);
  const names = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome-headless-shell'];
  const paths = process.env.CHROME_BIN ? [process.env.CHROME_BIN] :
    [...names.flatMap(name => dirs.map(dir => join(dir, name))), '/opt/google/chrome/chrome'];
  for (const path of paths) {
    if (!isAbsolute(path)) throw Error('CHROME_BIN must be an absolute path to a trusted local browser');
    try { await access(path, constants.X_OK); if ((await stat(path)).isFile()) return path; }
    catch (e) { if (!['ENOENT', 'ENOTDIR', 'EACCES'].includes(e.code)) throw e; }
  }
}

// Also the browser-wide HTTP proxy: it can answer these literal fixture GETs but
// cannot resolve/forward anything, including CONNECT or requests to other loopback ports.
function fixtureServer(html) {
  const server = createServer((req, res) => {
    const host = `127.0.0.1:${server.address().port}`, origin = `http://${host}`;
    const path = req.url.startsWith(origin + '/') ? req.url.slice(origin.length) : req.url;
    if (req.method === 'GET' && req.headers.host === host) {
      if (path === '/favicon.ico') { res.writeHead(204).end(); return; }
      if (path === '/preview' || path === '/mock') {
        res.writeHead(200, {
          'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'X-DNS-Prefetch-Control': 'off',
          'Content-Security-Policy': "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; sandbox allow-scripts allow-same-origin",
          'Permissions-Policy': 'clipboard-read=(), clipboard-write=()',
        }).end(html);
        return;
      }
    }
    res.writeHead(403, { Connection: 'close' }).end();
  });
  for (const event of ['connect', 'upgrade']) server.on(event, (_, socket) => socket.destroy());
  return server;
}

// CDP pipe: NUL-delimited UTF-8, parent writes fd 3 and reads fd 4. No debugging port.
function devtools(child) {
  const events = new EventEmitter(), pending = new Map();
  const tx = child.stdio[3], rx = child.stdio[4];
  let serial = 0, buffer = '', failure;
  function fail(error) {
    failure ??= error;
    for (const finish of pending.values()) finish(failure);
    pending.clear();
  }
  child.once('error', fail);
  child.once('exit', (code, signal) => fail(Error(`browser exited (${signal || code})`)));
  tx.on('error', fail); rx.on('error', fail);
  rx.once('end', () => fail(Error('browser closed DevTools pipe')));
  rx.setEncoding('utf8').on('data', chunk => {
    buffer += chunk;
    let end;
    while ((end = buffer.indexOf('\0')) !== -1) {
      const frame = buffer.slice(0, end); buffer = buffer.slice(end + 1);
      try {
        const msg = JSON.parse(frame);
        if (msg.id) { pending.get(msg.id)?.(msg.error && Error(msg.error.message), msg.result); pending.delete(msg.id); }
        else events.emit(msg.method, msg.params, msg.sessionId);
      } catch (e) { fail(e); return; }
    }
  });
  function send(method, params = {}, sessionId) {
    if (failure) return Promise.reject(failure);
    return new Promise((resolve, reject) => {
      // The conflict -> timeout scenario waits for two independent UI polls.
      const timeout = method === 'Runtime.evaluate' ? 30000 : 15000;
      const id = ++serial, timer = setTimeout(() => fail(Error(`${method}: DevTools timeout`)), timeout);
      pending.set(id, (error, result) => { clearTimeout(timer); if (error) reject(Error(`${method}: ${error.message}`)); else resolve(result); });
      tx.write(JSON.stringify({ id, method, params, sessionId }) + '\0');
    });
  }
  return { events, send };
}

// Runs in the new document BEFORE the application's own JS, with no Node binding.
function beforeLoad(origin) {
  if (location.origin !== origin) return;
  const state = window.__smoke = { errors: [], statusReads: 0 };
  addEventListener('error', e => state.errors.push(e.message));
  addEventListener('unhandledrejection', e => state.errors.push(String(e.reason)));
  addEventListener('securitypolicyviolation', e => state.errors.push('CSP: ' + e.violatedDirective));
  if (location.pathname !== '/mock') return; // ordinary Chrome: no ksu at all

  const status = { running: true, healthy: true, health_state: 'passed', updating: false, state: 'running', mode: 'chroot',
    supervisor_pid: '401', pid: '417', plugins: 3, uptime: 4380, module_version: 'v1.7-smoke', core_version: '1.4.2',
    latest: 'v1.4.3', latest_pre: false, channel: 'stable', dl_mode: 'curl', has_previous: false, blocked: '', db_backup: '',
    auto_update: '2', auto_update_hour: '4', url_host: '127.0.0.1', port: '3100', panel_port: '3101', lan: false,
    live_listener_known: true, live_host: '127.0.0.1', live_url_host: '127.0.0.1', live_port: '3100', live_panel_port: '3101', live_lan: false,
    rollback_target: '', previous_version: '', dns_default: '223.5.5.5 119.29.29.29', dns_override: false,
    transaction_pending: false, pending_restart: false, autostart: true, keep_awake: false, captcha: '1',
    dns: '223.5.5.5 119.29.29.29', mirror: '', http_proxy_set: false };
  const ctl = 'sh /data/adb/modules/agent2api/agent2api-ctl ';
  const replies = new Map([[ctl + 'status-json', JSON.stringify(status)], [ctl + 'uiop status', 'V2 NONE -'],
    [ctl + 'log 300', 'INFO fixture gateway ready'], [ctl + 'supervisor-log 200', 'INFO fixture supervisor ready']]);
  // Another page started this task. Only observation is allowed; even clear-if
  // is unexpected here. Hold RUNNING until the rendered dock has been exercised.
  state.observeTask = () => {
    const id = 'a'.repeat(32), head = ctl + 'uiop status', pinned = head + ' ' + id;
    const running = `V2 RUNNING ${id}\nlan off\n65\n`;
    replies.set(head, running); replies.set(pinned, running);
    return () => {
      const done = `V2 DONE ${id} 75\nlan off\n68\n`;
      replies.set(head, done); replies.set(pinned, done);
    };
  };
  state.withoutGateway = reason => {
    const conflict = reason === 'port_conflict', timedOut = reason === 'status_timeout';
    replies.set(ctl + 'status-json', JSON.stringify(reason ? {
      ...status, running: !timedOut, state: conflict ? 'crashloop' : 'unknown', state_reason: reason,
      supervisor_pid: timedOut ? '' : status.supervisor_pid, pid: '', mode: '', uptime: 0,
      healthy: false, health_state: conflict ? 'inactive' : 'unknown', live_listener_known: false,
      live_host: '', live_url_host: '', live_port: '', live_panel_port: ''
    } : status));
  };
  const gate = new Promise(resolve => { state.release = resolve; }); // inspect the cold, in-flight read first
  function refused() { state.errors.push('unexpected bridge request'); throw Error('fixture refused bridge request'); }
  window.ksu = Object.freeze({ exec: refused, spawn(command, args, options, handle) {
    if (args !== '' || options !== '{}' || !replies.has(command)) return refused();
    const deliver = () => {
      const h = window[handle];
      if (state.offline && command === ctl + 'status-json') { h.stderr.emit('data', 'fixture offline'); h.emit('exit', 1); }
      else { h.stdout.emit('data', replies.get(command)); h.emit('exit', 0); }
    };
    if (command === ctl + 'status-json') { state.statusReads++; gate.then(deliver); }
    else queueMicrotask(deliver);
  } });
}

// Browser assertions are on the rendered application, not a replacement DOM or calls to go()/render().
async function exercise(width, mock) {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const one = s => { const e = document.querySelector(s); check(e, 'missing ' + s); return e; };
  const all = s => [...document.querySelectorAll(s)];
  const visible = e => e.getBoundingClientRect().height > 0 && getComputedStyle(e).visibility === 'visible';
  const text = s => one(s).textContent.trim();
  const state = window.__smoke;
  function clean() { check(!state.errors.length, state.errors.join('; ')); }
  async function until(test, message, timeout = 4000) {
    const start = performance.now();
    while (!test()) { clean(); check(performance.now() - start < timeout, message); await new Promise(r => setTimeout(r, 20)); }
  }
  async function tap(selector) {
    // A DOM click alone would also succeed behind a mask or outside the viewport.
    await until(() => {
      const b = document.querySelector(selector);
      if (!b || b.disabled || !visible(b)) return false;
      const r = b.getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
        b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }, 'unreachable control: ' + selector);
    one(selector).click();
  }
  function layout(name) {
    const pages = all('.page').filter(visible), current = all('#nav [aria-current="page"]');
    check(pages.length === 1 && pages[0].dataset.page === name, 'wrong visible page: ' + name);
    check(current.length === 1 && current[0].dataset.goto === name && visible(current[0]), 'wrong current nav: ' + name);
    const root = document.documentElement, scroll = Math.max(root.scrollWidth, document.body.scrollWidth);
    check(innerWidth === width, `viewport on ${name}: expected ${width}, got ${innerWidth}`);
    check(scroll <= root.clientWidth + 1, `horizontal overflow on ${name}: ${scroll} > ${root.clientWidth}`);
  }
  function visit(name) {
    const b = one(`#nav button[data-goto="${name}"]`), r = b.getBoundingClientRect();
    check(!b.disabled && b.textContent.trim() && b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)),
      'navigation not reachable: ' + name);
    b.click(); layout(name);
  }
  function closed() {
    for (const selector of ['#btnToggle', '#btnRestart', '[data-act="restart"]', '#btnCheck', '#btnUpdate', '#rollbackItem',
      '[data-open]', '[data-copy]', '[data-sw]', '[data-inp]', '[data-dd]']) {
      one(selector); // a missing control isn't a successful disabled check
      for (const e of all(selector)) check(e.matches('button') ? e.disabled : e.getAttribute('aria-disabled') === 'true' &&
        e.tabIndex < 0 && getComputedStyle(e).pointerEvents === 'none', `not disabled: ${e.id || selector}`);
    }
    check(visible(one('#statusNotice')) && !visible(one('#snapshotStamp')), 'missing unavailable notice or stale snapshot');
    check(!/https?:\/\//i.test(['#localUrl', '#panelUrl', '#lanUrl'].map(text).join(' ')), 'advertised an unavailable endpoint');
  }

  check(!document.hidden && location.pathname === (mock ? '/mock' : '/preview'), 'wrong fixture document');
  layout('home'); closed(); clean();
  if (mock) {
    check(state.statusReads === 1, 'no pending first status read'); state.release();
    await until(() => !one('#btnToggle').disabled, 'fixture status/task head did not unlock controls');
    check(visible(one('#hero.ok')) && text('#infoCore') === 'v1.4.2', 'healthy snapshot not rendered');
    check(text('#localUrl') === 'http://127.0.0.1:3100/v1' && text('#panelUrl') === 'http://127.0.0.1:3101/', 'wrong API/panel text');
    layout('home');
  } else {
    check(!window.ksu && visible(one('#noKsu')) && /浏览器预览/.test(text('#statusWhy')), 'not an explicit browser preview');
  }
  visit('settings');
  check(one('[data-sw="lan"]').getAttribute('aria-checked') === (mock ? 'false' : 'mixed'), 'wrong LAN state');
  visit('update');
  check(mock ? text('#updCur') === 'v1.4.2' && text('#updLatest').includes('v1.4.3') : one('#btnUpdate').disabled, 'wrong update state');
  visit('logs');
  await until(() => text('#logOut').includes(mock ? 'fixture gateway ready' : '浏览器预览'), 'missing gateway log/preview notice');
  if (!mock) check(['#btnLogRefresh', '#btnLogCopy', '#btnLogExport'].every(s => one(s).disabled), 'preview log actions enabled');
  layout('logs'); clean();
  if (mock && width === 360) {
    // A successful bridge read can still revoke a previously healthy sample.
    state.withoutGateway('supervisor_pending'); visit('home');
    await until(() => text('#statusWhy').includes('守护进程已登记'), 'missing pending status reason', 9000);
    closed(); layout('home'); check(text('#heroT') === '网关状态未知', 'pending classified as stopped');
    const finish = state.observeTask();
    state.withoutGateway(''); one('#staleBanner').click();
    const collapse = '.progress-sheet[aria-modal="true"] .progress-collapse';
    await tap(collapse);
    check(one('#btnToggle').disabled && one('[data-sw="lan"]').getAttribute('aria-disabled') === 'true',
      'collapsed task released write controls');
    const reads = state.statusReads;
    await tap('.op-progress-status'); layout('home');
    await until(() => state.statusReads > reads, 'dock did not request a fresh status');
    await tap('.op-progress-logs'); layout('logs');
    await until(() => text('#logOut').includes('fixture supervisor ready'), 'dock did not load the supervisor log');
    await tap('.op-progress-open'); await tap(collapse);
    finish();
    await until(() => !document.querySelector('.op-dock') && !document.body.classList.contains('op-docked') &&
      text('#opReceipt').includes('返回 75'), 'observed task did not close with its receipt');
    // The receipt can arrive before the closing sheet's mask has faded out.
    await tap('#chips [data-tab="gw"]'); visit('home');
    await until(() => !one('#btnToggle').disabled && text('#localUrl') === 'http://127.0.0.1:3100/v1',
      'retry did not restore the verified snapshot');
    check(!visible(one('#statusNotice')), 'stale notice survived recovery');
    visit('logs');
  }
  if (mock && width === 412) {
    // Let one ordinary polling cycle fail after a good snapshot. Don't invoke refresh() or any action.
    state.offline = true; visit('home');
    await until(() => text('#statusWhy').includes('fixture offline'), 'failed read did not replace the snapshot', 9000);
    closed(); layout('home'); check(!one('#hero').classList.contains('ok'), 'stale healthy indicator');
    visit('logs');
  }
  if (mock && width === 1280) {
    state.withoutGateway('port_conflict'); visit('home');
    await until(() => /端口/.test(text('#heroT') + text('#heroS2')) && !one('#btnToggle').disabled,
      'confirmed port conflict did not offer recovery', 9000);
    check(text('#btnToggle').includes('停止') && one('#btnRestart').disabled && one('#btnUpdate').disabled,
      'conflict offered an unrelated mutation');
    check(!/https?:\/\//i.test(text('#localUrl') + text('#panelUrl')), 'conflict advertised a stale listener');
    visit('settings');
    const port = one('[data-inp="port"]');
    check(port.tabIndex === 0 && port.getAttribute('aria-disabled') === 'false' && getComputedStyle(port).pointerEvents !== 'none',
      'cannot edit the port to resolve a conflict');
    state.withoutGateway('status_timeout'); visit('home');
    await until(() => /超时|时间上限/.test(text('#statusWhy')), 'controller timeout not explained', 9000);
    closed(); layout('home'); visit('logs');
  }
  one('#chips [data-tab="gw"]').focus(); // establish a starting point; CDP sends actual keyboard input next
  return document.activeElement.matches('#chips [data-tab="gw"][aria-selected="true"]');
}

async function run(bin) {
  const server = fixtureServer(await readFile(new URL('../module/webroot/index.html', import.meta.url)));
  const dir = await mkdtemp(join(tmpdir(), 'webui-smoke-'));
  let child, closed, stderr = '', label = 'launch';
  try {
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    const origin = `http://127.0.0.1:${server.address().port}`;
    child = spawn(bin, ['--headless=new', '--remote-debugging-pipe', `--user-data-dir=${join(dir, 'profile')}`,
      '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
      '--no-first-run', '--no-default-browser-check', '--disable-dev-shm-usage', '--disable-quic',
      `--proxy-server=${origin}`, '--proxy-bypass-list=<-loopback>', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      'about:blank'], { cwd: dir, env: { ...process.env, HOME: dir, XDG_CONFIG_HOME: dir, XDG_CACHE_HOME: dir },
      stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'], timeout: 90000, killSignal: 'SIGKILL' });
    closed = new Promise(resolve => child.once('close', resolve));
    child.stderr.setEncoding('utf8').on('data', s => { stderr = (stderr + s).slice(-1600); });
    const { events, send } = devtools(child);
    const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
    const page = (method, params) => send(method, params, sessionId);
    const evaluate = async expression => {
      const { result, exceptionDetails } = await page('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (exceptionDetails) throw Error(exceptionDetails.exception?.description || exceptionDetails.text);
      return result.value;
    };
    const key = async (key, vk) => {
      for (const type of ['rawKeyDown', 'keyUp']) await page('Input.dispatchKeyEvent', { type, key, code: key, windowsVirtualKeyCode: vk });
    };
    let url; const denied = [];
    events.on('Fetch.requestPaused', ({ requestId, request, resourceType }) => {
      const allow = request.method === 'GET' && ((request.url === url && resourceType === 'Document') || request.url === origin + '/favicon.ico');
      if (!allow) denied.push(`blocked ${request.method} ${resourceType} request`);
      page(allow ? 'Fetch.continueRequest' : 'Fetch.failRequest', allow ? { requestId } : { requestId, errorReason: 'BlockedByClient' })
        .catch(e => denied.push(e.message));
    });
    await page('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    await page('Page.enable'); await page('Page.bringToFront');
    await page('Page.addScriptToEvaluateOnNewDocument', { source: `(${beforeLoad})(${JSON.stringify(origin)})` });
    for (const [width, height, dpr] of [[360, 800, 3], [412, 915, 2.625], [1280, 800, 1]]) {
      const mobile = width < 600;
      await page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile });
      await page('Emulation.setTouchEmulationEnabled', { enabled: mobile });
      for (const mode of ['preview', 'mock']) {
        label = `${width}x${height} ${mode}`; url = origin + '/' + mode;
        const loaded = once(events, 'Page.loadEventFired', { signal: AbortSignal.timeout(15000) });
        const [nav] = await Promise.all([page('Page.navigate', { url }), loaded]);
        assert.ok(!nav.errorText, nav.errorText);
        assert.equal(await evaluate(`(${exercise})(${width}, ${mode === 'mock'})`), true, 'gateway tab did not take focus');
        await key('ArrowRight', 39);
        assert.equal(await evaluate(`document.activeElement.matches('#chips [data-tab="sup"][aria-selected="true"][tabindex="0"]') &&
          document.querySelector('#chips [data-tab="gw"]').tabIndex === -1 && document.querySelector('#logOut').textContent.includes(
          ${JSON.stringify(mode === 'mock' ? 'fixture supervisor ready' : '浏览器预览')})`), true, 'ArrowRight did not move focus/selection and show the supervisor log');
        await key('Tab', 9);
        assert.equal(await evaluate(`document.activeElement.matches('#logQuery:enabled:focus-visible') &&
          !!document.activeElement.labels[0]?.textContent.trim()`), true, 'Tab did not reach the labelled search field with keyboard focus');
        assert.deepEqual(await evaluate('window.__smoke.errors'), []); assert.deepEqual(denied, []);
        console.log(`PASS webui-smoke: ${label}`);
      }
    }
  } catch (e) {
    throw Error(`${label}: ${e.message}${label === 'launch' && stderr ? '\n' + stderr.trim() : ''}`);
  } finally {
    if (child) {
      child.kill('SIGTERM'); const kill = setTimeout(() => child.kill('SIGKILL'), 2000);
      try { await closed; } finally { clearTimeout(kill); }
    }
    if (server.listening) { const stop = once(server, 'close'); server.close(); server.closeAllConnections(); await stop; }
    await rm(dir, { recursive: true, force: true, maxRetries: 3 });
  }
}

try {
  const args = process.argv.slice(2);
  if (args.length && !(args.length === 1 && args[0] === '--required')) throw Error('usage: node scripts/webui-smoke.mjs [--required]');
  const bin = await findChrome();
  if (bin) await run(bin);
  else if (args.length) throw Error('local Chrome/Chromium required but not found (set CHROME_BIN); no render');
  else console.log('SKIP webui-smoke: no local Chrome/Chromium (set CHROME_BIN); no render');
} catch (e) { console.error('FAIL webui-smoke:', e.message); process.exitCode = 1; }
