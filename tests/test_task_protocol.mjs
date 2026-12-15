// Run the actual bridge + task functions. No browser, shell, device, or real timers for protocol waits.
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../module/webroot/index.html', import.meta.url), 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const web = new vm.Script(script, { filename: 'module/webroot/index.html:inline' });
const foreign = 'f'.repeat(32), nextTurn = () => new Promise(r => setImmediate(r));
const done = (id, cmd, out = 'mine', rc = 0) => `V2 DONE ${id} ${rc}\n${cmd}\n4\n${out}`;
const rollback = `rollback --if-core ${'b'.repeat(64)}`;
let serial = 0;
function view(handler, storage = new Map(), session = new Map()) {
  const window = new EventTarget(), document = new EventTarget(), timers = new Map();
  const calls = [], reports = [], waits = [];
  let next = 0;
  function timer(fn, ms) {
    const token = ++next; timers.set(token, { fn, ms });
    // Advance only poll delays. Bridge deadlines are fired explicitly by the mock.
    if (ms === 300 || ms === 900) {
      waits.push(ms); queueMicrotask(() => { if (timers.delete(token)) fn(); });
    }
    return token;
  }
  function timeout() {
    const e = [...timers].find(([, t]) => t.ms === 3500);
    assert.ok(e, 'no pending native call'); timers.delete(e[0]); e[1].fn();
  }
  window.localStorage = { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v) };
  window.sessionStorage = { getItem: k => session.get(k), setItem: (k, v) => session.set(k, v), removeItem: k => session.delete(k) };
  window.crypto = { getRandomValues: bytes => bytes.fill(++serial) };
  let fault, holdSample;
  const stopped = JSON.stringify({running:false, healthy:false, updating:false, state:'stopped', pid:'', supervisor_pid:'', core_version:'1.0.0'});
  function mockSpawn(command, unused, opts, name) {
    function answer(text, rc = 0) {
      for (const line of text.split('\n')) window[name].stdout.emit('data', line);
      window[name].emit('exit', rc);
    }
    const ctl = 'sh /data/adb/modules/agent2api/agent2api-ctl';
    if (command === ctl + ' status-json') return holdSample ? holdSample.then(() => answer(stopped)) : answer(stopped);
    assert.ok(command.startsWith(ctl + ' uiop '));
    const words = command.slice((ctl + ' uiop ').length).split(' ');
    calls.push(words); handler(words, answer, { timeout, calls, storage });
  }
  // Quiet protocol tests don't inspect layout; the UI suite uses a DOM indexed from the real markup.
  const nodes = new Map(); document.querySelectorAll = () => [];
  document.querySelector = document.getElementById = key => {
    if (!nodes.has(key)) nodes.set(key, {classList:{toggle(){}, add(){}, remove(){}}, setAttribute(){}, addEventListener(){}, closest(){return null;}});
    return nodes.get(key);
  };
  const checked = p => p.then(r => { if (fault) throw fault; return r; });
  const ctx = vm.createContext({window, document, reports, URL, setInterval:() => 1, clearInterval(){},
    setTimeout:timer, clearTimeout:t => timers.delete(t), requestAnimationFrame:() => assert.fail('queued a task on frame')});
  web.runInContext(ctx); // boot in preview, attach only the offline bridge before the requested action
  // Observe the actual result handler; do not replace its asynchronous readback with a no-op.
  vm.runInContext(`const finish = finishOpResult; finishOpResult = async (name,r,resumed,target) => {
    const s = await finish(name,r,resumed,target); reports.push({name,...r,resumed}); return s; };`, ctx);
  window.ksu = ctx.ksu = {toast(){}, spawn(...args) { try { mockSpawn(...args); } catch (e) { fault = e; throw e; } } };
  return { run: (cmd, opts = {}) => checked(ctx.runOp(cmd, { quiet: true, ...opts })), resume: () => checked(ctx.resumeOp()),
    calls, reports, waits, storage, holdRead(p) { holdSample = p; }, busy:() => vm.runInContext('opActive',ctx),
    hide() { document.hidden = true; document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('pagehide')); },
    show() { document.hidden = false; window.dispatchEvent(new Event('pageshow')); document.dispatchEvent(new Event('visibilitychange')); } };
}

test('late ack and late publication: ticket preexists spawn; only status is retried', async () => {
  let id, late, polls = 0;
  const v = view(([verb, x, base, ...args], answer, m) => {
    if (verb === 'status' && !x) return answer('V2 NONE -');
    if (verb === 'submit') {
      id = x; assert.match(id, /^[a-f0-9]{32}$/); assert.equal(base, '-'); assert.deepEqual(args, ['lan', 'on']);
      assert.ok([...m.storage.values()].includes(id + '\nlan on'));
      late = answer; m.timeout(); return;
    }
    assert.equal(x, id);
    if (verb === 'status') {
      if (!polls++) return answer('V2 STALE ' + id);
      late('V2 STARTED ' + id); return answer(done(id, 'lan on'));
    }
    assert.equal(verb, 'clear-if'); answer('V2 CLEARED ' + id);
  });
  const r = await v.run('lan on'); assert.equal(r.rc, 0); assert.equal(r.out, 'mine');
  assert.deepEqual(v.calls.map(c => c[0]), ['status', 'submit', 'status', 'status', 'clear-if']);
  assert.deepEqual(v.waits, [300]);
});

test('explicit no-start is different from missing/unbound ack or absent metadata', async () => {
  for (const rejected of [true, false]) {
    let id, appear = false;
    const v = view(([verb, x], answer) => {
      if (verb === 'status' && !x) return answer('V2 NONE -');
      if (verb === 'submit') { id = x; return answer('V2 BUSY ' + (rejected ? x : foreign), 3); }
      assert.equal(x, id);
      if (verb === 'status') return answer(appear ? done(id, rollback) : 'V2 STALE ' + id);
      assert.equal(verb, 'clear-if'); answer('V2 CLEARED ' + id);
    });
    const r = await v.run(rollback);
    assert.equal(r.rc, rejected ? null : -2);
    assert.deepEqual(v.calls.map(x => x[0]), rejected ? ['status', 'submit'] : ['status', 'submit', 'status', 'status']);
    if (!rejected) {
      appear = true; await v.resume();
      assert.deepEqual(v.calls.slice(-2), [['status', id], ['clear-if', id]]);
      assert.equal(v.reports.at(-1).name, 'rollback'); assert.equal(v.reports.at(-1).out, 'mine');
    }
  }
});

test('never paints, returns or clears foreign LAN/update/rollback results', async () => {
  for (const [args, wrong, changeId] of [
    ['lan on', 'lan off', true], ['lan on', 'lan on', true], ['lan on', 'lan off', false],
    ["update 'v3.6.2'", 'update v3.6.1', false], [rollback, 'rollback --with-db', false],
    [rollback, 'rollback', false], [rollback, `rollback --if-core ${'c'.repeat(64)}`, false],
  ]) {
    const output = [];
    const v = view(([verb, x], answer) => {
      if (verb === 'submit') return answer('V2 STARTED ' + x);
      assert.equal(verb, 'status'); answer(x ? done(changeId ? foreign : x, wrong, 'foreign output', 2) : 'V2 NONE -');
    });
    const r = await v.run(args, { onOutput: t => output.push(t) });
    assert.ok([-2, -3].includes(r.rc)); assert.ok(!r.out.includes('foreign output'));
    assert.deepEqual(output, []); assert.deepEqual(v.calls.map(c => c[0]), ['status', 'submit', 'status']);
  }
});

test('clear raced a new generation: no unconditional fallback', async () => {
  let id;
  const v = view(([verb, x], answer) => {
    if (!x) return answer('V2 NONE -');
    if (verb === 'submit') { id = x; return answer('V2 STARTED ' + id); }
    assert.equal(x, id);
    if (verb === 'status') return answer(done(id, 'restart'));
    assert.equal(verb, 'clear-if'); answer('V2 STALE ' + id);
  });
  assert.equal((await v.run('restart')).rc, 0);
  assert.deepEqual(v.calls.at(-1), ['clear-if', id]);
});

test('no preflight support or invalid input: no native mutation, no v1 fallback', async () => {
  const v = view(([verb], answer) => { assert.equal(verb, 'status'); answer('用法：uiop start|poll|clear', 1); });
  for (const cmd of ['update v1;bad', 'lan on\nstop', 'rollback --force', 'set secret value', 'update --auto', 'start extra',
    'rollback', 'rollback --with-db', rollback.slice(0,-1), rollback+'a', `rollback --if-core ${'A'.repeat(64)}`]) {
    assert.equal((await v.run(cmd)).rc, null);
  }
  assert.equal(v.calls.length, 0); assert.equal((await v.run('start')).rc, null);
  assert.deepEqual(v.calls, [['status']]);
});

test('page hide before dispatch cancels the intent; pageshow only reads', async () => {
  let peek;
  const v = view(([verb], answer) => { assert.equal(verb, 'status'); if (!peek) peek = answer; else answer('V2 NONE -'); });
  const p = v.run('stop'); v.hide(); peek('V2 NONE -');
  assert.equal((await p).rc, null); assert.deepEqual(v.calls, [['status']]);
  v.show(); await nextTurn(); assert.deepEqual(v.calls, [['status'], ['status']]);
});

test('hidden follower does not consume; foreground revalidates even a DONE reply', async () => {
  let pending, id;
  const v = view(([verb, x], answer) => {
    if (!x) return answer('V2 NONE -');
    if (verb === 'submit') { id = x; return answer('V2 STARTED ' + x); }
    assert.equal(verb, 'status'); assert.equal(x, id);
    if (!pending) pending = answer; else answer('V2 STALE ' + id);
  });
  const p = v.run('update v1.2.3'); await nextTurn(); v.hide(); pending(done(id, 'update v1.2.3'));
  await nextTurn(); assert.deepEqual(v.calls.map(c => c[0]), ['status', 'submit', 'status']);
  v.show(); assert.ok((await p).rc < 0); assert.deepEqual(v.calls.at(-1), ['status', id]);
});

test('discarded page during clear: new WebView resumes by stored id, never submits', async () => {
  const storage = new Map(); let clear, id;
  const old = view(([verb, x], answer) => {
    if (!x) return answer('V2 NONE -');
    if (verb === 'submit') { id = x; return answer('V2 STARTED ' + x); }
    if (verb === 'status') return answer(done(id, 'check-update'));
    assert.equal(verb, 'clear-if'); clear = answer;
  }, storage);
  const p = old.run('check-update'); await nextTurn(); old.hide();
  assert.ok([...storage.values()].includes(id + '\ncheck-update'));
  const fresh = view(([verb, x], answer) => {
    assert.equal(x, id); answer(verb === 'status' ? done(id, 'check-update') : 'V2 CLEARED ' + id);
  }, storage);
  await fresh.resume(); assert.deepEqual(fresh.calls, [['status', id], ['clear-if', id]]);
  assert.equal(fresh.reports[0].rc, 0); assert.equal(fresh.reports[0].resumed, true);
  clear('V2 CLEARED ' + id); old.show(); await p;
});

test('fresh discovery only observes a legacy task; stored receipt never adopts a replacement', async () => {
  const v = view(([verb, id], answer) => { assert.equal(verb, 'status'); answer(done('Old123', 'doctor', 'legacy')); });
  await v.resume(); await v.resume(); assert.deepEqual(v.calls, [['status'], ['status']]);
  assert.equal(v.reports.length, 1); assert.equal(v.reports[0].out, 'legacy'); assert.equal(v.reports[0].observed,true);
  const stale = view(([verb, id], answer) => { assert.equal(verb, 'status'); assert.ok(id); answer(done(foreign, 'lan off', 'other')); },
    new Map([['a2a.uiop.v2', 'a'.repeat(32) + '\nlan on']]));
  await stale.resume(); assert.ok(stale.reports[0].rc < 0); assert.ok(!stale.reports[0].out.includes('other'));
});

test('reloaded view pins its own ticket, not a newer shared hint; hidden discovery is revalidated', async () => {
  const slot = 'a2a.uiop.v2', id = '1'.repeat(32);
  const shared = new Map([[slot, foreign + '\nlan off']]), session = new Map([[slot, id + '\nlan on']]);
  let pending;
  const v = view(([verb, x], answer) => {
    assert.equal(verb, 'status'); assert.equal(x, id);
    if (!pending) pending = answer; else answer('V2 STALE ' + id);
  }, shared, session);
  const p = v.resume(); await nextTurn(); v.hide(); pending(done(id, 'lan on'));
  await nextTurn(); assert.equal(v.reports.length, 0); v.show(); await p;
  assert.ok(v.reports[0].rc < 0); assert.equal(shared.get(slot), foreign + '\nlan off');
});

test('user action raced resume of a cleared ticket: read the old result, do not submit again', async () => {
  const id = '2'.repeat(32);
  const v = view(([verb, x], answer) => {
    if (verb === 'status') return answer(x ? done(id, 'restart') : 'V2 NONE ' + id);
    assert.equal(verb, 'clear-if'); assert.equal(x, id); answer('V2 CLEARED ' + id);
  }, new Map([['a2a.uiop.v2', id + '\nrestart']]));
  assert.equal((await v.run('restart')).rc, null); assert.equal(v.reports[0].rc, 0);
  assert.deepEqual(v.calls, [['status'], ['status', id], ['clear-if', id]]);
});

test('both resume paths keep ownership and defer clear until actual async terminal readback finishes', async () => {
  for (const byClick of [false,true]) {
    const id = '3'.repeat(32), storage = new Map([['a2a.uiop.v2',id+'\nrestart']]);
    const v = view(([verb,x], answer) => {
      if (verb === 'status') return answer(x ? done(id,'restart','pending',75) : 'V2 NONE '+id);
      assert.equal(verb,'clear-if'); assert.equal(x,id); answer('V2 CLEARED '+id);
    },storage);
    let release; v.holdRead(new Promise(r => { release = r; }));
    const p = byClick ? v.run('restart') : v.resume(); await nextTurn();
    assert.ok(v.busy()); assert.equal(storage.get('a2a.uiop.v2'),id+'\nrestart');
    assert.deepEqual(v.calls,byClick ? [['status'],['status',id]] : [['status',id]]); assert.deepEqual(v.reports,[]);
    release(); await p; assert.equal(v.busy(),false); assert.equal(v.reports[0].rc,75);
    assert.deepEqual(v.calls.at(-1),['clear-if',id]); assert.equal(storage.get('a2a.uiop.v2'),'');
  }
});

test('first submission keeps its ticket until terminal readback and presentation, even for rc 75', async () => {
  const storage = new Map(), slot = 'a2a.uiop.v2'; let id, release;
  const v = view(([verb,x], answer) => {
    if (verb === 'status') return answer(x ? done(id,'restart','pending',75) : 'V2 NONE -');
    if (verb === 'submit') { id = x; return answer('V2 STARTED '+x); }
    assert.equal(verb,'clear-if'); assert.equal(x,id);
    assert.equal(v.reports.length,1); assert.equal(v.reports[0].rc,75);
    assert.equal(storage.get(slot),id+'\nrestart'); answer('V2 CLEARED '+id);
  },storage);
  v.holdRead(new Promise(r => { release = r; }));
  const pending = v.run('restart'); await nextTurn();
  assert.equal(v.busy(),true); assert.equal(storage.get(slot),id+'\nrestart'); assert.deepEqual(v.reports,[]);
  assert.deepEqual(v.calls.map(c => c[0]),['status','submit','status']);
  await v.resume(); assert.equal(await v.run('restart'),null);
  release(); const r = await pending;
  assert.equal(r.rc,75); assert.equal(v.reports.length,1); assert.equal(v.reports[0].resumed,false);
  assert.equal(v.busy(),false); assert.equal(storage.get(slot),'');
  assert.deepEqual(v.calls.map(c => c[0]),['status','submit','status','clear-if']);
});

test('a stored legacy rollback is readable but never grants a new restore offer', async () => {
  for (const cmd of ['rollback','rollback --with-db']) {
    const id = '4'.repeat(32), slot = 'a2a.uiop.v2';
    const v = view(([verb,x], answer) => {
      assert.equal(x,id);
      if (verb === 'status') return answer(done(id,cmd,'old result',2));
      assert.equal(verb,'clear-if'); answer('V2 CLEARED '+id);
    },new Map([[slot,id+'\n'+cmd]]));
    await v.resume(); assert.equal(v.reports[0].out,'old result'); assert.equal(v.reports[0].rc,2);
    assert.deepEqual(v.calls,[['status',id],['clear-if',id]]); assert.equal(v.storage.get(slot),'');
  }
});

test('UNKNOWN without a readable generation preserves the original ticket until confirmed', async () => {
  const id = '5'.repeat(32), slot = 'a2a.uiop.v2'; let available = false;
  const v = view(([verb,x], answer) => {
    assert.equal(x,id);
    if (verb === 'status') return answer(available ? done(id,'restart') : 'V2 UNKNOWN -');
    assert.ok(available); assert.equal(verb,'clear-if'); answer('V2 CLEARED '+id);
  },new Map([[slot,id+'\nrestart']]));
  await v.resume(); assert.equal(v.reports[0].rc,-2); assert.equal(v.storage.get(slot),id+'\nrestart');
  available = true; await v.resume(); assert.equal(v.reports.at(-1).rc,0); assert.equal(v.storage.get(slot),'');
  assert.deepEqual(v.calls,[['status',id],['status',id],['status',id],['clear-if',id]]);
});
