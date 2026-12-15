"""Run both UIOP workers and manual rollback on private, inert host fixtures.

Use the recovery suite's relocated definitions, not the device dispatcher. Only
explicit worker deliveries exec a shell, and SELF is this fixture's own driver.
The actual core seals, DB image validation, journal, archive and receipt survive
across processes; no real device, proc, gateway, clock, sync or network is used.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_recovery as recovery
from fixture_shell import fixture_shell

A, B, C = (c * 32 for c in 'abc')
STAMP = '2026-02-01 12:00:00'
DRIVER = r'''
SELF=$FIX/driver; A2A_BB=
now() { echo 1000; }; ts() { echo '2026-02-01 12:00:00'; }
lock_take() { command mkdir "$RUND/$1.held" 2>/dev/null; }
lock_busy() { [ -d "$RUND/$1.held" ]; }; lock_drop() { rmdir "$RUND/$1.held"; }
never() { echo "$*" > "$FIX/forbidden"; exit 95; }
uiop_launch() { printf '%s\n' "$*" >> "$FIX/launches"; }; is_ours() { return 1; }
locked() { lock_busy update && lock_busy lifecycle && lock_busy core || never outside-writer-locks; }
observe_lifecycle() { locked; _super=; }
# Status is a separate read-only invocation. Run the real quiescence scan
# against a synthetic proc tree; keep the writer-lock assertions for actions.
if [ "$1" != status-json ]; then
  quiescent() { locked; }
  stat() { [ "$2" != '%d:%i' ] || locked; command stat "$@"; }
fi
mv() {
  # Shell locals are dynamically scoped: do not overwrite db_copy_family's
  # destination when observing the final .image.tmp -> .image rename.
  local dst
  for dst do :; done
  case $dst in ./rollback.offer|"$BLOCKF"|"$PENDDB") locked; echo "$dst" >> "$FIX/writes";; esac
  command mv "$@"
}
mkdir() { if [ "$1" = "$STAGE" ]; then locked; echo stage >> "$FIX/writes"; fi; command mkdir "$@"; }
kill() { never signal; }; db_sqlite() { return 1; }; http_get() { never http; }; launch_gateway() { never gateway; }
case "$1" in
  init) set -e; mkdirs
    for dir in "$ACTIVE" "$PREV"; do
      [ "$dir" != "$ACTIVE" ] && v=1.0.0 || v=2.0.0
      mkdir -p "$dir/ui"; echo "$v" > "$dir/VERSION"; echo "bin $v" > "$dir/agent2api-server"
      chmod 0700 "$dir/agent2api-server"; echo "ui $v" > "$dir/ui/index.html"; core_dir_seal "$dir"
    done
    z=$(db_hash "$ACTIVE/agent2api-server"); a=$(db_hash "$PREV/agent2api-server")
    echo before > "$DBF"; echo before-wal > "$DBF-wal"; mkdir "$DBB.tmp"; db_copy_family "$DBB.tmp" "$z" "$a"
    ts > "$DBB.tmp/.time"; now > "$DBB.tmp/.epoch"; mv "$DBB.tmp" "$DBB"
    echo live > "$DBF"; echo live-wal > "$DBF-wal"; echo live-shm > "$DBF-shm" ;;
  switch) set -e; lock_take update; lifecycle_core_take; trap 'lifecycle_core_drop; lock_drop update' EXIT
    case "$2" in
      active|previous) # Same version, binary, directory and seal inode, different *valid* UI tree
        dir=$CORED/$2; echo changed > "$dir/ui/index.html"; core_tree_sha "$dir" > "$dir/.core-sha256"; core_dir_valid "$dir" ;;
      clone) mv "$PREV" "$FIX/retired"; cp -a "$FIX/retired" "$PREV"; core_dir_valid "$PREV" ;;
      wal) # Same .for/.base/time, main and inodes. Publish a VALID image with only different WAL bytes.
        z=$(db_hash "$ACTIVE/agent2api-server"); a=$(db_hash "$PREV/agent2api-server")
        echo changed > "$DBB/agent2api.db-wal"; wal=$(db_hash "$DBB/agent2api.db-wal"); echo "$wal" > "$DBB/.sha.agent2api.db-wal"
        h=$(printf '%s\n' "$z $a $(db_hash "$DBB/agent2api.db") $wal -" | sha256sum); echo "${h%% *}" > "$DBB/.image"
        db_snapshot_for "$z" >/dev/null ;;
      *) never switch ;;
    esac ;;
  target) lock_take update && lifecycle_core_take || exit 94
    trap 'lifecycle_core_drop; lock_drop update' EXIT
    if rollback_target; then echo "$_rb_target"; fi ;;
  status-json) fixture_procfs || exit 94
    LATESTF=$RUND/latest.v2; MODEF=$RUND/mode; LOG=$LOGD/gateway.log
    cmd_status_json ;;
  uiop) shift; cmd_uiop "$@" ;;
  worker) shift; cmd_uiop_run "$@" ;;
  rollback) shift; cmd_rollback "$@" ;;
  *) never dispatch ;;
esac
'''


DRIVER_SOURCE = recovery.SETUP + recovery.DEFS + recovery.DOUBLES + DRIVER


class RollbackConsent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='a2a-consent-')
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name)
        self.driver = self.box / 'driver'
        self.driver.write_text(DRIVER_SOURCE)
        self.env = dict(PATH=os.defpath, FIX=temp.name, MODDIR=str(recovery.ROOT / 'module'), LC_ALL='C')
        self.data = self.box / 'data'; self.core = self.data / 'core'; self.run_dir = self.data / 'run'
        self.slot = self.run_dir / 'uiop'; self.db = self.data / 'home/agent2api.db'
        self.call('init')

    def call(self, *args, rc=0):
        r = subprocess.run([*fixture_shell(self.env), self.driver, *args], env=self.env, cwd=self.box,
                           capture_output=True, text=True, timeout=25)
        self.assertFalse((self.box / 'forbidden').exists(), (r.stdout, r.stderr))
        self.assertEqual(r.returncode, rc, (args, r.stdout, r.stderr))
        return r.stdout.strip()

    def submit(self, rid, base, *cmd):
        self.assertEqual(self.call('uiop', 'submit', rid, base, *cmd), 'V2 STARTED ' + rid)

    def first(self, rid=A, base='-'):
        cmd = ('rollback', '--if-core', self.call('target'))
        self.assertRegex(cmd[2], r'^[a-f0-9]{64}$')
        self.submit(rid, base, *cmd); self.call('worker', rid, *cmd)
        self.assertEqual(self.call('uiop', 'status', rid).splitlines()[:2], [f'V2 DONE {rid} 2', ' '.join(cmd)])
        self.call('uiop', 'clear-if', rid)  # production settleOp, BEFORE the sheet
        self.assertEqual(self.call('uiop', 'status'), 'V2 NONE ' + rid)

    def plan(self, rid=A):
        offer = self.call('uiop', 'rollback-plan', rid)
        self.assertRegex(offer, rf'^V2 ROLLBACK-PLAN {rid} [a-f0-9]{{64}} 2\.0\.0 1\.0\.0 {STAMP}$')
        return ('rollback', '--with-db-if', rid, offer.split()[3])

    def writes(self):
        return (self.box / 'writes').read_text().splitlines()

    def assert_no_restore(self):
        self.assertEqual(self.db.read_text(), 'live\n')
        self.assertEqual((self.core / 'active/VERSION').read_text(), '2.0.0\n')
        self.assertFalse((self.core / 'blocked').exists())
        self.assertFalse((self.run_dir / 'pending-db').exists()); self.assertFalse((self.run_dir / 'pending-core').exists())
        self.assertFalse(list(self.db.parent.glob('.db-re*')))

    def test_display_target_matches_worker_and_changes_on_identical_replacement(self):
        before = json.loads(self.call('status-json'))
        self.assertEqual((before['state'], before['health_state']), ('stopped', 'inactive'))
        self.assertEqual((before['core_version'], before['previous_version'], before['db_backup']),
                         ('2.0.0', '1.0.0', STAMP))
        self.assertTrue(before['has_previous'])
        self.assertEqual(before['rollback_target'], self.call('target'))
        self.call('switch', 'clone')
        after = json.loads(self.call('status-json'))
        self.assertEqual(after['rollback_target'], self.call('target'))
        self.assertNotEqual(before['rollback_target'], after['rollback_target'])
        self.assertFalse((self.box / 'writes').exists())
        self.assert_no_restore()

    def test_matching_offer_after_clear_applies_exact_image_and_is_idempotent(self):
        self.first(); cmd = self.plan(); self.assert_no_restore()
        self.submit(B, A, *cmd); self.submit(B, A, *cmd)
        self.call('uiop', 'clear-if', A)  # late clear, cannot erase B
        self.call('worker', B, *cmd)
        self.assertEqual(self.call('uiop', 'status', B).splitlines()[:2], [f'V2 DONE {B} 0', ' '.join(cmd)])
        self.assertEqual(self.db.read_text(), 'before\n'); self.assertEqual(self.db.with_name('agent2api.db-wal').read_text(), 'before-wal\n')
        self.assertEqual((self.core / 'active/VERSION').read_text(), '1.0.0\n')
        displaced, = self.db.parent.glob('.db-replaced.*'); self.assertEqual((displaced / self.db.name).read_text(), 'live\n')
        after = json.loads(self.call('status-json'))
        self.assertEqual((after['core_version'], after['blocked'], after['has_previous'], after['rollback_target']),
                         ('1.0.0', '2.0.0', False, ''))
        self.submit(B, A, *cmd); self.call('worker', B, *cmd, rc=1)
        self.assertEqual(len((self.box / 'launches').read_text().splitlines()), 2)

    def test_manual_cli_switch_while_confirmation_is_open(self):
        self.first(); cmd = self.plan(); self.call('rollback', '--with-db')  # real manual, unbound CLI entry
        self.assertEqual(self.call('uiop', 'status'), 'V2 NONE ' + A)  # CLI did not change UIOP
        self.assertEqual(self.db.read_text(), 'before\n'); before = self.writes()
        self.submit(B, A, *cmd); self.call('worker', B, *cmd)
        self.assertTrue(self.call('uiop', 'status', B).startswith(f'V2 DONE {B} 1\n'))
        self.assertEqual(self.writes(), before); self.assertEqual(len(list(self.db.parent.glob('.db-replaced.*'))), 1)

    def stale(self, change):
        self.first(); cmd = self.plan(); self.submit(B, A, *cmd)
        # Even AFTER a valid submit (last possible CLI race), never rebase consent.
        self.call('switch', change)
        keep = self.core / '.staging/dl/sentinel'; keep.parent.mkdir(parents=True); keep.write_text('leave alone')
        self.call('worker', B, *cmd)
        self.assertTrue(self.call('uiop', 'status', B).startswith(f'V2 DONE {B} 1\n'))
        self.assertEqual(self.writes(), ['./rollback.offer']); self.assertEqual(keep.read_text(), 'leave alone')
        self.assert_no_restore()

    def test_same_version_departure_tree(self): self.stale('active')
    def test_same_version_return_tree(self): self.stale('previous')
    def test_replacement_with_identical_bytes(self): self.stale('clone')
    def test_same_slot_same_backup_label_different_verified_wal(self): self.stale('wal')

    def test_no_attestation_no_restore_and_no_legacy_downgrade(self):
        (self.core / 'db-backup/.image').write_text('invalid\n')
        self.first(); fake = ('rollback', '--with-db-if', A, '0' * 64)
        self.call('uiop', 'rollback-plan', A, rc=1); self.call('uiop', 'submit', B, A, *fake, rc=1)
        for cmd in [('rollback', '--with-db'), fake, ('rollback', '--with-db-if', A, '../bad')]:
            self.call('uiop', 'start', *cmd, rc=1)
        self.call('uiop', 'submit', B, A, 'rollback', '--with-db', rc=1); self.call('worker', A, 'rollback', '--with-db', rc=1)
        self.assert_no_restore()

    def test_same_verb_wrong_receipt_and_superseded_first(self):
        self.first(); old = self.plan(); wrong = (*old[:3], '0' * 64)
        self.call('uiop', 'submit', B, A, *wrong, rc=1)
        self.first(B, A); current = self.plan(B); self.assertNotEqual(old[-1], current[-1])
        self.call('uiop', 'rollback-plan', A, rc=1); self.call('uiop', 'submit', C, B, *old, rc=1)
        self.call('uiop', 'submit', C, B, *current[:3], old[-1], rc=1)
        self.submit(C, B, *current); self.call('worker', C, *current[:3], old[-1], rc=1); self.assert_no_restore()

    def test_only_the_original_bound_done_2_receipt_qualifies(self):
        self.first(); cmd = self.plan()
        for changed, value in [('rc', '0'), ('rc', '75'), ('cmd', 'rollback --with-db'), ('cmd', 'rollback'), ('cmd', 'doctor')]:
            file = self.slot / changed; original = file.read_bytes(); file.write_text(value + '\n')
            self.call('uiop', 'rollback-plan', A, rc=1); self.call('uiop', 'submit', B, A, *cmd, rc=1)
            file.write_bytes(original)
        self.assert_no_restore()

    def test_legacy_restore_result_is_readable_not_consent(self):
        self.call('uiop', 'start', 'doctor'); legacy = (self.slot / 'id').read_text().strip()
        self.assertEqual(len(legacy), 6)
        (self.slot / 'cmd').write_text('rollback --with-db\n'); (self.slot / 'rc').write_text('2\n')
        (self.slot / 'out').write_text('old result\n')
        self.assertEqual(self.call('uiop', 'poll').splitlines(), ['DONE 2', 'rollback --with-db', '0', 'old result'])
        self.call('uiop', 'rollback-plan', legacy, rc=1); self.call('worker', legacy, 'rollback', '--with-db', rc=1)
        self.call('uiop', 'submit', B, legacy, 'rollback', '--with-db-if', legacy, '0' * 64, rc=1)
        self.assert_no_restore()

    def test_empty_db_first_confirmation_never_rebases_before_worker(self):
        for member in self.db.parent.glob('agent2api.db*'):
            member.rename(self.box / member.name)
        self.call('uiop', 'submit', A, '-', 'rollback', rc=1)
        self.call('uiop', 'start', 'rollback', rc=1)
        self.call('uiop', 'start', 'rollback', '--if-core', self.call('target'), rc=1)
        self.assertFalse((self.box / 'launches').exists())
        base = '-'
        for rid, change in [(A, 'previous'), (B, 'clone'), (C, 'active')]:
            cmd = ('rollback', '--if-core', self.call('target'))
            self.submit(rid, base, *cmd); self.call('switch', change)
            self.assertNotEqual(self.call('target'), cmd[-1])
            self.call('worker', rid, *cmd)
            self.assertTrue(self.call('uiop', 'status', rid).startswith(f'V2 DONE {rid} 1\n'))
            self.assertFalse((self.box / 'writes').exists())
            self.assertFalse((self.core / 'blocked').exists())
            self.assertEqual((self.core / 'active/VERSION').read_text(), '2.0.0\n')
            base = rid

    def test_matching_empty_db_confirmation_commits_once(self):
        for member in self.db.parent.glob('agent2api.db*'):
            member.rename(self.box / member.name)
        cmd = ('rollback', '--if-core', self.call('target'))
        self.submit(A, '-', *cmd); self.call('worker', A, *cmd)
        self.assertTrue(self.call('uiop', 'status', A).startswith(f'V2 DONE {A} 0\n'))
        self.assertEqual((self.core / 'active/VERSION').read_text(), '1.0.0\n')
        self.assertEqual((self.core / 'blocked').read_text(), '2.0.0\n')
        self.assertFalse(self.db.exists())
        self.call('worker', A, *cmd, rc=1)

    def test_torn_redirected_and_wrong_generation_record(self):
        self.first(); cmd = self.plan(); file = self.slot / 'rollback.offer'; valid = file.read_bytes()
        for bad in (b'', valid + b'\n', valid.replace(A.encode(), B.encode()), valid.replace(cmd[-1].encode(), b'../file')):
            file.write_bytes(bad); self.call('uiop', 'rollback-plan', A, rc=1); self.call('uiop', 'submit', B, A, *cmd, rc=1)
        dest = self.box / 'not-a-receipt'; dest.write_bytes(valid); file.unlink(); file.symlink_to(dest)
        self.call('uiop', 'rollback-plan', A, rc=1); self.call('uiop', 'submit', B, A, *cmd, rc=1); self.assert_no_restore()


if __name__ == '__main__':
    unittest.main()
