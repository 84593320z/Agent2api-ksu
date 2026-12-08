// Cross the real WebUI / shell wire. The bridge dispatches only to the Python
// suite's inert temp-dir driver by argv, never to Android or a shell command line.
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { spawnSync, execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const tests = fileURLToPath(new URL('.', import.meta.url)), mod = fileURLToPath(new URL('../module', import.meta.url));
const program = new vm.Script(readFileSync(join(mod, 'webroot/index.html'), 'utf8').split('<script>')[1].split('</script>')[0]);
const driverText = execFileSync('python3', ['-B', '-c', 'from test_rollback_consent import DRIVER_SOURCE; print(DRIVER_SOURCE)'], {cwd:tests});

async function page(t, {decide, changeOffer, loseClear = false} = {}) {
  const box = mkdtempSync(join(tmpdir(), 'a2a-consent-web-')); t.after(() => rmSync(box, {recursive:true, force:true}));
  const driver = join(box, 'driver'); writeFileSync(driver, driverText);
  const env = {FIX:box, MODDIR:mod, LC_ALL:'C', PATH:'/usr/bin:/bin'};
  function shell(...args) {
    const r = spawnSync('/bin/sh', [driver,...args], {env, cwd:box, encoding:'utf8', timeout:20000});
    assert.ifError(r.error); assert.notEqual(r.status,null); assert.ok(!existsSync(join(box,'forbidden')),r.stderr); return r;
  }
  function must(...args) { const r = shell(...args); assert.equal(r.status,0,r.stderr); return r.stdout; }
  must('init');
  const read = p => readFileSync(join(box,'data',p), 'utf8').trim();
  const calls = [], dialogs = [], nodes = new Map(), document = new EventTarget(), window = new EventTarget();
  function node(key) {
    if (!nodes.has(key)) nodes.set(key, {classList:{toggle(){}, add(){}, remove(){}}, style:{}, setAttribute(){}, removeAttribute(){},
      addEventListener(){}, closest(){return null;}, querySelector:k => node(k), focus(){}, scrollIntoView(){}});
    return nodes.get(key);
  }
  document.querySelectorAll = () => []; document.querySelector = document.getElementById = node;
  let nonce = 0, fault;
  window.crypto = {getRandomValues: a => a.fill(++nonce)};
  const ctx = vm.createContext({window, document, URL, setInterval:() => 1, clearInterval(){}, setTimeout:() => 1, clearTimeout(){},
    ask: async d => { dialogs.push(d); return {index: dialogs.length === 1 ? 1 : (decide?.(must) ?? 1)}; },
    progress:() => ({d:node('progress'),close(){}})});
  program.runInContext(ctx); // preview until the fixture bridge is attached
  vm.runInContext('dialog = ask; opSheet = progress;',ctx); // only supply human decisions / progress DOM
  window.ksu = ctx.ksu = {toast(){}, spawn(cmd,_a,_o,handle) {
    try {
      let r;
      if (cmd.endsWith(' status-json')) {
        r = {status:0, stdout:JSON.stringify({running:false,healthy:false,updating:false,state:'stopped',pid:'',supervisor_pid:'',
          core_version:read('core/active/VERSION'),previous_version:read('core/previous/VERSION'),has_previous:true,
          db_backup:read('core/db-backup/.time'),blocked:existsSync(join(box,'data/core/blocked')) ? read('core/blocked') : '',transaction_pending:false})};
      } else {
        const match = / uiop (.+)$/.exec(cmd); assert.ok(match,cmd);
        const words = match[1].split(' '), [verb,id,,...args] = words; calls.push(words);
        if (loseClear && verb === 'clear-if') r = {status:3,stdout:'RETRY'};
        else {
          r = shell('uiop',...words);
          if (verb === 'submit' && !r.status) must('worker',id,...args); // deliver the queued work once
          if (verb === 'rollback-plan' && changeOffer) r = changeOffer(r);
        }
      }
      const reply = window[handle]; reply.stdout.emit('data',r.stdout); reply.emit('exit',r.status);
    } catch (e) { fault = e; throw e; }
  }};
  await ctx.reconnect(); await node('rollbackItem').onclick(); if (fault) throw fault;
  return {calls, dialogs, read, ctx, result:node('updResultText').textContent, out:node('updOut').textContent};
}
const submits = ui => ui.calls.filter(([v]) => v === 'submit');
function assertBound(ui) {
  const [first, second] = submits(ui); assert.equal(submits(ui).length,2);
  assert.deepEqual(first.slice(2), ['-','rollback']);
  assert.deepEqual(second.slice(2,6), [first[1],'rollback','--with-db-if',first[1]]);
  assert.match(second[6],/^[0-9a-f]{64}$/); assert.equal(second.length,7);
  const i = ui.calls.findIndex(([v]) => v === 'rollback-plan');
  assert.deepEqual(ui.calls[i], ['rollback-plan',first[1]]); assert.deepEqual(ui.calls[i-1], ['clear-if',first[1]]);
  assert.match(ui.dialogs[1].summary,/2026-02-01 12:00:00.*密钥.*丢失/);
}

test('confirmed sheet restores the attested image, even if clear-if did not hide the first result', async t => {
  for (const loseClear of [false,true]) {
    const ui = await page(t,{loseClear}); assertBound(ui);
    assert.equal(ui.read('home/agent2api.db'),'before'); assert.equal(ui.read('core/active/VERSION'),'1.0.0');
    assert.match(ui.result,/返回 0/);
  }
});

test('CLI replaces only the backup WAL during the second sheet: same visible labels, no restore or fallback', async t => {
  const ui = await page(t,{decide: must => { must('switch','wal'); return 1; }}); assertBound(ui);
  assert.equal(ui.read('home/agent2api.db'),'live'); assert.equal(ui.read('core/active/VERSION'),'2.0.0');
  assert.match(ui.result,/返回 1/); assert.match(ui.out,/未提交数据库恢复/);
});

test('absent, malformed, wrong-ID, wrong-label or old-ctl offer cannot open a restore sheet', async t => {
  for (const changeOffer of [r => ({...r,stdout:''}), r => ({...r,stdout:r.stdout.replace(/[a-f0-9]{64}/,'../backup')}),
    r => ({...r,stdout:r.stdout.replace(/[a-f0-9]{32}/,'f'.repeat(32))}), r => ({...r,stdout:r.stdout.replace('1.0.0','1.0.1')}),
    r => ({...r,stdout:'V2 NONE -\n'}), r => ({...r,status:1})]) {
    const ui = await page(t,{changeOffer}); assert.equal(ui.dialogs.length,1); assert.equal(submits(ui).length,1);
    assert.equal(ui.read('home/agent2api.db'),'live'); assert.match(ui.result,/未提交数据库恢复/);
    const before = ui.calls.length; assert.equal((await ui.ctx.runOp('rollback --with-db',{quiet:true})).rc,null);
    assert.equal(ui.calls.length,before); // the old command is read-only even if called directly
  }
});

test('on-wire rejection of a syntactically valid but wrong digest never downgrades to naked CLI', async t => {
  const ui = await page(t,{changeOffer:r => ({...r,stdout:r.stdout.replace(/[0-9a-f]{64}/,'0'.repeat(64))})});
  assertBound(ui); assert.equal(ui.read('home/agent2api.db'),'live'); assert.equal(ui.read('run/uiop/cmd'),'rollback');
});
