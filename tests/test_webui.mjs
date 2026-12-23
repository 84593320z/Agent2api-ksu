// Offline behavioral tests. Execute the actual inline WebUI; no shell, browser, server or device.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../module/webroot/index.html', import.meta.url), 'utf8');
const [, source] = html.match(/<script>([\s\S]*?)<\/script>/);
const body = html.split('<body>')[1].split('<script>')[0];
const tick = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };

// Small DOM double indexed from the shipped markup (not a second hand-written list of controls).
function dom() {
  const downloads = [], clipboard = [], htmlWrites = [], handlers = new Map();
  function matches(el, s) {
    if (s.startsWith('#')) return el.id === s.slice(1);
    if (s.startsWith('.')) return el.classList.contains(s.slice(1));
    if (s.startsWith('[')) { const [, k, v] = s.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/); return v == null ? el.hasAttribute(k) : el.getAttribute(k) === v; }
    return el.tagName === s.toUpperCase();
  }
  class Element {
    constructor(tag) {
      this.tagName = tag.toUpperCase(); if (tag === 'a') this.download = ''; this.children = []; this.attrs = {}; this.dataset = {}; this.style = {}; this.events = {};
      this.className = this._text = this.value = ''; this.disabled = this.hidden = this.checked = false;
      this.scrollTop = 0; this.scrollHeight = this.clientHeight = 100;
      this.classList = { contains: c => this.className.split(/\s+/).includes(c), toggle: (c, on) => {
        const set = new Set(this.className.split(/\s+/).filter(Boolean)); if (on ?? !set.has(c)) set.add(c); else set.delete(c); this.className = [...set].join(' ');
      }, add: c => this.classList.toggle(c,true), remove: c => this.classList.toggle(c,false) };
    }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith('data-')) this.dataset[k.slice(5)] = v;
      if (k === 'class') this.className = v; if (k === 'id' || k === 'value') this[k] = v;
      if (['hidden','disabled','checked'].includes(k)) this[k] = true; if (k === 'tabindex') this.tabIndex = +v;
    }
    getAttribute(k) { return Object.hasOwn(this.attrs,k) ? this.attrs[k] : null; }
    hasAttribute(k) { return k in this.attrs; } removeAttribute(k) { delete this.attrs[k]; }
    appendChild(el) { this.children.push(el); el.parent = this; return el; } append(...els) { els.forEach(el => this.appendChild(el)); }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(el => el !== this); }
    set textContent(t) { this._text = String(t); this.children = []; } get textContent() { return this._text + this.children.map(el => el.textContent).join(''); }
    set innerHTML(t) { htmlWrites.push(String(t)); this.children = []; this._text = ''; parse(String(t), this); } get innerHTML() { return this.textContent; }
    closest(s) { for (let e = this; e; e = e.parent) if (matches(e,s)) return e; return null; }
    *descendants() { for (const el of this.children) { yield el; yield* el.descendants(); } }
    querySelectorAll(query) { const selectors = query.split(','); return [...this.descendants()].filter(el => selectors.some(selector => {
      const [a,b] = selector.split(' '); if (b) return matches(el,b) && !!el.parent?.closest(a); return matches(el,a);
    })); }
    querySelector(s) { return this.querySelectorAll(s)[0] || null; }
    addEventListener(t, cb) { (this.events[t] ||= []).push(cb); } removeEventListener() {}
    focus() { doc.activeElement = this; } select() {} setSelectionRange() {} scrollIntoView() {}
    click() { if (this.disabled) return; if (this.tagName === 'A' && this.download) downloads.push({ name:this.download, href:this.href }); return this.onclick?.(); }
  }
  function parse(markup, root) { const stack = [root];
    for (const [token] of markup.matchAll(/<!--[\s\S]*?-->|<[^>]+>|[^<]+/g)) {
      if (token.startsWith('<!--')) continue;
      if (token.startsWith('</')) { if (stack.length > 1) stack.pop(); continue; }
      if (token[0] !== '<') { stack.at(-1)._text += token; continue; }
      const [,tag,attrs] = token.match(/^<([\w-]+)([\s\S]*?)\/?\s*>$/); const el = new Element(tag);
      for (const [,k,v] of attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) el.setAttribute(k,v ?? '');
      stack.at(-1).appendChild(el); if (!token.endsWith('/>') && !['input','br','hr'].includes(tag)) stack.push(el);
    }
  }
  const root = new Element('body'); parse(body,root);
  const events = new EventTarget();
  const doc = { body:root, hidden:false, activeElement:root, createElement:tag => new Element(tag),
    getElementById:id => root.querySelector('#'+id), querySelectorAll:q => root.querySelectorAll(q), querySelector:q => root.querySelector(q),
    addEventListener:(t,cb) => { events.addEventListener(t,cb); handlers.set(t,() => events.dispatchEvent(new Event(t))); },
    removeEventListener:(t,cb) => events.removeEventListener(t,cb), execCommand:name => { assert.equal(name,'copy'); clipboard.push(root.querySelector('textarea').value); return true; } };
  return { doc, handlers, clipboard, downloads, htmlWrites };
}

const digest = 'b'.repeat(64), rollback = 'rollback --if-core ' + digest;
const running = () => ({ running:true, healthy:true, updating:false, state:'running', mode:'chroot', supervisor_pid:'11', pid:'22', uptime:99,
  core_version:'1.0.0', module_version:'vTest', plugins:0, latest:'v1.1.0', latest_pre:false, latest_source:'github-api', latest_checked:'12:34',
  has_previous:true, previous_version:'0.9.0', rollback_target:digest, blocked:'', db_backup:'2026-02-01 12:00:00', dl_mode:'curl', channel:'stable', auto_update:'1', auto_update_hour:'4',
  lan:false, url_host:'127.0.0.1', port:'3100', panel_port:'3101', live_listener_known:true, live_url_host:'127.0.0.1', live_port:'3100',
  live_panel_port:'3101', live_lan:false, pending_restart:false, lan_ip:'192.0.2.20', keep_awake:false, autostart:true, captcha:'1', dns:'', http_proxy_set:false, http_proxy:'', mirror:'' });
const stopped = () => ({ ...running(), running:false, healthy:false, state:'stopped', pid:'', supervisor_pid:'', live_listener_known:false });
const failed = { errno:1, stderr:'fixture read error', stdout:'' };
function fixture({ status = running(), bridge = 'async', protocol = 'v2', actualDialogs = false, splitClock = false } = {}) {
  const ui = dom(), {doc} = ui; Object.assign(ui, { status, bridge, protocol, cmds:[], ops:[], messages:[], dialogs:[], answers:[], samples:[], blobs:[], clock:1000000, perfClock:1000000 });
  let n = 0, nonce = 0, slot; const timers = new Map(), events = new EventTarget();
  function taskReply(words) {
    if (ui.protocol !== 'v2') return {errno:1, stdout:'用法：uiop start|poll|clear'};
    const [verb,id,base,...args] = words;
    if (verb === 'submit') {
      assert.equal(base, slot?.id || '-'); assert.match(id,/^[0-9a-f]{32}$/);
      const cmd = args.join(' '); ui.ops.push(cmd);
      slot = {id, cmd, labels:[ui.status.core_version, ui.status.previous_version, ui.status.db_backup].join(' '), result:ui.onOp?.(cmd) ?? {rc:0,out:'fixture output'}};
      return {stdout:'V2 STARTED ' + id};
    }
    if (verb === 'rollback-plan') {
      assert.ok(id === slot.id && slot.cmd === rollback && slot.cleared);
      return Promise.resolve(slot.result).then(({rc}) => rc === 2 ? {stdout:`V2 ROLLBACK-PLAN ${id} ${'a'.repeat(64)} ${slot.labels}`} : {errno:1});
    }
    if (verb === 'clear-if') { assert.equal(id,slot.id); slot.cleared = true; return {stdout:'V2 CLEARED ' + id}; }
    assert.equal(verb,'status');
    if (!id && (!slot || slot.cleared)) return {stdout:'V2 NONE ' + (slot?.id || '-')};
    if (id && id !== slot?.id) return {stdout:'V2 STALE ' + id};
    const {cmd,result} = slot; return Promise.resolve(result).then(({rc,out}) => ({stdout:`V2 DONE ${slot.id} ${rc}\n${cmd}\n1\n${out}`}));
  }
  class Clock extends Date { constructor(...args) { super(...(args.length ? args : [ui.clock])); } static now() { return ui.clock; } }
  class LocalURL extends URL { static createObjectURL(blob) { ui.blobs.push(blob); return 'blob:local-test'; } static revokeObjectURL() {} }
  const w = { document:doc, navigator:{}, Date:Clock, URL:LocalURL, Blob, ui,
    ...(splitClock ? { performance:{now:() => ui.perfClock} } : {}),
    setTimeout:(cb,ms) => { timers.set(++n,{cb,ms}); return n; }, clearTimeout:id => timers.delete(id), setInterval:() => ++n, clearInterval() {},
    crypto:{getRandomValues:bytes => bytes.fill(++nonce)}, requestAnimationFrame:cb => cb(),
    addEventListener:(...a) => events.addEventListener(...a), removeEventListener:(...a) => events.removeEventListener(...a),
    dispatchEvent:e => events.dispatchEvent(e), scrollTo() {}, getSelection:() => null };
  if (bridge !== 'none') w.ksu = { exec() { throw Error('sync bridge forbidden'); }, toast:t => ui.messages.push(t) };
  if (bridge === 'async') w.ksu.spawn = (cmd,_a,_o,handle) => {
    ui.cmds.push(cmd); let result;
    if (cmd.endsWith(' status-json')) result = ui.samples.length ? ui.samples.shift() : ui.status;
    else if (cmd.includes(' uiop ')) { const words = cmd.split(' uiop ')[1].split(' '); result = ui.onWire?.(words) ?? taskReply(words); }
    else result = ui.onCommand?.(cmd) || { errno:1, stderr:'unexpected fixture command' };
    Promise.resolve(result).then(r => {
      if (!r || !('stdout' in r || 'errno' in r || 'stderr' in r)) r = { stdout:JSON.stringify(r) };
      const h = w[handle]; if (r.stdout) h.stdout.emit('data',r.stdout); if (r.stderr) h.stderr.emit('data',r.stderr); h.emit('exit',r.errno ?? 0);
    });
  };
  w.window = w; const context = vm.createContext(w); ui.run = js => vm.runInContext(js,context,{timeout:5000}); ui.window = w;
  ui.run(source);  // including actual startup, click binding, status-json decode and DOM rendering
  // Supply user decisions; leave the actual task, status and result/DOM handlers connected.
  ui.answer = async args => { ui.dialogs.push(args); return await ui.answers.shift() ?? {index:0}; };
  if (!actualDialogs) ui.run(`dialog = args => ui.answer(args); dropdown = async () => (await ui.answer({dropdown:true})).value;`);
  ui.advance = ms => { for (const [k,t] of [...timers]) if (t.ms === ms) { timers.delete(k); t.cb(); } };
  ui.elapse = ms => { ui.clock += ms; ui.perfClock += ms; };
  ui.id = id => { const el = doc.getElementById(id); assert.ok(el,id); return el; };
  ui.row = selector => { const el = doc.querySelector(selector); assert.ok(el,selector); return el; };
  ui.fire = sel => ui.row(sel).onclick(); // deliberately invoke even disabled rows/buttons; CSS isn't authorization
  ui.refresh = () => ui.run('refresh()'); ui.result = () => ui.id('updResultText').textContent;
  return ui;
}
const yes = {index:1};
const writes = ['#btnToggle','#btnRestart','[data-act="restart"]','#btnCheck','#btnUpdate','#rollbackItem','[data-sw="lan"]','[data-sw="awake"]','[data-sw="autostart"]','[data-sw="captcha"]','[data-inp="port"]','[data-inp="dns"]','[data-inp="mirror"]','[data-inp="proxy"]','[data-dd="channel"]','[data-dd="autoupd"]','[data-dd="autohour"]'];
async function assertClosed(ui) {
  const before = [ui.cmds.length, ui.ops.length, ui.dialogs.length, ui.clipboard.length];
  for (const selector of [...writes,'[data-copy="localUrl"]','[data-copy="lanUrl"]','[data-open="/"]','[data-open="/m"]']) {
    const el = ui.row(selector); await el.onclick(); assert.ok(el.disabled || el.getAttribute('aria-disabled') === 'true', selector);
  }
  for (const btn of ui.doc.querySelectorAll('[data-act="restart"]')) { await btn.onclick(); assert.ok(btn.disabled); }
  assert.deepEqual([ui.cmds.length,ui.ops.length,ui.dialogs.length,ui.clipboard.length],before);
}

test('HTML defaults and cold async read: no enabled writes, copy or open', async () => {
  assert.match(html,/关闭仅影响下次开机，不会停止当前服务/);
  const raw = dom(); for (const sel of [...writes,'[data-copy="localUrl"]','[data-open="/"]']) {
    const el = raw.doc.querySelector(sel); assert.ok(el.disabled || el.getAttribute('aria-disabled') === 'true',sel);
  }
  const first = deferred(), ui = fixture({status:first.promise}); await assertClosed(ui);
  first.resolve(running()); await tick(); assert.equal(ui.id('btnToggle').disabled,false);
});

test('polling recovers a failed initial read or missing task head using reads only', async () => {
  for (const options of [{status:failed},{protocol:'v1'}]) {
    const ui = fixture(options); await tick(); assert.equal(ui.id('btnRestart').disabled,true);
    ui.status = running(); ui.protocol = 'v2';
    if (options.status === failed) ui.clock += 1000;
    await ui.run('tick()'); await tick(); assert.equal(ui.id('btnRestart').disabled,false);
    assert.equal(ui.id('statusNotice').hidden,true);
    const reads = ui.cmds.length; await ui.run('tick()'); await tick();
    assert.equal(ui.cmds.length,reads+1); assert.ok(ui.cmds.at(-1).endsWith(' status-json'));
    assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
  }
});

test('late boot readiness stays read-only, exhausts fast retries into 30s reads, then restores trusted UI', async () => {
  const uncertain = {...stopped(),state:'unknown',state_reason:'fd_list',live_listener_known:false};
  const ui = fixture({status:uncertain}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const poll = async (delay, reply = uncertain) => {
    ui.samples.push(reply); ui.clock += delay; ui.advance(delay); await tick(); await tick();
  };
  assert.equal(reads(),1); assert.equal(ui.run('statusErrorCode'),'fd_list');
  for (const delay of [1000,2000,4000,6000,10000]) await poll(delay);
  assert.equal(reads(),6); assert.equal(ui.run('statusRetryCount'),5);
  assert.match(ui.id('statusWhy').textContent,/快速重试暂歇/);
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);
  for (let elapsed = 0; elapsed < 25000; elapsed += 5000) {
    ui.clock += 5000; await ui.run('tick()'); await tick();
    assert.equal(reads(),6,'ordinary 5s ticks must not poll before the slow deadline');
  }
  ui.clock += 4999; await ui.run('tick()'); await tick();
  assert.equal(reads(),6,'ordinary tick at 29,999ms must not poll early');
  ui.samples.push(uncertain); ui.clock += 1; ui.advance(30000); await tick(); await tick();
  assert.equal(reads(),7,'the exhausted state keeps a 30s read-only cadence');
  await poll(30000); assert.equal(reads(),8,'slow observation continues without a fast retry burst');

  await poll(30000,running());
  assert.equal(reads(),9); assert.equal(ui.id('btnToggle').disabled,false);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
  assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:3101/');
  assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
});

test('read retry budgets advance monotonically from transient to handoff to preparing', async () => {
  const replies = [
    ...Array(6).fill({...stopped(),state:'unknown',state_reason:'fd_list',live_listener_known:false}),
    ...Array(6).fill({...stopped(),state:'unknown',state_reason:'lifecycle_busy',startup_phase:'handoff',live_listener_known:false}),
    ...Array(6).fill({...stopped(),state:'unknown',state_reason:'supervisor_pending',running:true,pid:'',supervisor_pid:'11',startup_phase:'preparing',live_listener_known:false}),
  ];
  const initial = replies.shift();
  const ui = fixture({status:initial}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const poll = async delay => { ui.samples.push(replies.shift()); ui.clock += delay; ui.advance(delay); await tick(); await tick(); };
  for (const delay of [1000,2000,4000,6000,10000]) await poll(delay);
  assert.equal(reads(),6);
  await poll(30000); // first handoff observation is a slow read after ordinary budget exhaustion
  assert.equal(ui.run('statusErrorCode'),'lifecycle_busy'); assert.equal(ui.run('statusRetryCount'),0);
  assert.equal(ui.id('heroT').textContent,'设备操作正在交接');
  assert.match(ui.id('heroS2').textContent,/只读追踪进度，不会重复启动/);
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);
  for (const delay of [2000,4000,8000,15000,30000]) await poll(delay);
  assert.equal(reads(),12); assert.equal(ui.run('statusErrorCode'),'lifecycle_busy');
  await poll(30000); // a new slow read discovers the next ranked stage
  assert.equal(reads(),13); assert.equal(ui.run('statusErrorCode'),'supervisor_pending');
  assert.equal(ui.id('heroT').textContent,'网关正在启动');
  assert.match(ui.id('heroS1').textContent,/守护进程已登记.*不会重复启动/);
  assert.match(ui.id('heroS2').textContent,/不会重复启动/);
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);
  assert.equal(ui.run('statusRetryCount'),0);
  for (const delay of [2000,4000,8000,15000,30000]) await poll(delay);
  assert.equal(reads(),18); assert.equal(ui.run('statusRetryCount'),5);
  // Returning to a lower phase cannot mint another stage budget.
  ui.samples.push({...stopped(),state:'unknown',state_reason:'lifecycle_busy',live_listener_known:false});
  ui.clock += 30000; ui.advance(30000); await tick(); await tick();
  assert.equal(reads(),19); assert.equal(ui.run('statusErrorCode'),'lifecycle_busy');
  assert.equal(ui.run('statusRetryCount'),5,'a lower stage cannot replenish the preparing budget');
  ui.clock += 10000; ui.advance(10000); await tick();
  assert.equal(reads(),19,'stage oscillation must not restart a fast retry sequence');
  assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => c.endsWith(' status-json')));
});

test('bridge loss at slow deadline recovers via ordinary ticks without a 5s retry loop', async () => {
  const uncertain = {...stopped(),state:'unknown',state_reason:'fd_list',live_listener_known:false};
  const ui = fixture({status:uncertain}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const poll = async delay => { ui.samples.push(uncertain); ui.clock += delay; ui.advance(delay); await tick(); await tick(); };
  for (const delay of [1000,2000,4000,6000,10000]) await poll(delay);
  assert.equal(reads(),6);
  const spawn = ui.window.ksu.spawn;
  ui.clock += 30000; delete ui.window.ksu.spawn; ui.advance(30000); await tick();
  assert.equal(reads(),6,'a slow deadline with no bridge cannot dispatch');
  for (let i = 0; i < 3; i++) {
    ui.clock += 5000; await ui.run('tick()'); await tick();
    assert.equal(reads(),6,'ordinary ticks while bridge is absent do not poll');
  }

  ui.window.ksu.spawn = spawn; ui.samples.push(uncertain); ui.clock += 5000;
  await ui.run('tick()'); await tick(); await tick();
  assert.equal(reads(),7,'bridge return permits one ordinary-tick read');
  assert.equal(ui.run('statusErrorCode'),'fd_list');
  for (let i = 0; i < 5; i++) {
    ui.clock += 5000; await ui.run('tick()'); await tick();
    assert.equal(reads(),7,'failed recovery stays on the slow cadence, not 5s polling');
  }
  ui.samples.push(running()); ui.clock += 5000; ui.advance(30000); await tick(); await tick();
  assert.equal(reads(),8); assert.equal(ui.id('btnToggle').disabled,false);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
  assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:3101/');
  assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
});

test('manual retry renews bounded current-stage budget; stable health permits another failure budget', async () => {
  const pending = {...stopped(),running:true,state:'unknown',state_reason:'supervisor_pending',startup_phase:'preparing',supervisor_pid:'11',pid:'',live_listener_known:false};
  const ui = fixture({status:pending}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const retry = async delay => { ui.samples.push(pending); ui.clock += delay; ui.advance(delay); await tick(); await tick(); };
  for (const delay of [2000,4000,8000,15000,30000]) await retry(delay);
  assert.equal(reads(),6); assert.equal(ui.run('statusRetryCount'),5);
  assert.equal(ui.id('heroT').textContent,'网关正在启动');
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);

  ui.samples.push(pending); await ui.fire('#staleBanner'); await tick();
  assert.equal(reads(),7,'manual retry reads immediately'); assert.equal(ui.run('statusRetryCount'),0);
  assert.equal(ui.run('statusErrorCode'),'supervisor_pending');
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);
  ui.samples.push(pending); ui.clock += 2000; ui.advance(2000); await tick(); await tick();
  assert.equal(reads(),8,'manual retry reopens the normal first fast backoff');
  ui.samples.push(running()); ui.clock += 4000; ui.advance(4000); await tick(); await tick();
  assert.equal(reads(),9); assert.equal(ui.id('btnToggle').disabled,false);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
  assert.deepEqual(ui.ops,[]);

  ui.samples.push(pending); ui.clock += 5000; await ui.run('tick()'); await tick(); await tick();
  assert.equal(reads(),10); assert.equal(ui.run('statusErrorCode'),'supervisor_pending');
  ui.samples.push(running()); ui.clock += 2000; ui.advance(2000); await tick(); await tick();
  assert.equal(reads(),11,'a second failure after trusted stable health gets a fresh fast budget');
  assert.equal(ui.id('btnToggle').disabled,false); assert.deepEqual(ui.ops,[]);
});

test('exhausted boot progress foreground duplicates coalesce into one trusted read', async () => {
  const pending = {...stopped(),running:true,state:'unknown',state_reason:'supervisor_pending',startup_phase:'preparing',supervisor_pid:'11',pid:'',live_listener_known:false};
  const ui = fixture({status:pending}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  for (const delay of [2000,4000,8000,15000,30000]) {
    ui.samples.push(pending); ui.clock += delay; ui.advance(delay); await tick(); await tick();
  }
  assert.equal(reads(),6); assert.equal(ui.run('statusRetryCount'),5);
  assert.equal(ui.id('heroT').textContent,'网关正在启动');
  assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);

  ui.samples.push(running());
  ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
  ui.window.dispatchEvent(new Event('pagehide'));
  ui.doc.hidden = false; ui.window.dispatchEvent(new Event('pageshow'));
  ui.handlers.get('visibilitychange')(); await tick(); await tick();
  assert.equal(reads(),7,'visibility/pageshow duplicates produce one immediate read');
  assert.equal(ui.id('btnToggle').disabled,false);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
  assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:3101/');
  assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
});

test('monotonic slow deadline survives wall-clock rollback and fast-forward at t=60s', async () => {
  const pending = {...stopped(),running:true,state:'unknown',state_reason:'supervisor_pending',startup_phase:'preparing',supervisor_pid:'11',pid:'',live_listener_known:false};
  for (const skew of [-600000,600000]) {
    const ui = fixture({status:pending,splitClock:true}); await tick(); await tick();
    const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
    for (const delay of [2000,4000,8000,15000,30000]) {
      ui.samples.push(pending); ui.elapse(delay); ui.advance(delay); await tick(); await tick();
    }
    assert.equal(ui.perfClock,1059000); // five retries end at t=59s, then verify t=60s below
    assert.equal(reads(),6); assert.equal(ui.run('statusRetryCount'),5);
    assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);

    ui.samples.push(running()); ui.perfClock += 1000; ui.clock += 1000 + skew;
    await ui.run('tick()'); await tick();
    assert.equal(reads(),6,`ordinary tick at monotonic t=60s must not be pulled by wall-clock skew ${skew}`);
    for (let i = 0; i < 5; i++) {
      ui.elapse(5000); await ui.run('tick()'); await tick();
      assert.equal(reads(),6,`no 5s poll before monotonic 30s deadline (${skew})`);
    }
    ui.elapse(3999); await ui.run('tick()'); await tick();
    assert.equal(reads(),6,`29,999ms remains early after skew ${skew}`);
    ui.elapse(1); ui.advance(30000); await tick(); await tick();
    assert.equal(reads(),7,`slow read fires at its monotonic deadline despite wall-clock skew ${skew}`);
    assert.equal(ui.id('btnToggle').disabled,false);
    assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
    assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:3101/');
    assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
  }
});

test('initial fd_list fast retries keep progressing through wall-clock rollback', async () => {
  const uncertain = {...stopped(),state:'unknown',state_reason:'fd_list',live_listener_known:false};
  const ui = fixture({status:uncertain,splitClock:true}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  assert.equal(reads(),1); assert.equal(ui.id('btnToggle').disabled,true); await assertClosed(ui);
  ui.perfClock += 500; ui.clock -= 600000;
  await ui.run('tick()'); await tick();
  assert.equal(reads(),1,'a backward wall-clock shift cannot cause an early retry');
  ui.samples.push(uncertain); ui.perfClock += 500; ui.clock += 500; ui.advance(1000); await tick(); await tick();
  assert.equal(reads(),2,'the initial 1s fast retry still arrives on monotonic time');
  ui.samples.push(running()); ui.elapse(2000); ui.advance(2000); await tick(); await tick();
  assert.equal(reads(),3); assert.equal(ui.id('btnToggle').disabled,false);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
  assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:3101/');
  assert.deepEqual(ui.ops,[]); assert.ok(ui.cmds.every(c => / (status-json|uiop status)$/.test(c)));
});

test('verified gateway health probation is labeled as startup and read automatically', async () => {
  const ui = fixture({status:{...running(),healthy:false,health_state:'unknown',startup_phase:'health'}}); await tick();
  assert.match(ui.id('heroT').textContent,/正在确认网关健康/);
  assert.match(ui.id('heroS2').textContent,/无需再次启动/);
  assert.equal(ui.id('localUrl').textContent,'当前不可用');
  assert.deepEqual(ui.ops,[]);
});

test('a status read discarded during page navigation does not consume retry budget', async () => {
  const uncertain = {...stopped(),state:'unknown',state_reason:'fd_list'};
  const ui = fixture({status:uncertain}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  assert.equal(reads(),1); assert.equal(ui.run('statusRetryCount'),0);

  const late = deferred(); ui.samples.push(late.promise,uncertain);
  ui.clock += 1000; const inFlight = ui.run('tick()'); await tick(); await tick();
  assert.equal(reads(),2); assert.equal(ui.run('statusRetryCount'),0);
  ui.window.dispatchEvent(new Event('pagehide')); ui.window.dispatchEvent(new Event('pageshow'));
  const resumed = ui.run('refreshQueued'); assert.ok(resumed);
  late.resolve(uncertain); await Promise.all([inFlight,resumed]); await tick();
  assert.equal(reads(),3);
  assert.equal(ui.run('statusRetryCount'),1); // only the visible, current-generation failure counts
  assert.equal(ui.run('freshStatus()'),null); assert.deepEqual(ui.ops,[]);
});

test('visibility-only hiding invalidates late status success and failure', async () => {
  for (const reply of [running(), failed]) {
    const ui = fixture(); await tick(); await tick();
    const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
    const late = deferred(); ui.samples.push(late.promise);
    ui.clock += 1000; const inFlight = ui.run('tick()'); await tick();
    assert.equal(reads(),2);
    ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
    late.resolve(reply); await inFlight; await tick();
    assert.equal(reads(),2);
    assert.equal(ui.run('statusErrorCode'),'');
    assert.equal(ui.run('statusRetryCount'),0);
    assert.equal(ui.run('freshStatus()'),null);
    assert.match(ui.id('statusWhy').textContent,/页面可见性已变化/);
  }
});

test('status failures arriving after hidden state or bridge loss do not replace current state', async () => {
  const unknown = {...stopped(),state:'unknown',state_reason:'db_open'};
  for (const scenario of [
    {name:'hidden unknown', reply:unknown, hide:true},
    {name:'hidden bridge error', reply:failed, hide:true},
    {name:'lost bridge unknown', reply:unknown, bridgeLost:true},
    {name:'lost bridge error', reply:failed, bridgeLost:true},
  ]) {
    const ui = fixture(); await tick(); await tick();
    const previous = ui.run('S'), previousTime = ui.run('statusUpdatedAt');
    assert.equal(previous.state,'running',scenario.name);
    const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
    const late = deferred(); ui.samples.push(late.promise);
    const inFlight = ui.run('refresh(false,false,true)'); await tick();
    assert.equal(reads(),2,scenario.name);

    if (scenario.hide) ui.doc.hidden = true; // Intentionally no visibilitychange/pagehide dispatch.
    if (scenario.bridgeLost) delete ui.window.ksu.spawn;
    late.resolve(scenario.reply); await inFlight; await tick();

    assert.equal(ui.run('statusErrorCode'),'','stale failure must not replace the prior error state');
    assert.equal(ui.run('statusUnknownObservation'),false,scenario.name);
    assert.equal(ui.run('statusRetryCount'),0,scenario.name);
    assert.equal(ui.run('statusRetryAfter'),0,scenario.name);
    assert.equal(ui.run('statusUpdatedAt'),previousTime,scenario.name);
    assert.equal(ui.run('S'),previous,scenario.name);
    assert.equal(ui.ops.length,0,scenario.name);
    assert.equal(reads(),2,scenario.name);
  }
});

test('invalid JSON or schema stays fail-closed without spending automatic retry budget', async () => {
  const malformed = {stdout:'{not-json'}, invalidSchema = {stdout:JSON.stringify({...running(),healthy:'yes'})};
  for (const reply of [malformed,invalidSchema]) {
    const ui = fixture(); await tick(); await tick();
    const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
    ui.samples.push(reply); await ui.refresh(); await tick();
    assert.equal(ui.run('statusErrorCode'),'protocol_error');
    assert.equal(ui.run('statusRetryCount'),0); assert.equal(ui.run('freshStatus()'),null);
    const failedReads = reads(); ui.clock += 60000; await ui.run('tick()');
    assert.equal(reads(),failedReads); assert.deepEqual(ui.ops,[]); await assertClosed(ui);
    ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
    ui.doc.hidden = false; ui.handlers.get('visibilitychange')(); await tick();
    assert.equal(reads(),failedReads); assert.equal(ui.run('statusRetryCount'),0);
  }
});

test('explicit unknown is a valid fail-closed state, not a corrupt response or a stopped gateway', async () => {
  const ui = fixture({status:{...stopped(),state:'unknown'}}); await tick();
  assert.equal(ui.id('heroT').textContent,'网关状态未知');
  assert.match(ui.id('statusWhy').textContent,/无法确认旧网关及其写入进程已停止/);
  assert.match(ui.id('lanState').textContent,/实际监听：未知/);
  assert.equal(ui.id('statusNotice').hidden,false);
  assert.equal(ui.id('localUrl').textContent,'—');
  assert.equal(ui.id('panelUrl').textContent,'—');
  assert.equal(ui.id('btnToggle').textContent,'状态未知');
  assert.equal(ui.id('btnToggle').disabled,true);
  assert.equal(ui.id('btnLogRefresh').disabled,false); // observation remains available
  await assertClosed(ui);
  ui.status = stopped(); await ui.fire('#staleBanner'); await tick();
  assert.equal(ui.id('statusNotice').hidden,true);
  assert.equal(ui.id('btnToggle').textContent,'启动');
  assert.equal(ui.id('btnToggle').disabled,false);
  assert.deepEqual(ui.ops,[]);
  ui.samples.push({...stopped(),state:'unknown',live_listener_known:true});
  assert.equal(await ui.refresh(),null); assert.match(ui.id('statusWhy').textContent,/记录不一致/);
});

test('unknown status explains the observation without enabling writes or echoing untrusted text', async () => {
  const ui = fixture(); await tick();
  for (const [state_reason, message, extra] of [
    ['db_open', /仍有进程打开了数据库/], ['fd_list', /无法完整列出/], ['fd_target', /复查后仍无法识别/],
    ['fd_changed', /文件列表发生变化/], ['core_lock', /内核锁/], ['lifecycle_busy', /设备操作正在交接/], ['records', /运行记录/, {pid:'22'}],
    ['legacy_listener', /无法确认旧网关已停止/],
    ['supervisor_pending', /守护进程已登记/, {running:true, supervisor_pid:'11'}],
    ['proc_changed', /进程发生变化/], ['db_identity', /数据库文件身份/], ['db_changed', /数据库主文件或辅助文件发生变化/],
    ['unexpected-private-text', /无法确认旧网关/], [42, /记录不一致/]
  ]) {
    ui.samples.push({...stopped(),state:'unknown',state_reason,...extra});
    await ui.fire('#staleBanner');
    assert.equal(ui.run('freshStatus()'),null);
    assert.match(ui.id('statusWhy').textContent,message);
    assert.doesNotMatch(ui.id('statusWhy').textContent,/unexpected-private-text/);
    await assertClosed(ui);
  }
  ui.samples.push({...stopped(),state_reason:'db_open'});
  assert.equal(await ui.refresh(),null); await assertClosed(ui);
  assert.deepEqual(ui.ops,[]);
});

test('foreground recovery rechecks a nonretryable unknown once without consuming retry budget', async () => {
  for (const reason of ['db_open','records','old_session','db_identity']) {
    const unknown = {...stopped(),state:'unknown',state_reason:reason};
    const ui = fixture({status:unknown}); await tick(); await tick();
    const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
    assert.equal(reads(),1); assert.equal(ui.run('statusErrorCode'),reason);
    assert.equal(ui.run('statusRetryCount'),0);

    ui.samples.push(unknown);
    ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
    ui.window.dispatchEvent(new Event('pagehide'));
    ui.doc.hidden = false;
    ui.window.dispatchEvent(new Event('pageshow'));
    ui.handlers.get('visibilitychange')(); // Duplicate foreground signal must not invalidate or reread.
    await tick(); await tick();
    assert.equal(reads(),2,reason);
    assert.equal(ui.run('statusErrorCode'),reason);
    assert.equal(ui.run('statusRetryCount'),0);
    assert.equal(ui.run('freshStatus()'),null);
    assert.deepEqual(ui.ops,[]);

    ui.clock += 60000; await ui.run('tick()'); await tick();
    assert.equal(reads(),2,reason); // Still nonretryable after the explicit foreground observation.
    ui.samples.push(stopped()); await ui.fire('#staleBanner'); await tick();
    assert.equal(reads(),3,reason); // Manual staleBanner remains the explicit recovery path.
    assert.equal(ui.id('btnToggle').textContent,'启动');
    assert.deepEqual(ui.ops,[]);
  }
});

test('foreground recovery queues behind a stale in-flight read only once', async () => {
  const unknown = {...stopped(),state:'unknown',state_reason:'db_open'};
  const ui = fixture({status:unknown}); await tick(); await tick();
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const late = deferred(); ui.samples.push(late.promise,stopped());
  const staleRead = ui.refresh(); await tick(); assert.equal(reads(),2);

  ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
  ui.window.dispatchEvent(new Event('pagehide'));
  ui.doc.hidden = false; ui.window.dispatchEvent(new Event('pageshow'));
  ui.handlers.get('visibilitychange')();
  const queued = ui.run('refreshQueued'); assert.ok(queued);
  assert.equal(reads(),2);
  late.resolve(unknown);
  await Promise.all([staleRead,queued]); await tick();
  assert.equal(reads(),3);
  assert.equal(ui.run('freshStatus()')?.state,'stopped');
  assert.equal(ui.run('statusRetryCount'),0);
  assert.deepEqual(ui.ops,[]);
});

test('ordinary browser and sync-only manager are preview, not a gateway', async () => {
  for (const bridge of ['none','sync']) {
    const ui = fixture({bridge}); await tick(); await assertClosed(ui); await ui.fire('#staleBanner');
    assert.deepEqual(ui.cmds,[]); assert.equal(ui.id('btnLogRefresh').disabled,true);
    assert.match(ui.id('statusWhy').textContent,bridge === 'none' ? /浏览器预览/ : /异步/);
    await ui.fire('#plgCard'); assert.match(ui.dialogs.at(-1).summary,/未取得插件数量/); assert.equal(ui.dialogs.at(-1).buttons.length,1);
    await ui.fire('#guideItem'); assert.match(ui.dialogs.at(-1).summary,/④/); assert.doesNotMatch(ui.dialogs.at(-1).summary,/http:\/\//);
  }
});

test('stale even before repaint; failed refresh inside TTL, invalid JSON and inconsistent processes revoke controls', async () => {
  const ui = fixture(); await tick(); ui.clock += 16000;
  assert.equal(ui.id('btnRestart').disabled,false); await assertClosed(ui); // age check inside handler
  assert.equal(ui.id('lanItem').hidden,true); assert.equal(ui.id('localUrl').textContent,'—');
  assert.equal(ui.id('btnLogRefresh').disabled,false); await ui.fire('#staleBanner'); assert.equal(ui.id('btnRestart').disabled,false);
  for (const bad of [failed,{stdout:'{"running":'}, { ...running(), healthy:'true' }, { ...stopped(),pid:'22' }, { ...stopped(),healthy:true },
    { ...stopped(),state:'unknown',supervisor_pid:'22' }, { ...running(),state:'unknown' }]) {
    ui.samples.push(bad); assert.equal(await ui.refresh(),null); await assertClosed(ui);
    assert.equal(ui.id('statusNotice').hidden,false); assert.equal(ui.id('updCur').textContent,'—'); await ui.refresh();
  }
  delete ui.window.ksu.spawn; await assertClosed(ui); assert.match(ui.id('statusWhy').textContent,/异步/);
});

test('click preflights after confirmation; blocked target, changed process or background cannot dispatch', async () => {
  const ui = fixture(); await tick(); ui.answers.push(yes); ui.samples.push({...running(),blocked:'1.1.0'}); await ui.fire('#btnUpdate');
  assert.deepEqual(ui.ops,[]); assert.equal(ui.id('btnUpdate').disabled,true); assert.equal(ui.id('blockedItem').hidden,false);
  for (const el of [ui.id('btnRestart'),...ui.doc.querySelectorAll('[data-act="restart"]')]) {
    await ui.refresh(); ui.samples.push({...running(),pid:'23'}); await el.onclick(); assert.deepEqual(ui.ops,[]);
  }
  await ui.refresh(); const answer = deferred(); ui.answers.push(answer.promise); const click = ui.fire('[data-sw="lan"]');
  ui.doc.hidden = true; ui.handlers.get('visibilitychange')(); ui.doc.hidden = false; ui.handlers.get('visibilitychange')(); await tick();
  answer.resolve(yes); await click; assert.deepEqual(ui.ops,[]);
});

test('validation in settings handlers, single intent and failed readback cannot claim a saved setting', async () => {
  const ui = fixture(); await tick(); ui.answers.push({index:1,value:'3200'}); ui.samples.push(running(),failed);
  ui.onCommand = cmd => { assert.match(cmd,/ set AGENT2API_PROXY_PORT '3200'$/); return {errno:0}; };
  await ui.fire('[data-inp="port"]'); assert.match(ui.messages.at(-1),/无法确认/); assert.equal(ui.id('btnToggle').disabled,true);
  assert.equal(ui.cmds.filter(c => c.includes(' set ')).length,1);
  await ui.fire('#staleBanner'); const gate = deferred(); ui.samples.push(gate.promise); const first = ui.fire('#btnRestart'); await ui.fire('#btnRestart');
  assert.deepEqual(ui.ops,[]); gate.resolve(running()); await first; assert.deepEqual(ui.ops,['restart']);
});

test('empty DNS removes the override and shows the effective module defaults after readback', async () => {
  const ui = fixture({status:{...running(),dns:'192.0.2.9'}}); await tick();
  const defaults = '192.0.2.1 192.0.2.2 2001:db8::1';
  ui.onCommand = () => { Object.assign(ui.status, {dns:defaults,dns_default:defaults,dns_override:false}); return {errno:0}; };
  ui.answers.push({index:1,value:''}); await ui.fire('[data-inp="dns"]');
  assert.ok(ui.dialogs[0].input.validate('192.0.2.01') !== true);
  assert.equal(ui.dialogs[0].input.validate(defaults),true);
  assert.deepEqual(ui.cmds.filter(c => / (un)?set /.test(c)).map(c => c.split('agent2api-ctl ')[1]),['unset A2A_DNS']);
  assert.equal(ui.id('v-dns').textContent,defaults); assert.match(ui.messages.at(-1),/重启后生效/);
  assert.equal(ui.id('restartBanner2').hidden,false);
  ui.onCommand = () => { delete ui.status.dns; return {errno:0}; };
  ui.answers.push({index:1,value:''}); await ui.fire('[data-inp="dns"]');
  assert.match(ui.messages.at(-1),/无法确认/); assert.match(ui.id('v-dns').textContent,/未知/);
});

test('resetting DNS while already on the defaults leaves the restart banner hidden', async () => {
  const ui = fixture({status:{...running(),dns:'192.0.2.1',dns_default:'192.0.2.1',dns_override:false}}); await tick();
  ui.onCommand = () => ({errno:0}); ui.answers.push({index:1,value:''}); await ui.fire('[data-inp="dns"]');
  assert.equal(ui.id('restartBanner2').hidden,true); assert.match(ui.messages.at(-1),/未变化/);
});

test('a valid DNS address is not proof of a reset without matching defaults and an explicit false override', async () => {
  const dns = '192.0.2.23';
  for (const fields of [{}, {dns_default:dns}, {dns_default:dns,dns_override:null},
    {dns_default:dns,dns_override:true}, {dns_default:'192.0.2.9',dns_override:false}]) {
    const ui = fixture({status:{...running(),dns:'192.0.2.74'}}); await tick();
    ui.onCommand = () => { ui.status = {...running(),dns,...fields}; return {errno:0}; };
    ui.answers.push({index:1,value:''}); await ui.fire('[data-inp="dns"]');
    assert.match(ui.messages.at(-1),/无法确认/); assert.equal(ui.id('restartBanner2').hidden,true);
    assert.equal(ui.cmds.filter(c => c.endsWith(' unset A2A_DNS')).length,1);
  }
});

test('hidden mirror summary is never an editable address and clearing it needs confirmation', async () => {
  const hidden = '已配置（地址已隐藏）', ui = fixture(); await tick();
  ui.onCommand = () => { ui.status.mirror = hidden; return {errno:0}; };
  ui.answers.push({index:1,value:'https://mirror.example/release/'}); await ui.fire('[data-inp="mirror"]');
  assert.match(ui.messages.at(-1),/已隐藏/); assert.equal(ui.id('v-mirror').textContent,hidden);
  ui.answers.push({index:1,value:''},{index:0}); await ui.fire('[data-inp="mirror"]');
  assert.equal(ui.dialogs[1].input.value,''); assert.match(ui.dialogs[2].title,/清除/);
  assert.equal(ui.cmds.filter(c => c.includes(' set ')).length,1);
  ui.onCommand = () => { ui.status.mirror = ''; return {errno:0}; };
  ui.answers.push({index:1,value:''},yes); await ui.fire('[data-inp="mirror"]');
  assert.ok(ui.cmds.some(c => c.endsWith(" set A2A_UPDATE_MIRROR ''")));
  assert.equal(ui.id('v-mirror').textContent,'未设置（直连 GitHub）');
  assert.equal(ui.cmds.some(c => c.includes(hidden)),false);
});

test('missing switch or dropdown readback is never proof of saving the fallback value', async () => {
  for (const [selector,key,value] of [['[data-sw="autostart"]','autostart'],['[data-dd="autoupd"]','auto_update','2']]) {
    const ui = fixture(); await tick(); ui.answers.push({value});
    ui.onCommand = () => { delete ui.status[key]; return {errno:0}; };
    await ui.fire(selector); assert.match(ui.messages.at(-1),/无法确认/);
    assert.equal(ui.row(selector).getAttribute('aria-disabled'),'true');
  }
});

test('separate live API / panel and requested LAN, unknown record never advertises LAN', async () => {
  const ui = fixture(); await tick();
  const drift = {...running(),lan:false,live_lan:true,live_host:'0.0.0.0',live_port:'4100',live_panel_port:'4101',pending_restart:true};
  ui.status = drift; await ui.refresh(); assert.equal(ui.id('restartBanner2').hidden,false);
  assert.match(ui.id('lanState').textContent,/实际监听：允许局域网；请求设置：仅本机/);
  assert.equal(ui.id('v-port').textContent,'3100'); assert.equal(ui.id('panelUrl').textContent,'http://127.0.0.1:4101/');
  await ui.fire('[data-copy="localUrl"]'); assert.equal(ui.clipboard.at(-1),'http://127.0.0.1:4100/v1');
  ui.onCommand = () => ({errno:0}); await ui.fire('[data-open="/m"]'); assert.match(ui.cmds.at(-1),/127\.0\.0\.1:4101\/m'/);
  await ui.fire('[data-copy="lanUrl"]'); assert.equal(ui.clipboard.at(-1),'http://192.0.2.20:4100/v1');
  for (const snap of [{...drift,live_listener_known:false}, {...drift,live_url_host:'not-an-ip/path'}, {...drift,live_port:'0'}, {...drift,healthy:false}]) {
    ui.status = snap; await ui.refresh(); const n = ui.cmds.length; await ui.fire('[data-open="/"]'); await ui.fire('[data-copy="lanUrl"]'); assert.equal(ui.cmds.length,n);
  }
  ui.status = {...running(),lan:true,live_lan:true}; delete ui.status.live_listener_known; await ui.refresh();
  assert.match(ui.id('lanState').textContent,/实际监听：未知.*请求设置：允许/); assert.equal(ui.id('lanItem').hidden,true);
  assert.equal(ui.id('panelUrl').textContent,'当前不可用'); // health of API cannot vouch for a separate panel port
  ui.status = {...running(), live_url_host:'[::1]',url_host:'[::1]'}; await ui.refresh(); assert.equal(ui.id('localUrl').textContent,'http://[::1]:3100/v1');
});

test('LAN copy requires a confirmed matching fixed bind or same-family wildcard, even for expanded IPv6', async () => {
  const ui = fixture(); await tick();
  const v4 = '192.0.2.20', v6 = '2001:db8::9';
  for (const [live_host,lan_ip,expected] of [
    [undefined,v4,''], ['',v6,''], ['0.0.0.0',v6,''], ['::',v4,''], ['0.0.0.0','127.0.0.1',''],
    ['::','::1',''], [v4,'192.0.2.21',''], [v6,'',''], ['0.0.0.0',v4,v4], [v4,v4,v4],
    ['0:0:0:0:0:0:0:0',v6,'['+v6+']'], ['::',v6,'['+v6+']'], ['2001:db8:0:0:0:0:0:9',v6,'['+v6+']']
  ]) {
    const local = live_host?.includes(':') ? '[::1]' : '127.0.0.1';
    ui.status = {...running(),live_host,lan_ip,lan:true,live_lan:true,live_url_host:local,url_host:local};
    await ui.refresh(); const count = ui.clipboard.length;
    assert.equal(ui.id('lanItem').hidden,!expected); await ui.fire('[data-copy="lanUrl"]');
    assert.equal(ui.clipboard.length,count + Number(!!expected));
    if (expected) assert.equal(ui.clipboard.at(-1),`http://${expected}:3100/v1`);
  }
});

test('stopped LAN can be disabled but cannot be enabled until the gateway starts', async () => {
  const ui = fixture({status:stopped()}), row = '[data-sw="lan"]'; await tick();
  assert.match(ui.id('lanState').textContent,/请先启动/); assert.equal(ui.row(row).getAttribute('aria-disabled'),'true');
  await ui.fire(row); assert.deepEqual(ui.ops,[]); assert.deepEqual(ui.dialogs,[]);
  ui.status.lan = true; await ui.refresh(); assert.equal(ui.row(row).getAttribute('aria-disabled'),'false');
  await ui.fire(row); assert.deepEqual(ui.ops,['lan off']);
});

test('verified port conflict allows changing the API port and stopping, never advertises stale URLs', async () => {
  const status = {...stopped(),running:true,state:'crashloop',state_reason:'port_conflict',supervisor_pid:'11',health_state:'inactive'};
  const ui = fixture({status}); await tick();
  assert.match(ui.id('heroT').textContent,/端口冲突.*等待重试/); assert.match(ui.id('heroS2').textContent,/修改 API 端口.*停止/);
  assert.equal(ui.id('btnToggle').disabled,false); assert.equal(ui.id('btnRestart').disabled,true);
  assert.equal(ui.id('panelUrl').textContent,'当前不可用'); assert.equal(ui.id('lanItem').hidden,true);
  assert.equal(ui.row('[data-inp="port"]').getAttribute('aria-disabled'),'false');
  ui.onCommand = cmd => { assert.match(cmd,/ set AGENT2API_PROXY_PORT '3200'$/); ui.status.port = '3200'; return {errno:0}; };
  ui.answers.push({index:1,value:'3200'},yes); await ui.fire('[data-inp="port"]');
  assert.equal(ui.id('v-port').textContent,'3200'); assert.doesNotMatch(ui.messages.at(-1),/重启/);
  ui.onOp = () => { ui.status = stopped(); return {rc:0,out:'stopped'}; };
  await ui.fire('#btnToggle'); assert.deepEqual(ui.ops,['stop']); assert.equal(ui.id('btnToggle').textContent,'启动');
  for (const changes of [{pid:'22'}, {live_listener_known:true}, {state:'unknown'}, {health_state:'failed'}]) {
    ui.status = {...status,...changes}; assert.equal(await ui.refresh(),null); assert.equal(ui.id('btnToggle').disabled,true);
    assert.equal(ui.row('[data-inp="port"]').getAttribute('aria-disabled'),'true');
  }
});

test('uncertain health is not failure; only passed health enables addresses again', async () => {
  const ui = fixture({status:{...running(),healthy:false,health_state:'unknown'}}); await tick();
  assert.match(ui.id('heroT').textContent,/尚未确认/); assert.doesNotMatch(ui.id('heroT').textContent,/未通过/);
  assert.equal(ui.id('localUrl').textContent,'当前不可用');
  ui.status.health_state = 'failed'; await ui.refresh(); assert.match(ui.id('heroT').textContent,/未通过/);
  ui.status.health_state = 'passed'; assert.equal(await ui.refresh(),null);
  ui.status.healthy = true; await ui.refresh(); assert.match(ui.id('heroT').textContent,/健康检查通过/);
  assert.equal(ui.id('localUrl').textContent,'http://127.0.0.1:3100/v1');
});

test('terminal nonzero: actual switched version, offline health and block are all visible; no retry', async () => {
  const ui = fixture(); await tick(); ui.answers.push(yes);
  ui.onOp = () => { ui.status = {...stopped(),core_version:'1.1.0',blocked:'1.0.0'}; return {rc:1,out:'fixture log says nothing about commit'}; };
  await ui.fire('#btnUpdate'); const msg = ui.result(); assert.match(msg,/返回 1/); assert.match(msg,/实际内核：v1\.1\.0/);
  assert.match(msg,/服务已停止/); assert.match(msg,/自动更新跳过：v1\.0\.0/); assert.doesNotMatch(msg,/未安装更新/);
  // Assert the canonical V2 command actually submitted, not the former runOp(q(tag)) call boundary.
  assert.deepEqual(ui.ops,['update v1.1.0']); assert.equal(ui.id('btnUpdate').disabled,true);
});

test('terminal readback failure, pending progress and lost record are distinct, including resumed results', async () => {
  const ui = fixture(); await tick(); ui.onOp = () => { ui.samples.push(failed); return {rc:0,out:'success-looking text'}; };
  await ui.fire('#btnCheck'); assert.match(ui.result(),/返回 0.*复核失败/s); assert.equal(ui.id('btnCheck').disabled,true);
  ui.samples.push({...running(),updating:true,healthy:false}); await ui.run(`finishOpResult('update',{rc:1,out:'x'},true)`);
  assert.match(ui.result(),/仍在进行/); assert.match(ui.result(),/健康检查未通过/);
  await ui.run(`finishOpResult('rollback',{rc:-2,out:'timeout'},true)`); assert.match(ui.result(),/可能在后台运行/);
  await ui.run(`finishOpResult('rollback',{rc:-3,out:'lost'},true)`); assert.match(ui.result(),/结果未知/); assert.deepEqual(ui.ops,['check-update']);
});

test('rollback requires a second, still-current DB confirmation; never auto-resubmits a resumed result', async () => {
  for (const decision of ['cancel','changed','confirm']) {
    const ui = fixture(); await tick(); ui.onOp = cmd => ({rc:cmd === rollback ? 2 : 1,out:'no parseable hint'});
    ui.answers.push(yes, decision === 'cancel' ? {index:0} : yes);
    if (decision === 'changed') ui.samples.push(running(),running(),{...running(),db_backup:'another backup'});
    await ui.fire('#rollbackItem'); assert.match(ui.dialogs.at(-1).summary,/密钥.*丢失/); assert.match(ui.dialogs.at(-1).summary,/2026-02-01/);
    assert.deepEqual(ui.ops, decision === 'confirm' ? [rollback,`rollback --with-db-if ${'01'.repeat(16)} ${'a'.repeat(64)}`] : [rollback]);
    const count = ui.dialogs.length; await ui.run(`finishOpResult('rollback',{rc:2,out:'x'},true)`); assert.equal(ui.dialogs.length,count);
  }
});

test('unknown state keeps writes disabled while boot log is read once and redacted', async () => {
  const ui = fixture({status:{...stopped(),state:'unknown',state_reason:'legacy_listener',live_listener_known:false}});
  await tick();
  assert.equal(ui.id('btnToggle').disabled,true);
  assert.match(ui.id('statusWhy').textContent,/无法确认旧网关已停止/);
  assert.equal(ui.cmds.filter(c => c.endsWith(' boot-log 100')).length,0,'unknown status does not read boot log automatically');

  const raw = '[boot fixture] token=sample-value\npublic detail\n';
  const expected = '[boot fixture] token=[已隐藏]\npublic detail\n';
  ui.onCommand = cmd => cmd.endsWith(' boot-log 100') ? {stdout:raw} : {stdout:'supervisor sample\n'};
  await ui.fire('[data-tab="boot"]'); await tick(); await tick();
  assert.equal(ui.id('logOut').textContent,expected.trimEnd());
  assert.equal(ui.id('logOut').getAttribute('aria-label'),'当前日志');
  assert.equal(ui.id('btnLogRefresh').disabled,false);
  await ui.fire('#btnLogCopy'); assert.equal(ui.clipboard.at(-1),expected);
  await ui.fire('#btnLogExport'); assert.equal(await ui.blobs.at(-1).text(),expected);
  assert.match(ui.downloads.at(-1).name,/agent2api-boot-redacted\.txt$/);
  assert.deepEqual(ui.ops,[]);
  assert.equal(ui.cmds.filter(c => c.endsWith(' boot-log 100')).length,1);
  const statusReads = ui.cmds.filter(c => c.endsWith(' status-json')).length;

  ui.clock += 120000; await ui.run('tick()'); await tick();
  assert.equal(ui.cmds.filter(c => c.endsWith(' status-json')).length,statusReads,'nonretryable legacy unknown does not start a status polling loop');
  assert.equal(ui.cmds.filter(c => c.endsWith(' boot-log 100')).length,1,'unknown legacy state does not trigger a boot-log polling loop');
  await ui.fire('[data-tab="sup"]'); await tick(); await tick();
  assert.equal(ui.id('logOut').textContent,'supervisor sample');
  assert.equal(ui.cmds.filter(c => c.endsWith(' boot-log 100')).length,1,'switching tabs does not reread or mix the boot log');
  assert.deepEqual(ui.ops,[]);
  assert.ok(ui.cmds.every(c => / (status-json|uiop status|boot-log 100|supervisor-log 200)$/.test(c)));
  await assertClosed(ui);
});

test('log filters AND locally, redact or preserve whole original on copy and export, never jump a reader to bottom', async () => {
  const ui = fixture(); await tick(); ui.samples.push(failed); await ui.refresh();
  const raw = 'INFO [a.*] public\nWARN [a.*] token=sample-value <log-fixture>\nERROR other\n';
  ui.onCommand = cmd => { assert.match(cmd,/ log 300$/); return {stdout:raw}; };
  const n = ui.cmds.length; await ui.fire('#btnLogRefresh'); const out = ui.id('logOut'); out.scrollHeight = 900; out.clientHeight = 100; out.scrollTop = 41;
  ui.id('logQuery').value = '[A.*]'; ui.id('logQuery').oninput(); ui.id('logLevel').value = 'warn'; ui.id('logLevel').onchange();
  assert.match(out.textContent,/^WARN.*\[已隐藏\].*<log-fixture>$/); assert.match(ui.id('logState').textContent,/1 \/ 3 行/);
  await ui.fire('#btnLogCopy'); assert.match(ui.clipboard.at(-1),/^INFO/);
  assert.equal(ui.clipboard.at(-1),raw.replace(/token=\S+/, 'token=[已隐藏]'));
  ui.id('logQuery').value = 'no such line'; ui.id('logQuery').oninput(); assert.match(out.textContent,/没有匹配/);
  await ui.fire('#btnLogExport'); assert.equal(await ui.blobs.at(-1).text(),ui.clipboard.at(-1));
  ui.id('logRedact').checked = false; ui.id('logRedact').onchange(); await ui.fire('#btnLogCopy'); await ui.fire('#btnLogExport');
  assert.equal(ui.clipboard.at(-1),raw); assert.equal(await ui.blobs.at(-1).text(),raw); assert.match(ui.downloads.at(-1).name,/-raw\.txt$/);
  assert.equal(out.scrollTop,41); assert.equal(ui.cmds.length,n+1); assert.ok(ui.htmlWrites.every(t => !t.includes('log-fixture')));
  ui.onCommand = () => failed; await ui.fire('#btnLogRefresh'); assert.match(ui.id('logState').textContent,/读取失败/);
  assert.equal(ui.id('btnLogCopy').disabled,true); const copied = ui.clipboard.length; await ui.fire('#btnLogCopy'); assert.equal(ui.clipboard.length,copied);
});

test('late log response stays with its tab; switching/revisiting diagnostic does not run it', async () => {
  const ui = fixture(); await tick(); const delay = deferred();
  ui.onCommand = cmd => cmd.endsWith(' log 300') ? delay.promise : {stdout:'supervisor only'};
  const pending = ui.fire('#btnLogRefresh'); await ui.run(`setLogTab('sup')`); delay.resolve({stdout:'gateway only'}); await pending;
  assert.equal(ui.id('logOut').textContent,'supervisor only');
  for (const tab of ['doctor','probe','doctor']) await ui.run(`setLogTab('${tab}')`); assert.deepEqual(ui.ops,[]);
  await ui.fire('#btnLogRefresh'); assert.deepEqual(ui.ops,['doctor']); assert.match(ui.id('logState').textContent,/返回 0/);
});

test('resumed diagnostics keep their output and return code on the correct log tab without rerunning', async () => {
  const ui = fixture(); await tick(); ui.onCommand = () => ({stdout:'gateway only'});
  await ui.fire('#btnLogRefresh');
  for (const [cmd,tab,id] of [['doctor','doctor','a'],['probe-root','probe','b']]) {
    ui.onWire = () => ({stdout:`V2 DONE ${id.repeat(32)} 1\n${cmd}\n5\n${cmd} output`});
    await ui.run('resumeOp()'); assert.equal(ui.id('logOut').textContent,'gateway only');
    await ui.run(`setLogTab('${tab}')`); assert.match(ui.id('logState').textContent,/返回 1/);
    assert.equal(ui.id('logOut').textContent,cmd+' output'); await ui.fire('#btnLogCopy');
    assert.equal(ui.clipboard.at(-1),cmd+' output'); await ui.run(`setLogTab('gw')`);
  }
  assert.deepEqual(ui.ops,[]); assert.equal(ui.cmds.some(c => / uiop (clear-if|submit) /.test(c)),false);
});

test('a click that discovers its previous diagnostic never reruns it or leaves a lost task loading', async () => {
  for (const state of ['DONE','LOST']) {
    const ui = fixture(), id = 'a'.repeat(32); await tick(); await ui.run(`setLogTab('doctor')`);
    ui.run(`rememberOp({id:'${id}', cmd:'doctor'})`);
    ui.onWire = ([verb]) => verb === 'clear-if' ? {stdout:`V2 CLEARED ${id}`} :
      {stdout:`V2 ${state} ${id}${state === 'DONE' ? ' 0' : ''}\ndoctor\n7\nprevious output`};
    await ui.fire('#btnLogRefresh'); assert.equal(ui.cmds.some(c => c.includes(' uiop submit ')),false);
    assert.match(ui.id('logState').textContent,state === 'DONE' ? /返回 0/ : /未取得自检结果/);
    if (state === 'DONE') assert.equal(ui.id('logOut').textContent,'previous output');
    assert.equal(ui.id('btnLogRefresh').disabled,false);
  }
});

test('a failed read invalidates an open confirmation even if a later snapshot looks identical', async () => {
  for (const sample of [failed, {...stopped(), state:'unknown', state_reason:'proc_changed'}]) {
    const ui = fixture(); await tick(); const answer = deferred(); ui.answers.push(answer.promise);
    const click = ui.fire('#btnToggle'); ui.samples.push(sample); await ui.refresh(); await ui.refresh();
    answer.resolve(yes); await click; assert.deepEqual(ui.ops,[]);
  }
});

test('terminal readback queues behind a pre-existing read; reports explicit pending, not a guessed failure', async () => {
  const ui = fixture(); await tick(); const earlier = deferred(); ui.samples.push(earlier.promise,{...stopped(),core_version:'0.9.0',transaction_pending:true});
  const first = ui.refresh(); const receipt = ui.run(`finishOpResult('rollback',{rc:1,out:'human text only'},true)`);
  earlier.resolve(running()); await first; await receipt; assert.match(ui.result(),/实际内核：v0\.9\.0/); assert.match(ui.result(),/待处理的内核或数据库事务/);
  assert.equal(ui.id('btnUpdate').disabled,true); assert.equal(ui.id('rollbackItem').getAttribute('aria-disabled'),'true'); assert.deepEqual(ui.ops,[]);
});

test('keyboard activation follows the same gate; a progress sheet has a name and indeterminate time', async () => {
  const ui = fixture(); await tick(); const row = ui.row('[data-inp="port"]'), ev = {key:'Enter',preventDefault(){}};
  row.events.keydown[0](ev); await tick(); assert.equal(ui.dialogs.at(-1).title,'API 端口');
  ui.samples.push(failed); await ui.refresh(); const count = ui.dialogs.length; row.events.keydown[0](ev); assert.equal(ui.dialogs.length,count); assert.equal(row.tabIndex,-1);
  const sheet = ui.run(`sheet('<div class="prog"><div class="ring"></div><div class="pt"></div><div class="ps"></div></div><pre class="plog"></pre>')`);
  assert.equal(sheet.d.getAttribute('aria-labelledby'),sheet.d.querySelector('.pt').id); assert.equal(sheet.d.querySelector('.ps').getAttribute('role'),'timer');
  assert.ok(sheet.d.classList.contains('progress-sheet')); sheet.close();
});

test('old or unreadable task protocol: real status/logs remain readable, every mutation stays closed', async () => {
  const ui = fixture({protocol:'v1'}); await tick();
  assert.match(ui.id('heroT').textContent,/健康检查通过/); assert.match(ui.id('statusWhy').textContent,/V2.*仅供读取/);
  const before = ui.cmds.length;
  for (const selector of writes) { const el = ui.row(selector); assert.equal(el.getAttribute('aria-disabled'),'true',selector); await el.onclick(); }
  await ui.run(`setLogTab('doctor')`); assert.equal(ui.id('btnLogRefresh').disabled,true); await ui.fire('#btnLogRefresh');
  assert.equal(ui.cmds.length,before); assert.deepEqual(ui.ops,[]); assert.deepEqual(ui.dialogs,[]);
  ui.onCommand = () => ({stdout:'offline supervisor sample'}); await ui.run(`setLogTab('sup')`);
  assert.equal(ui.id('logOut').textContent,'offline supervisor sample');
  assert.ok(ui.cmds.every(c => / (status-json|uiop status|supervisor-log 200)$/.test(c)));
  ui.protocol = 'v2'; await ui.fire('#staleBanner'); assert.equal(ui.id('btnRestart').disabled,false);
  ui.protocol = 'v1'; ui.answers.push({index:1,value:'3200'}); await ui.fire('[data-inp="port"]');
  assert.equal(ui.cmds.some(c => c.includes(' set ')),false); assert.match(ui.id('statusWhy').textContent,/仅供读取/);
});

test('start, restart and LAN rc 75: acknowledge exactly one submit, separate later health and actual from desired', async () => {
  for (const [cmd,selector] of [['start','#btnToggle'],['restart','#btnRestart'],['lan on','[data-sw="lan"]']]) {
    const ui = fixture({status:cmd === 'start' ? stopped() : running()}); await tick(); ui.answers.push(yes);
    ui.onOp = () => { ui.status = {...running(), healthy:cmd === 'restart', lan:true, live_listener_known:false,
      live_lan:null, live_port:null, live_panel_port:null, live_url_host:null, pending_restart:null}; return {rc:75,out:'output is not a health receipt'}; };
    await ui.fire(selector); assert.deepEqual(ui.ops,[cmd]); const receipt = ui.id('opReceipt'); assert.equal(receipt.hidden,false);
    assert.match(receipt.textContent,/返回 75.*已受理.*健康状态尚未确认.*不会自动重试/s);
    assert.match(receipt.textContent,cmd === 'restart' ? /随后服务状态只读复核.*健康检查通过/ : /随后服务状态只读复核.*健康检查未通过/);
    if (cmd === 'lan on') assert.match(receipt.textContent,/实际监听：未知.*请求设置：允许/);
    assert.equal(ui.id('lanItem').hidden,true); assert.equal(ui.id('panelUrl').textContent,'当前不可用');
    await ui.fire('#staleBanner'); assert.deepEqual(ui.ops,[cmd]);
  }
});

test('nullable LAN is not a failed device read or an unchecked/off claim; contradictory known live data disables controls', async () => {
  const ui = fixture({status:{...running(),lan:null,live_listener_known:false,live_lan:null,pending_restart:null}}); await tick();
  assert.match(ui.id('snapshotStamp').textContent,/本次状态读取/); assert.equal(ui.id('snapshotStamp').hidden,false);
  const lan = ui.row('[data-sw="lan"]'); assert.equal(lan.getAttribute('aria-checked'),'mixed'); assert.equal(lan.getAttribute('aria-disabled'),'true');
  assert.match(ui.id('lanState').textContent,/实际监听：未知.*请求设置：未知/); assert.equal(ui.id('btnRestart').disabled,false);
  ui.status = {...running(),live_port:'4444',pending_restart:false}; await ui.refresh(); await assertClosed(ui);
  assert.match(ui.id('statusWhy').textContent,/记录不一致/); assert.equal(ui.id('statusNotice').hidden,false);
  ui.status = running(); await ui.refresh(); assert.equal(ui.id('statusNotice').hidden,true); assert.equal(ui.id('btnRestart').disabled,false);
  assert.equal(lan.getAttribute('aria-disabled'),'false'); assert.equal(lan.tabIndex,0); assert.ok(!lan.classList.contains('disabled'));
});

test('DB consent is bound to the exact rc 2 generation, not identical labels on a newer rollback', async () => {
  const ui = fixture(); await tick(); const answer = deferred(); ui.answers.push(yes,answer.promise);
  ui.onOp = () => ({rc:2,out:'needs a separate decision'});
  const click = ui.fire('#rollbackItem'); await tick(); assert.equal(ui.dialogs.length,2);
  const other = 'e'.repeat(32); ui.onWire = ([verb,id]) => verb === 'status' && !id ? {stdout:'V2 NONE '+other} : undefined;
  answer.resolve(yes); await click; assert.deepEqual(ui.ops,[rollback]);
  assert.match(ui.result(),/回滚任务已变化.*未提交数据库恢复/); assert.equal(ui.cmds.filter(c => c.includes(' uiop submit ')).length,1);
});

test('DB consent does not revive after an observed intervening version/backup pair returns to the original labels', async () => {
  const ui = fixture(); await tick(); const answer = deferred(); ui.answers.push(yes,answer.promise);
  ui.onOp = () => ({rc:2,out:'needs a separate decision'});
  const click = ui.fire('#rollbackItem'); await tick(); assert.equal(ui.dialogs.length,2);
  ui.samples.push({...running(),previous_version:'0.8.0'}); await ui.refresh(); await ui.refresh();
  answer.resolve(yes); await click; assert.deepEqual(ui.ops,[rollback]);
});

test('log sharing reports only a supported download request or a confirmed clipboard write', async () => {
  const ui = fixture(); await tick(); const raw = 'INFO public\n{"Cookie":"sid=log-credential"}\n';
  ui.onCommand = () => ({stdout:raw}); await ui.fire('#btnLogRefresh'); const before = ui.cmds.length;
  ui.doc.execCommand = () => false;
  Object.defineProperty(ui.window.navigator,'clipboard',{configurable:true,get(){ throw Error('denied'); }});
  await ui.fire('#btnLogCopy'); assert.match(ui.messages.at(-1),/未能确认复制/); assert.equal(ui.doc.querySelector('textarea'),null);
  const copies = [];
  Object.defineProperty(ui.window.navigator,'clipboard',{value:{writeText:async t => { copies.push(t); }}});
  await ui.fire('#btnLogCopy'); assert.match(ui.messages.at(-1),/已复制/); assert.doesNotMatch(copies[0],/log-credential/);
  const create = ui.doc.createElement; ui.doc.createElement = tag => { const el = create(tag); if (tag === 'a') delete el.download; return el; };
  await ui.fire('#btnLogExport'); assert.match(ui.messages.at(-1),/不支持导出/); assert.equal(ui.downloads.length,0); assert.equal(ui.blobs.length,0);
  ui.doc.createElement = create; await ui.fire('#btnLogExport'); assert.match(ui.messages.at(-1),/已请求导出/);
  assert.equal(ui.downloads[0].name,'agent2api-gw-redacted.txt'); assert.equal(await ui.blobs[0].text(),copies[0]); assert.equal(ui.cmds.length,before);
});

test('even a valid task head is not permission to dispatch after the verified status expired', async () => {
  const ui = fixture(); await tick(); const pending = deferred(); ui.onWire = ([verb]) => verb === 'status' ? pending.promise : undefined;
  const click = ui.fire('#btnRestart'); await tick(); ui.clock += 16000; pending.resolve({stdout:'V2 NONE -'}); await click;
  assert.deepEqual(ui.ops,[]); assert.match(ui.messages.at(-1),/未开始/); assert.equal(ui.id('btnRestart').disabled,true);
});

test('restore reads the version pair again after the task head; a non-WebUI switch need not change the generation', async () => {
  const ui = fixture(); await tick(); const answer = deferred(); ui.answers.push(yes,answer.promise);
  ui.onOp = () => ({rc:2,out:'needs a separate decision'});
  const click = ui.fire('#rollbackItem'); await tick(); assert.equal(ui.dialogs.length,2);
  ui.onWire = ([verb,id]) => { if (verb === 'status' && !id) ui.status = {...running(),core_version:'1.2.0'}; };
  answer.resolve(yes); await click; assert.deepEqual(ui.ops,[rollback]); assert.match(ui.result(),/未提交数据库恢复/);
  assert.equal(ui.cmds.filter(c => c.includes(' uiop submit ')).length,1);
});

test('actual restore sheet keeps keyboard focus when old sheets finish closing; Escape does not restore the DB', async () => {
  const ui = fixture({actualDialogs:true}); await tick(); ui.onOp = () => ({rc:2,out:'compatibility unknown'});
  const modal = () => ui.doc.querySelectorAll('.dlg').filter(d => d.getAttribute('aria-modal') === 'true').at(-1);
  const click = ui.fire('#rollbackItem'), first = modal(); assert.equal(first.getAttribute('role'),'dialog');
  first.querySelectorAll('.btn')[1].click(); await tick(); const second = modal();
  assert.match(second.querySelector('.dt').textContent,/恢复数据库/); assert.match(second.querySelector('.ds').textContent,/密钥.*丢失/);
  const cancel = second.querySelector('.btn'); assert.equal(ui.doc.activeElement,cancel); ui.advance(320);
  assert.equal(ui.doc.activeElement,cancel); second.events.keydown[0]({key:'Escape',preventDefault(){}}); await click;
  assert.deepEqual(ui.ops,[rollback]); assert.equal(modal(),undefined);
});

test('rollback needs an exact current digest, including after a same-label replacement and ABA', async () => {
  const ui = fixture(); await tick();
  for (const rollback_target of [undefined, '', digest.slice(1), digest.toUpperCase(), [digest]]) {
    ui.status = {...running(),rollback_target}; await ui.refresh(); await ui.fire('#rollbackItem');
    assert.equal(ui.id('rollbackItem').getAttribute('aria-disabled'),'true');
    if (!rollback_target) assert.match(ui.id('rollbackS').textContent,/刷新/);
  }
  assert.equal(ui.dialogs.length,0); assert.deepEqual(ui.ops,[]);
  for (const aba of [false,true]) {
    ui.status = running(); await ui.refresh();
    const decision = deferred(); ui.answers.push(decision.promise); const click = ui.fire('#rollbackItem');
    ui.status.rollback_target = 'c'.repeat(64); await ui.refresh();
    if (aba) { ui.status.rollback_target = digest; await ui.refresh(); }
    decision.resolve(yes); await click; assert.match(ui.result(),/重新确认/); assert.deepEqual(ui.ops,[]);
  }
  ui.answers.push(yes); await ui.fire('#rollbackItem'); assert.deepEqual(ui.ops,[rollback]);
});

test('natural expiry during a slow rollback permits only a fresh, separately confirmed restore', async () => {
  for (const mode of ['cancel','confirm','expired again','hidden','failed read','target ABA','backup ABA','failed readback']) {
    const ui = fixture(), task = deferred(), decision = deferred(); await tick();
    ui.answers.push(yes,decision.promise); ui.onOp = cmd => cmd === rollback ? task.promise : {rc:0,out:'restored'};
    const click = ui.fire('#rollbackItem'); await tick(); assert.deepEqual(ui.ops,[rollback]);
    ui.clock += 15001; ui.advance(15000); assert.equal(ui.run('freshStatus()'),null);
    if (mode === 'hidden') {
      ui.doc.hidden = true; ui.handlers.get('visibilitychange')();
      ui.doc.hidden = false; ui.handlers.get('visibilitychange')();
    } else if (['target ABA','backup ABA','failed read'].includes(mode)) {
      ui.samples.push(mode === 'failed read' ? failed : mode === 'target ABA' ? {...running(),rollback_target:'d'.repeat(64)} : {...running(),db_backup:'changed'});
      await ui.refresh(); await ui.refresh();
    } else if (mode === 'failed readback') ui.samples.push(failed);
    task.resolve({rc:2,out:'needs consent'}); await tick();
    const offered = ['cancel','confirm','expired again'].includes(mode);
    assert.equal(ui.dialogs.length,offered ? 2 : 1,mode);
    assert.equal(ui.cmds.filter(c => c.includes(' uiop rollback-plan ')).length,Number(offered),mode);
    if (mode === 'expired again') { ui.clock += 15001; ui.advance(15000); await ui.refresh(); }
    decision.resolve(mode === 'cancel' ? {index:0} : yes); await click;
    assert.deepEqual(ui.ops,mode === 'confirm' ? [rollback,`rollback --with-db-if ${'01'.repeat(16)} ${'a'.repeat(64)}`] : [rollback],mode);
    if (!offered || mode === 'expired again') assert.match(ui.result(),/未提交数据库恢复/,mode);
  }
});

test('unconfirmed tasks resume by ID with bounded read-only retries and stop on DONE or replacement', async () => {
  for (const end of ['DONE','STALE','wrong command']) {
    const ui = fixture(); await tick(); let polls = 0;
    ui.onWire = ([verb,id]) => {
      if (verb !== 'status' || !id) return;
      assert.equal(id,'01'.repeat(16));
      if (++polls <= 4) return failed;
      if (end === 'STALE') return {stdout:`V2 STALE ${id}`};
      if (end === 'wrong command') return {stdout:`V2 DONE ${id} 0\nstop\n2\nforeign`};
    };
    const click = ui.fire('#btnRestart'); await tick(); ui.advance(300); await click;
    assert.equal(polls,2); assert.match(ui.id('statusWhy').textContent,/只读追踪/);
    assert.equal(ui.id('btnRestart').disabled,true); await ui.fire('#btnRestart');
    await ui.run('tick()'); assert.equal(polls,2);
    ui.clock += 5000; const retry = ui.run('tick()'); await tick(); ui.advance(300); await retry;
    assert.equal(polls,4); ui.clock += 5000; await ui.run('tick()'); assert.equal(polls,4);
    ui.clock += 5000; await ui.run('tick()'); assert.equal(polls,5);
    assert.equal(ui.run('savedOp()'),null); assert.deepEqual(ui.ops,['restart']);
    assert.match(ui.id('opReceipt').textContent,end === 'DONE' ? /上次任务返回 0/ : /已停止追踪/);
    assert.equal(ui.cmds.filter(c => c.includes(' clear-if ')).length,Number(end === 'DONE'));
    ui.clock += 60000; await ui.run('tick()'); assert.equal(polls,5); assert.deepEqual(ui.ops,['restart']);
  }
});

test('concurrent status reads coalesce; bridge and controller timeouts revoke state, back off and ignore late callbacks', async () => {
  const ui = fixture(); await tick(); const late = deferred(); ui.samples.push(late.promise);
  const reads = () => ui.cmds.filter(c => c.endsWith(' status-json')).length;
  const initial = reads(); const a = ui.refresh(), b = ui.refresh(), c = ui.fire('#staleBanner');
  assert.equal(reads(),initial+1); ui.clock += 8000; ui.advance(8000); await Promise.all([a,b,c]);
  assert.match(ui.id('statusWhy').textContent,/执行超时/); assert.equal(ui.run('freshStatus()'),null);
  ui.clock += 4999; await ui.run('tick()'); assert.equal(reads(),initial+1);
  ui.clock++; await ui.run('tick()'); assert.equal(reads(),initial+2);
  await ui.fire('#staleBanner'); assert.equal(reads(),initial+3);
  ui.status = {...stopped(),state:'unknown',state_reason:'status_timeout',rollback_target:''};
  ui.clock += 5000; await ui.run('tick()'); assert.equal(reads(),initial+4);
  assert.match(ui.id('statusWhy').textContent,/控制器状态检查.*自动重试读取/); assert.equal(ui.id('rollbackItem').getAttribute('aria-disabled'),'true');
  ui.clock += 4999; await ui.run('tick()'); assert.equal(reads(),initial+4);
  ui.status = stopped(); ui.clock++; await ui.run('tick()'); assert.equal(reads(),initial+5);
  assert.equal(ui.id('btnToggle').textContent,'启动'); late.resolve(running()); await tick();
  assert.equal(ui.id('btnToggle').textContent,'启动'); assert.equal(ui.id('localUrl').textContent,'当前不可用');
  ui.clock += 5000; await ui.run('tick()'); assert.equal(reads(),initial+6); assert.deepEqual(ui.ops,[]);
});

test('long task collapses to read-only status/logs, foreground rechecks once, and never resubmits', async () => {
  const ui = fixture(); await tick();
  const task = deferred();
  ui.onOp = cmd => { assert.equal(cmd,'lan on'); ui.status = {...running(),lan:true,live_lan:true}; return task.promise; };
  ui.onCommand = cmd => cmd.endsWith(' supervisor-log 200') ? {stdout:'safe supervisor fixture'} : failed;
  ui.answers.push(yes);
  const pending = ui.fire('[data-sw="lan"]'); await tick(); await tick();
  assert.deepEqual(ui.ops,['lan on']);
  const collapseButton = ui.doc.querySelector('.progress-collapse');
  assert.ok(collapseButton,'the default progress dialog remains visible until explicitly collapsed');
  let tabPrevented = false;
  ui.doc.querySelector('.dlg').events.keydown[0]({key:'Tab',preventDefault(){tabPrevented = true;}});
  assert.equal(tabPrevented,true); assert.equal(ui.doc.activeElement,collapseButton,'the collapse action stays keyboard reachable');
  assert.match(ui.id('statusWhy').textContent,/后台任务进行中/);

  collapseButton.click();
  const dock = ui.doc.querySelector('.op-dock'); assert.ok(dock,'collapse leaves a small progress dock');
  assert.match(dock.textContent,/不会取消或重复提交任务.*暂不能修改设置/);
  assert.equal(ui.doc.body.classList.contains('op-docked'),true,'the page reserves room above the dock');
  assert.equal(ui.run('opWaitText(59)'),'已用 59 秒');
  assert.match(ui.run('opWaitText(60)'),/可能是系统暂停了后台任务.*不会被取消或重复提交/);
  await assertClosed(ui);
  assert.deepEqual(ui.ops,['lan on'],'collapsed progress cannot start another write');

  const taskReads = () => ui.cmds.filter(c => / uiop status(?: |$)/.test(c)).length;
  const beforeTaskReads = taskReads(), beforeStatus = ui.cmds.filter(c => c.endsWith(' status-json')).length;
  await ui.doc.querySelector('.op-progress-status').click(); await tick();
  assert.equal(ui.cmds.filter(c => c.endsWith(' status-json')).length,beforeStatus + 1,'collapsed status action performs a read-only refresh');
  assert.equal(taskReads(),beforeTaskReads); assert.deepEqual(ui.ops,['lan on']);
  const afterManualStatus = ui.cmds.filter(c => c.endsWith(' status-json')).length;
  await ui.doc.querySelector('.op-progress-logs').click(); await tick();
  assert.equal(ui.id('logOut').textContent,'safe supervisor fixture');
  assert.equal(taskReads(),beforeTaskReads,'viewing logs does not create a second task poller');
  assert.deepEqual(ui.ops,['lan on']);

  const clearsBeforeHide = ui.cmds.filter(c => c.includes(' uiop clear-if ')).length;
  ui.doc.hidden = true; ui.handlers.get('visibilitychange')(); ui.window.dispatchEvent(new Event('pagehide'));
  ui.samples.push({...running(),lan:true,live_lan:true});
  ui.doc.hidden = false; ui.window.dispatchEvent(new Event('pageshow')); ui.handlers.get('visibilitychange')(); await tick(); await tick();
  assert.equal(ui.cmds.filter(c => c.endsWith(' status-json')).length,afterManualStatus + 1,'foreground performs one read-only service recheck');
  assert.equal(taskReads(),beforeTaskReads,'foreground recheck does not duplicate the pinned task poller');
  assert.equal(ui.cmds.filter(c => c.includes(' uiop clear-if ')).length,clearsBeforeHide,'hiding the page does not clear an unfinished task');
  assert.equal(ui.run('freshStatus()').lan,true);
  assert.equal(ui.id('snapshotStamp').hidden,false);
  assert.match(ui.id('snapshotStamp').textContent,/本次状态读取/);
  assert.deepEqual(ui.ops,['lan on']);

  await ui.doc.querySelector('.op-progress-open').click();
  assert.equal(ui.doc.querySelectorAll('.dlg').filter(d => d.getAttribute('aria-modal') === 'true').length,1,'viewing progress restores one modal');
  assert.equal(ui.doc.querySelector('.op-dock'),null);
  assert.equal(ui.doc.body.classList.contains('op-docked'),false);
  assert.deepEqual(ui.ops,['lan on']);
  task.resolve({rc:75,out:'task receipt fixture'}); await pending;
  assert.deepEqual(ui.ops,['lan on']);
  assert.equal(ui.doc.querySelector('.op-dock'),null);
  assert.match(ui.id('opReceipt').textContent,/局域网设置回执.*返回 75/s);
});

test('resumed running task can collapse and finish without a second submit or empty dialog access', async () => {
  const ui = fixture(); await tick(); const id = 'c'.repeat(32); let polls = 0;
  ui.run(`rememberOp({id:'${id}',cmd:'lan on'})`);
  ui.onWire = ([verb,pinned]) => {
    if (verb === 'clear-if') return {stdout:'V2 CLEARED ' + pinned};
    assert.equal(verb,'status'); assert.equal(pinned,id);
    return ++polls === 1 ? {stdout:`V2 RUNNING ${id}\nlan on\n12\npending fixture`} :
      {stdout:`V2 DONE ${id} 75\nlan on\n13\nfinished fixture`};
  };
  const resumed = ui.run('resumeOp()'); await tick(); await tick();
  assert.equal(polls,1); assert.ok(ui.doc.querySelector('.progress-collapse'));
  ui.doc.querySelector('.progress-collapse').click();
  assert.ok(ui.doc.querySelector('.op-dock'));
  assert.equal(ui.cmds.filter(c => c.includes(' uiop submit ')).length,0);
  ui.advance(900); await tick(); await tick(); await resumed;
  assert.equal(polls,2); assert.equal(ui.cmds.filter(c => c.includes(' uiop submit ')).length,0);
  assert.equal(ui.cmds.filter(c => c.includes(' uiop clear-if ')).length,1);
  assert.equal(ui.doc.querySelector('.op-dock'),null);
  assert.match(ui.id('opReceipt').textContent,/上次任务返回 75/);
});

test('rc 75 receipt distinguishes the task result from the actual post-return service snapshot', async () => {
  const healthy = fixture(); await tick(); healthy.answers.push(yes);
  healthy.onOp = () => { healthy.status = {...running(),lan:true,live_lan:true,live_host:'0.0.0.0'}; return {rc:75,out:'task returned before health confirmation'}; };
  await healthy.fire('[data-sw="lan"]');
  assert.match(healthy.id('opReceipt').textContent,/返回 75.*不会自动重试/s);
  assert.match(healthy.id('opReceipt').textContent,/随后服务状态只读复核（[^）]+）：服务运行中，健康检查通过。实际监听：允许局域网；请求设置：允许局域网/s);
  assert.match(healthy.id('snapshotStamp').textContent,/本次状态读取/);
  assert.equal(healthy.id('lanItem').hidden,false);
  assert.deepEqual(healthy.ops,['lan on']);

  const unreadable = fixture(); await tick(); unreadable.answers.push(yes);
  unreadable.onOp = () => { unreadable.samples.push(failed); return {rc:75,out:'task result is not service state'}; };
  await unreadable.fire('[data-sw="lan"]');
  assert.match(unreadable.id('opReceipt').textContent,/返回 75.*随后服务状态只读复核（读取失败）：服务状态未知。实际监听：未知；请求设置：未知/s);
  assert.equal(unreadable.id('lanItem').hidden,true);
  assert.deepEqual(unreadable.ops,['lan on']);
});
