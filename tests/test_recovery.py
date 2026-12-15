"""Host-only crash-boundary tests. Never source the device bootstrap or dispatcher.

Each sh() gets a fresh synthetic procfs; the SQLite families, core trees, PID
records and transaction files persist between shells. Admission, locks, writer
and socket ownership checks, HTTP readiness logic, sealing, rollback and restore
are production code. Only the process/socket data, HTTP response, capacity, sync,
configuration, version lookup and notifications are fixtures. No gateway runs.
"""
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from fixture_shell import fixture_shell

ROOT = Path(__file__).resolve().parents[1]
CTL = (ROOT / 'module/agent2api-ctl').read_text()
DEFS = CTL[CTL.index('\nmkd() {'):CTL.index('\ncase "$1" in\n  start)')]
# Relocate device paths, not the functions that decide whether a writer is gone
# or a listener belongs to this launch. The DB libraries are sourced unmodified.
DEFS = DEFS.replace('/proc/', '$PROC/').replace('/system/', './system/')
SETUP = '''
DATA=$FIX/data; CORED=$DATA/core; RUND=$DATA/run; HOMED=$DATA/home
ETCD=$DATA/etc; LOGD=$DATA/logs
ACTIVE=$CORED/active; GOOD=$CORED/good; PREV=$CORED/previous; STAGE=$CORED/.staging
DBB=$CORED/db-backup; DBF=$HOMED/agent2api.db; BLOCKF=$CORED/blocked
HEALTHD=$CORED/healthy; PENDF=$RUND/pending-core; PENDDB=$RUND/pending-db
SUPLOG=$DATA/log; BUNDLED=$FIX/1; TMPD=$FIX/tmp; A2A_DB_BACKUP_MAX_MB=1024
SUPF=$RUND/supervisor.pid; PIDF=$RUND/gateway.pid; TICKF=$RUND/ticker.pid
STOPF=$RUND/stop; STATEF=$RUND/state; LIVEF=$RUND/launch.conf
AGENT2API_HOST=127.0.0.1; AGENT2API_PROXY_PORT=3065
'''
DOUBLES = r'''
load_env() { :; }; notify() { :; }; db_barrier() { :; }
free_kb() { echo "${SPACE:-9000000}"; }; bin_version() { cat "${1%/*}/VERSION"; }
db_sqlite() { [ -n "$SQLITE" ] && "$SQLITE" "$@"; }
kill() { echo 'unexpected signal' > "$FIX/unexpected"; exit 93; }

fixture_process() { # PID, birth tick (field 22), PPID, SID (= PGID), comm
  mkdir -p "$PROC/$1/fd" && : > "$PROC/$1/cmdline" &&
    printf '%s (%s) S %s %s %s 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' \
      "$1" "$5" "$3" "$4" "$4" "$2" > "$PROC/$1/stat"
}
fixture_procfs() {
  PROC=$(mktemp -d ./proc.XXXXXX) || return 1
  export PROC
  mkdir -p "$PROC/sys/kernel/random" &&
    echo abcdef01-2345-6789-abcd-0123456789ab > "$PROC/sys/kernel/random/boot_id" &&
    echo '123.00 0.00' > "$PROC/uptime" && fixture_process 1 1 0 1 init &&
    fixture_process "$$" 20 1 "$$" sh && ln -s "$$" "$PROC/self"
}
fixture_gateway() { # called by the supervisor, not by an actual child process
  admit_supervisor || return 1
  GW=$(( $$ + 1 )); GWREF="$GW 27"
  fixture_process "$GW" 27 "$$" "$$" agent2api-server && mkdir "$PROC/$GW/net" &&
    echo '0: 0100007F:0BF9 00000000:0000 0A 0 0 0 0 0 37' > "$PROC/$GW/net/tcp" &&
    ln -s 'socket:[37]' "$PROC/$GW/fd/7" &&
    atomic_record "$LIVEF" "$GWREF $SUP_BOOT|127.0.0.1|3065|3065" &&
    atomic_record "$PIDF" "$GWREF $SUP_BOOT"
}
fixture_writer() { # unregistered, in an unrelated session; only the open inode ties it to the DB
  local p=$(( $$ + 2 ))
  fixture_process "$p" 31 1 "$p" worker && ln -s "$1" "$PROC/$p/fd/4"
}
'''
# A transport double, not a health() double. No connection or other curl mode.
CURL = r'''#!/bin/sh
for url do :; done
[ "$url" = http://127.0.0.1:3065/health ] || { echo 'unexpected URL' > "$FIX/unexpected"; exit 93; }
if [ -f "$PROC/http-once" ]; then cat "$PROC/http-once" && rm "$PROC/http-once"
else printf '%s\n' "$HTTP_STATUS"; fi
'''
NAMES = ('agent2api.db', 'agent2api.db-wal', 'agent2api.db-shm')
MARGIN = 204800


def family(d):
    return {n: (d / n).read_bytes() for n in NAMES if (d / n).is_file()}


def put(d, members):
    for n in NAMES:
        p = d / n
        if n in members:
            p.write_bytes(members[n])
        elif p.exists():
            p.unlink()


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = tempfile.TemporaryDirectory(prefix='a2a-recovery-')
        cls.addClassCleanup(cls.suite.cleanup)
        cls.tmp = Path(cls.suite.name)
        cls.lib = cls.tmp / 'fixture.sh'
        cls.lib.write_text(SETUP + DEFS + DOUBLES)

    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=self.tmp)
        self.addCleanup(t.cleanup)
        self.p = Path(t.name)
        self.core = self.p / 'data/core'
        self.home = self.p / 'data/home'
        self.run = self.p / 'data/run'
        self.b = self.core / 'db-backup'
        self.nxt = self.core / 'db-backup.next'
        self.active = self.core / 'active'
        self.stage = self.core / '.staging/core'
        self.pending = self.run / 'pending-db'
        self.txn = self.home / '.db-restore'
        for d in (self.core, self.home, self.run, self.p / 'tmp'):
            d.mkdir(parents=True)
        curl = self.p / 'system/bin/curl'
        curl.parent.mkdir(parents=True)
        curl.write_text(CURL)
        curl.chmod(0o700)
        for v in ('1', '2'):
            d = self.p / v
            (d / 'ui').mkdir(parents=True)
            (d / 'ui/index.html').write_text('ui ' + v)
            (d / 'VERSION').write_text(v + '.0.0\n')
            (d / 'agent2api-server').write_text('inert fixture ' + v)
            (d / 'agent2api-server').chmod(0o700)
        self.a, self.z = (hashlib.sha256((self.p / v / 'agent2api-server').read_bytes()).hexdigest() for v in ('1', '2'))
        self.sh('core_dir_seal "$FIX/1" && core_dir_seal "$FIX/2"')
        for name, v in [('previous', '1'), ('good', '1'), ('active.old', '1'), ('active', '2')]:
            shutil.copytree(self.p / v, self.core / name)

    def sh(self, code, rc=0, cli='', space=None, *, processes='offline', http=503):
        env = dict(PATH=os.defpath, LC_ALL='C', FIX=str(self.p), LIBRARY=str(self.lib),
                   MODDIR=str(ROOT / 'module'), HOME=str(self.p), TMPDIR=str(self.p / 'tmp'),
                   A=self.a, Z=self.z, SQLITE=cli, HTTP_STATUS=str(http),
                   SPACE='' if space is None else str(space))
        prepare = {'offline': ':', 'supervisor': 'admit_supervisor', 'gateway': 'fixture_gateway'}[processes]
        # A fixture setup error must not satisfy a test expecting a refusal (rc 1).
        script = f'. "$LIBRARY" && fixture_procfs || exit 90\n{prepare} || exit 91\n{code}'
        res = subprocess.run([*fixture_shell(env), '-c', script], cwd=self.p, env=env, text=True, capture_output=True, timeout=45)
        self.assertFalse((self.p / 'unexpected').exists(), 'Unexpected signal or HTTP request')
        if res.returncode != rc:
            log = self.p / 'data/log'
            self.fail(f'{code}: wanted {rc}, got {res.returncode}\n{res.stdout}{res.stderr}\n'
                      + (log.read_text() if log.exists() else ''))
        return res.stdout.strip()

    def database(self, version=3, wal_version=None):
        # Capture a quiescent image while the synthetic connection still owns its
        # WAL, before SQLite checkpoints it on close. No connection to live fixtures.
        with tempfile.TemporaryDirectory(dir=self.p) as d:
            d = Path(d)
            con = sqlite3.connect(d / NAMES[0], isolation_level=None)
            try:
                con.execute('CREATE TABLE fixture(a)')
                con.execute(f'PRAGMA user_version={version}')
                if wal_version is not None:
                    con.execute('PRAGMA journal_mode=WAL')
                    con.execute('PRAGMA wal_autocheckpoint=0')
                    con.execute(f'PRAGMA user_version={wal_version}')
                    self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], wal_version)
                image = family(d)
                self.assertEqual(int.from_bytes(image[NAMES[0]][60:64], 'big'), version)
                return image
            finally:
                con.close()

    def snapshot(self, members):
        put(self.home, members)
        self.sh('backup_db_for "$Z"')
        self.assertEqual(family(self.nxt), members)

    def stage_core(self):
        self.stage.parent.mkdir()
        shutil.copytree(self.p / '1', self.stage)

    def test_module_upgrade_keeps_newer_or_blocked_core_and_checks_backup_budget(self):
        live = self.database(wal_version=4)
        put(self.home, live)
        self.sh('sync_core && core_dir_valid "$ACTIVE" "$Z"')  # installed core is newer
        upgrade = 'BUNDLED=$FIX/2; sync_core && core_dir_valid "$ACTIVE" '
        self.sh('install_core_dir "$FIX/1" "$ACTIVE" && core_dir_valid "$ACTIVE" "$A"')
        blocked = self.core / 'blocked'
        blocked.write_text('2.0.0\n')
        self.sh(upgrade + '"$A"')
        blocked.unlink()
        self.sh(upgrade + '"$A"', space=0)
        self.sh(upgrade + '"$Z" && core_dir_valid "$ACTIVE.old" "$A"')
        self.assertEqual(family(self.home), live)
        self.sh('backup_db_for "$Z" && db_backup_valid "$Z"')
        self.assertEqual(family(self.nxt), live)

    def prepare_upgrade(self, live, *, pending=True):
        put(self.home, live)
        self.sh('install_core_dir "$FIX/1" "$ACTIVE" && core_dir_valid "$ACTIVE" "$A" && db_backup_preflight')
        if pending:
            self.stage.parent.mkdir()
            shutil.copytree(self.p / '2', self.stage)
            self.sh('atomic_record "$PENDF" "$STAGE/core"')

    def test_hot_update_rechecks_wal_after_shutdown_before_replacing_active(self):
        live = self.database()
        self.prepare_upgrade(live)
        live[NAMES[1]] = bytes(1024 * 1024)
        put(self.home, live)
        self.sh('A2A_DB_BACKUP_MAX_MB=1; finish_pending_transaction', rc=1)
        self.sh('core_dir_valid "$ACTIVE" "$A" && core_dir_valid "$ACTIVE.old" "$Z" && db_file "$PENDF" && ! db_exists "$DBB.next"')
        self.assertEqual(family(self.home), live)
        self.sh('finish_pending_transaction && ! pending_transaction_present && core_dir_valid "$ACTIVE" "$Z" && '
                'core_dir_valid "$ACTIVE.old" "$A" && db_backup_valid "$Z" && [ "$(db_text "$DBB.next/.base")" = "$A" ]')
        self.assertEqual(family(self.nxt), live)

    def test_bundle_rechecks_actual_free_space_after_copy_and_preserves_prior(self):
        live = self.database()
        self.prepare_upgrade(live, pending=False)
        self.sh(r'''
            BUNDLED=$FIX/2
            free_kb() { if [ -s "$ACTIVE.tmp.$$/.core-sha256" ]; then echo 204813; else echo 204817; fi; }
            db_backup_preflight || exit 94
            sync_core
        ''', rc=1)
        self.sh('core_dir_valid "$ACTIVE" "$A" && core_dir_valid "$ACTIVE.old" "$Z" && ! db_exists "$DBB.next"')
        self.sh('BUNDLED=$FIX/2; sync_core && core_dir_valid "$ACTIVE" "$Z" && db_backup_valid "$Z"')
        self.assertEqual((self.nxt / '.base').read_text().strip(), self.a)
        self.assertEqual(family(self.nxt), live)

    def test_pending_update_never_replaces_an_existing_verified_recovery_point(self):
        saved, live = self.database(2), self.database(3)
        self.snapshot(saved)
        self.prepare_upgrade(live)
        self.sh('db_copy_family() { exit 99; }; finish_pending_transaction && core_dir_valid "$ACTIVE" "$Z" && '
                '! db_exists "$PENDF" && db_backup_valid "$Z"')
        self.sh('launch_unverified "$Z" && guard_first_launch "$Z" && release_failed_launch "$Z" 2 1 && launch_unverified "$Z"')
        self.sh('auto_rollback failed-retry', processes='supervisor', rc=1)
        self.assertEqual(family(self.nxt), saved)
        self.assertEqual(family(self.home), live)

    def test_pending_update_reuses_identical_verified_point_without_veto(self):
        live = self.database(2, 3)
        self.snapshot(live)
        self.prepare_upgrade(live)
        self.sh('db_copy_family() { exit 99; }; finish_pending_transaction && core_dir_valid "$ACTIVE" "$Z" && '
                '! launch_unverified "$Z" && ! pending_transaction_present && db_backup_valid "$Z"')
        self.assertEqual(family(self.nxt), live)

    def test_reused_image_without_proven_base_cannot_authorize_auto_restore(self):
        live = self.database(2)
        put(self.home, live)
        self.sh('mkdir "$DBB.tmp" && db_copy_family "$DBB.tmp" "$Z" unknown && mv "$DBB.tmp" "$DBB.next"')
        self.prepare_upgrade(live)
        self.sh('guard_first_launch() { return 1; }; finish_pending_transaction', rc=1)
        self.sh('core_dir_valid "$ACTIVE" "$A" && db_file "$PENDF" && finish_pending_transaction && '
                'core_dir_valid "$ACTIVE" "$Z" && launch_unverified "$Z" && db_backup_valid "$Z"')
        self.assertEqual(family(self.home), live)

    def test_unpublished_upgrade_snapshot_is_not_reused_if_old_core_runs_again(self):
        self.prepare_upgrade(self.database(2), pending=False)
        self.sh('BUNDLED=$FIX/2; mv() { if [ "$1" = "$ACTIVE" ] && [ "$2" = "$ACTIVE.old" ]; then exit 73; fi; command mv "$@"; }; sync_core', rc=73)
        self.sh('core_dir_valid "$ACTIVE" "$A" && ! db_exists "$DBB.next" && db_slot_valid "$DBB.tmp"')
        later = self.database(7)
        put(self.home, later)
        self.sh('BUNDLED=$FIX/2; sync_core && db_backup_valid "$Z"')
        self.assertEqual(family(self.nxt), later)

    def test_upgrade_interruption_before_snapshot_publication_keeps_pending_on_retry(self):
        live = self.database(3, 5)
        self.prepare_upgrade(live)
        self.sh('mv() { if [ "$1" = "$DBB.tmp" ] && [ "$2" = "$DBB.next" ]; then return 1; fi; command mv "$@"; }; finish_pending_transaction', rc=1)
        self.sh('core_dir_valid "$ACTIVE" "$Z" && core_dir_valid "$ACTIVE.old" "$A" && db_file "$PENDF" && ! db_exists "$DBB.next"')
        self.sh('finish_pending_transaction && db_backup_valid "$Z" && ! pending_transaction_present && '
                '[ "$(db_text "$DBB.next/.base")" = "$A" ]')
        self.assertEqual(family(self.nxt), live)

    def test_unpromoted_candidate_uses_verified_good_even_without_previous(self):
        (self.core / 'previous').rename(self.p / 'unused')
        self.sh('rollback_target && [ "$_rb_dir:$_rb_version" = "$GOOD:1.0.0" ] && cmd_rollback')
        self.checked_keep({})
        self.sh('cmd_rollback', rc=1)
        self.sh('BUNDLED=$FIX/2; ! rollback_target && sync_core && core_dir_valid "$ACTIVE" "$A" && [ "$(status_blocked)" = 2.0.0 ]')

    def test_unpromoted_candidate_never_skips_good_for_older_previous(self):
        self.sh('echo 0.7.0 > "$PREV/VERSION" && core_tree_sha "$PREV" > "$PREV/.core-sha256" && '
                'core_dir_valid "$PREV" && rollback_target && [ "$_rb_version" = 1.0.0 ] && cmd_rollback')
        self.checked_keep({})

    def test_promoted_candidate_uses_previous_and_rejects_return_to_blocked_build(self):
        self.sh('install_core_dir "$ACTIVE" "$GOOD" && rollback_target && [ "$_rb_dir" = "$PREV" ] && cmd_rollback')
        self.checked_keep({})
        self.sh('cmd_rollback', rc=1)
        self.sh('! rollback_target && [ "$(status_blocked)" = 2.0.0 ] && core_dir_valid "$ACTIVE" "$A"')
        self.sh('backup_db_for "$A" && snapshot_good "$A" "$GWREF" && core_dir_valid "$GOOD" "$A" && '
                'core_dir_valid "$PREV" "$Z" && ! rollback_target', processes='gateway', http=200)
        self.sh('cmd_rollback', rc=1)
        self.sh('[ "$(status_blocked)" = 2.0.0 ] && core_dir_valid "$ACTIVE" "$A"')
        self.checked_keep({})

    def test_missing_predecessor_evidence_and_repeated_tree_are_not_rollbacks(self):
        (self.core / 'active.old').rename(self.p / 'unwitnessed')
        self.sh('cmd_rollback', rc=1)
        self.assert_rollback_not_started({})
        self.sh('install_core_dir "$ACTIVE" "$GOOD" && install_core_dir "$ACTIVE" "$PREV" && ! rollback_target')
        self.sh('cmd_rollback', rc=1)
        self.assert_rollback_not_started({})

    def test_manual_copy_crash_reclaims_private_scratch_and_quarantines_legacy(self):
        self.sh('cp() { command cp "$@" || exit 97; exit 74; }; cmd_rollback', rc=74)
        self.assertTrue((self.stage.parent / 'x/agent2api-server').exists())
        stranded = self.stage.parent / 'core.tmp.1234'
        stranded.mkdir()
        (stranded / 'unrecognised').write_bytes(b'preserve')
        self.sh('cmd_rollback')
        self.checked_keep({})
        self.assertEqual((self.core / '.interrupted-core.tmp.1234/unrecognised').read_bytes(), b'preserve')

    def test_invalid_legacy_scratch_or_restore_marker_stays_in_place(self):
        self.sh('mkdir -p "$STAGE/core.tmp.notes" && ! clear_staging_area && db_dir "$STAGE/core.tmp.notes" && '
                'mv "$STAGE/core.tmp.notes" "$STAGE/core.tmp.234" && touch "$STAGE/core.tmp.234/.db-restore-for" && '
                '! clear_staging_area && db_file "$STAGE/core.tmp.234/.db-restore-for"')

    def test_same_release_selects_bundled_ui_only_for_the_exact_verified_binary(self):
        bundle = self.p / '2'
        # A different UI under the same release is allowed. The installed tree
        # and its rollback point must remain byte-for-byte untouched.
        (bundle / '.core-sha256').unlink()
        (bundle / 'ui/index.html').write_text('module UI')
        self.sh('core_dir_seal "$FIX/2"')
        choose = 'BUNDLED=$FIX/2; sync_core && gateway_ui_dir "$(db_hash "$ACTIVE/agent2api-server")"'
        self.assertEqual(self.sh(choose), str(bundle / 'ui'))
        (bundle / 'ui/index.html').write_text('unsealed change')
        self.assertEqual(self.sh(choose), str(self.active / 'ui'))
        (bundle / '.core-sha256').unlink()
        (bundle / 'agent2api-server').write_bytes(b'different build, same version label')
        self.sh('core_dir_seal "$FIX/2"')
        self.assertEqual(self.sh(choose), str(self.active / 'ui'))
        self.sh('core_dir_valid "$ACTIVE" "$Z" && core_dir_valid "$ACTIVE.old" "$A"')
        self.assertEqual((self.active / 'ui/index.html').read_text(), 'ui 2')

    def queue(self):
        self.stage_core()
        self.sh('db_begin_restore "$Z" "$STAGE/core"')
        self.assertTrue(self.pending.read_text().startswith('db2 intent stage '))
        self.assertFalse((self.stage / '.db-restore-for').exists())
        self.assertFalse((self.run / 'pending-core').exists())

    def assert_rollback_not_started(self, live):
        self.assertEqual(family(self.home), live)
        self.assertEqual((self.active / 'agent2api-server').read_bytes(), (self.p / '2/agent2api-server').read_bytes())
        for marker in (self.pending, self.run / 'pending-core', self.txn, self.stage, self.core / 'blocked'):
            self.assertFalse(marker.exists(), marker)
        self.assertEqual(list(self.home.glob('.db-replaced.*')), [])
        self.assertEqual(list(self.core.glob('.rollback-core-*')), [])

    def checked_keep(self, live):
        self.assertEqual(family(self.home), live)
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '1.0.0')
        for marker in (self.pending, self.run / 'pending-core', self.txn, self.stage):
            self.assertFalse(marker.exists(), marker)
        self.assertFalse(list(self.home.glob('.db-replaced.*')))

    def checked_restore(self, expected, displaced):
        self.assertEqual(family(self.home), expected)
        archives = list(self.home.glob('.db-replaced.*'))
        self.assertEqual(len(archives), 1)
        self.assertEqual(family(archives[0]), displaced)
        self.assertFalse(self.txn.exists())
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.stage.exists())
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '1.0.0')
        self.sh('! pending_transaction_present && db_backup_valid "$Z"')

    def test_live_wal_upgrade_not_seen_in_main_header_blocks_manual_rollback(self):
        saved = self.database(3)
        self.snapshot(saved)
        live = self.database(3, 9)
        put(self.home, live)
        (self.nxt / '.schema').write_text('99\n')  # advisory only
        self.sh('cmd_rollback', rc=2, cli=shutil.which('sqlite3') or '')
        self.assert_rollback_not_started(live)
        self.assertEqual(family(self.nxt), saved)

    def test_backup_wal_blocks_keep_db_and_explicit_restore_preserves_wal(self):
        saved = self.database(2, 4)
        self.snapshot(saved)
        new = self.database(2)
        put(self.home, new)
        self.sh('cmd_rollback', rc=2)
        self.assert_rollback_not_started(new)
        self.sh('cmd_rollback --with-db')
        self.checked_restore(saved, new)

    def test_missing_backup_and_no_db_snapshot_are_not_versions(self):
        new = self.database()
        put(self.home, new)
        self.sh('cmd_rollback', rc=2)
        self.sh('cmd_rollback --with-db', rc=1)
        self.assert_rollback_not_started(new)
        self.snapshot({})
        put(self.home, new)
        self.sh('cmd_rollback', rc=2)
        self.assert_rollback_not_started(new)
        self.sh('cmd_rollback --with-db')
        self.checked_restore({}, new)

    def test_no_cli_exact_checkpointed_image_only(self):
        self.snapshot(self.database())
        self.sh('db_rollback_safe "$Z" "$PREV"')
        with sqlite3.connect(self.home / NAMES[0]) as db:
            db.execute('INSERT INTO fixture VALUES(7)')
        changed = family(self.home)
        self.sh('cmd_rollback', rc=2)
        self.assert_rollback_not_started(changed)
        saved = family(self.nxt)
        put(self.home, saved)
        self.sh('cmd_rollback')
        self.checked_keep(saved)

    @unittest.skipUnless(shutil.which('sqlite3'), 'native read-only SQLite CLI not installed')
    def test_cli_reads_both_checkpointed_images_not_schema_sidecar(self):
        cli = shutil.which('sqlite3')
        self.snapshot(self.database())
        (self.nxt / '.schema').write_text('9999\n')
        for live in (self.database(4), {NAMES[0]: b'not a SQLite DB'}):
            put(self.home, live)
            self.sh('cmd_rollback', rc=2, cli=cli)
            self.assert_rollback_not_started(live)
        compatible = self.database(2)
        put(self.home, compatible)
        self.sh('cmd_rollback', cli=cli)
        self.checked_keep(compatible)

    def test_with_db_checks_quiescence_before_intent_and_again_before_restore(self):
        saved, live = self.database(2, 3), self.database(7, 8)
        self.snapshot(saved)
        put(self.home, live)
        for fault in ('rm "$PROC/1/stat"', 'fixture_writer "$DBF-wal"'):
            with self.subTest(fault=fault):
                self.sh(f'{fault} || exit 92\ncmd_rollback --with-db', rc=1)
                self.assert_rollback_not_started(live)
                self.assertEqual(family(self.nxt), saved)

        # Publish the real intent, then expose a writer before the second check.
        self.sh(r'''
            mv() {
              local dst; command mv "$@" || return 1; for dst do :; done
              if [ "$dst" = "$PENDDB" ]; then fixture_writer "$DBF-wal" || exit 92; fi
            }
            cmd_rollback --with-db
        ''', rc=1)
        self.assertTrue(self.pending.read_text().startswith('db2 intent stage '))
        self.assertTrue(self.stage.is_dir())
        self.assertFalse(self.txn.exists())
        self.assertFalse(list(self.home.glob('.db-replaced.*')))
        self.assertEqual(family(self.home), live)
        self.assertEqual(family(self.nxt), saved)
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')

        # New process table, same on-disk transaction. A quiescent supervisor
        # can now consume it exactly once, archiving all of the displaced family.
        self.sh('supervisor_offline_take 1 || exit 92\nfinish_pending_transaction && lock_drop core',
                processes='supervisor')
        self.checked_restore(saved, live)

    def test_recheck_keep_guard_after_writers_stop(self):
        self.snapshot(self.database())
        self.stage_core()
        self.sh('db_rollback_safe "$Z" "$PREV" && atomic_record "$STAGE/core/.db-keep-for" "$Z" && atomic_record "$PENDF" "$STAGE/core"')
        live = self.database(3, 8)
        put(self.home, live)
        self.sh('finish_pending_transaction', rc=1)
        self.assertEqual(family(self.home), live)
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')

    def prior_snapshot(self):
        # Seed a genuine older verified DBB, not a sentinel filename.
        saved = self.database(1)
        put(self.home, saved)
        self.sh('backup_db_for "$A" && mv "$DBB.next" "$DBB"')
        return saved

    def test_readiness_this_launch_not_historical_reuses_prelaunch_snapshot(self):
        a = self.prior_snapshot()
        requested, live = self.database(2, 3), self.database(7)
        self.snapshot(requested)
        put(self.home, live)
        self.sh('mkdir "$HEALTHD" && touch "$HEALTHD/$Z" && backup_db_for "$Z"')
        for why, fault, http in (
            ('an owned listener without HTTP readiness', ':', 503),
            ('socket listed but not owned by the candidate', 'rm "$PROC/$GW/fd/7"', 200),
            ('same PID, new birth tick', 'fixture_process "$GW" 28 "$$" "$$" agent2api-server', 200),
        ):
            with self.subTest(why=why):
                self.sh(f'{fault} || exit 92\nsnapshot_good "$Z" "$GWREF"', rc=1, processes='gateway', http=http)
                self.assertEqual(family(self.b), a)
                self.assertEqual(family(self.nxt), requested)
                self.assertEqual(family(self.home), live)
        self.sh('snapshot_good "$Z" "$GWREF"', processes='gateway', http=200)
        self.assertEqual(family(self.b), requested)
        self.assertFalse(self.nxt.exists())
        self.sh('backup_db_for "$Z"')  # another launch must reuse the same prelaunch bytes
        self.sh('snapshot_good "$Z" "$GWREF"', processes='gateway', http=200)
        self.assertEqual(family(self.b), requested)
        self.assertEqual(family(self.home), live)

    def test_lost_readiness_after_good_copy_cannot_retire_prior_db(self):
        prior = self.prior_snapshot()
        saved, live = self.database(2, 3), self.database(8)
        self.snapshot(saved)
        put(self.home, live)
        # The first real health check gets 200; all later HTTP requests get 503.
        # GOOD can be saved, but that is not a receipt to retire a DB snapshot.
        self.sh('echo 200 > "$PROC/http-once" || exit 92\nsnapshot_good "$Z" "$GWREF"', processes='gateway')
        self.assertEqual((self.core / 'good/.core-sha256').read_bytes(), (self.active / '.core-sha256').read_bytes())
        self.assertTrue((self.core / 'healthy' / self.z).is_file())
        self.assertEqual(family(self.b), prior)
        self.assertEqual(family(self.nxt), saved)
        self.assertEqual(family(self.home), live)
        self.sh('snapshot_good "$Z" "$GWREF"', processes='gateway', http=200)
        self.assertEqual(family(self.b), saved)
        self.assertFalse(self.nxt.exists())
        self.assertEqual(family(self.home), live)

    def test_interrupted_promotion_and_invalid_candidate_keep_verified_prior(self):
        saved = self.prior_snapshot()
        requested = self.database(2)
        self.snapshot(requested)
        self.sh('mv() { if [ "$1" = "$DBB.next" ] && [ "$2" = "$DBB" ]; then return 1; fi; command mv "$@"; }; db_finish_ready "$Z"', rc=1)
        self.assertTrue((self.core / 'db-backup.old').exists())
        self.sh('backup_db_for "$Z"')  # no readiness yet after restart
        self.assertEqual(family(self.b), saved)
        data = self.nxt / NAMES[0]
        data.write_bytes(b'incomplete')
        self.sh('backup_db_for "$Z"', rc=1)
        self.sh('db_finish_ready "$Z"', rc=1)
        self.assertEqual(family(self.b), saved)
        data.write_bytes(requested[NAMES[0]])
        self.sh('db_finish_ready "$Z"')
        self.assertEqual(family(self.b), requested)
        self.assertFalse((self.core / 'db-backup.old').exists())

    def test_prepublication_copy_failure_does_not_touch_previous_snapshot(self):
        saved = self.prior_snapshot()
        self.sh('cp() { return 1; }; backup_db_for "$Z"', rc=1)
        self.assertFalse(self.nxt.exists())
        self.assertEqual(family(self.b), saved)
        self.sh('backup_db_for "$Z"')
        self.assertFalse((self.core / 'db-backup.tmp').exists())
        self.assertEqual(family(self.b), saved)

    def test_legacy_snapshot_uses_verified_bytes_not_its_stale_schema_field(self):
        saved, live = self.database(3), self.database(3, 8)
        self.snapshot(saved)
        self.nxt.rename(self.b)
        (self.b / '.base').unlink()
        (self.b / '.image').unlink()
        (self.b / '.schema').write_text('100\n')  # v1 single-main-header metadata
        put(self.home, live)
        self.sh('db_backup_valid "$Z" && db_backup_recent "$Z" && ! db_rollback_safe "$Z" "$PREV"')
        self.sh('cmd_rollback --with-db')
        self.checked_restore(saved, live)

    def test_backup_damage_during_core_switch_is_not_authority_to_delete_wal(self):
        saved, live = self.database(2, 3), self.database(4, 6)
        self.snapshot(saved)
        put(self.home, live)
        self.queue()
        self.sh('mv() { command mv "$@" || return 1; if [ "$2" = "$ACTIVE" ]; then '
                'mv_without_fault="$DBB.next/agent2api.db-wal"; command mv "$mv_without_fault" "$FIX/incomplete-wal"; fi; }; '
                'finish_pending_transaction', rc=1)
        self.assertEqual(family(self.home), live)
        self.assertEqual(family(self.txn), live)
        self.assertTrue(self.pending.read_text().startswith('db2 intent'))
        (self.p / 'incomplete-wal').rename(self.nxt / NAMES[1])
        self.sh('finish_pending_transaction')
        self.checked_restore(saved, live)

    def test_orphan_marker_before_publication_is_adopted(self):
        saved, new = self.database(), self.database(6)
        self.snapshot(saved)
        put(self.home, new)
        self.stage_core()
        self.sh('atomic_record "$STAGE/core/.db-restore-for" "$Z" && pending_transaction_present && ! clear_staging_area && finish_pending_transaction')
        self.checked_restore(saved, new)

    def test_ambiguous_or_already_switched_legacy_orphan_is_not_replayed(self):
        self.snapshot(self.database())
        self.stage_core()
        self.sh('atomic_record "$STAGE/core/.db-restore-for" "$Z" && cp -a "$STAGE/core" "$CORED/.rollback-core-77"')
        self.sh('finish_pending_transaction', rc=1)
        shutil.rmtree(self.core / '.rollback-core-77')
        self.sh('install_core_dir "$PREV" "$ACTIVE"')
        new = self.database(4)
        put(self.home, new)
        self.sh('finish_pending_transaction', rc=1)
        self.assertTrue((self.stage / '.db-restore-for').is_file())
        self.assertFalse(self.pending.exists())
        self.assertEqual(family(self.home), new)

    def test_legacy_pending_db_only_requires_matching_valid_snapshot(self):
        saved = self.database(3)
        self.snapshot(saved)
        self.stage_core()
        self.sh('atomic_record "$STAGE/core/.db-restore-for" "$Z" && atomic_record "$PENDDB" "$Z"')
        put(self.nxt, self.database(9))
        self.sh('finish_pending_transaction', rc=1)
        self.assertEqual(self.pending.read_text().strip(), self.z)
        put(self.nxt, saved)
        self.sh('finish_pending_transaction')
        self.checked_restore(saved, saved)

    def test_restore_peak_and_unpublished_work_reclaimed_before_space_check(self):
        saved, new = self.database(1, 2), self.database(7)
        self.snapshot(saved)
        put(self.home, new)
        self.queue()
        k = lambda members: [(len(v)+1023)//1024 for v in members.values()]
        # No return slot: include an immutable second copy of the incoming image.
        required = MARGIN + 2 * sum(k(saved)) + sum(k(new)) + max(k(saved))
        self.sh('finish_pending_transaction', rc=1, space=required-1)
        self.assertFalse(self.txn.exists())
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')
        self.sh('cp() { command cp "$@" || return 1; return 1; }; finish_pending_transaction', rc=1, space=required)
        scratch = self.home / '.db-restore-stage'
        self.assertTrue((scratch / NAMES[0]).is_file())
        self.assertFalse(self.txn.exists())
        self.sh('finish_pending_transaction', space=required)
        self.checked_restore(saved, new)
        self.assertFalse(scratch.exists())

    def test_resume_partial_switch_no_duplicate_archives_or_temp_space_charge(self):
        saved, new = self.database(2, 3), self.database(5, 6)
        self.snapshot(saved)
        put(self.home, new)
        self.queue()
        self.sh('mv() { if [ "$3" = "$DBF-wal" ]; then return 1; fi; command mv "$@"; }; finish_pending_transaction', rc=1)
        self.assertEqual((self.home / NAMES[0]).read_bytes(), saved[NAMES[0]])
        self.assertEqual((self.home / NAMES[1]).read_bytes(), new[NAMES[1]])
        self.assertTrue((self.txn / '.switch.tmp').exists())
        # Staged old + switched main are already allocated; only remaining temp(s)
        # and uninstalled members should be charged, not the full images twice.
        missing = [(len(v)+1023)//1024 for n, v in saved.items() if (self.home / n).read_bytes() != v]
        remaining = MARGIN + sum(missing) + max(missing)
        self.sh('finish_pending_transaction', rc=1, space=remaining-1)
        self.sh('finish_pending_transaction', space=remaining)
        self.checked_restore(saved, new)

    def test_torn_before_image_or_disappeared_backup_member_cannot_authorize_delete(self):
        saved, new = self.database(1, 3), self.database(7)
        self.snapshot(saved)
        put(self.home, new)
        self.queue()
        self.sh('apply_pending_source() { return 1; }; finish_pending_transaction', rc=1)
        before = self.txn / NAMES[0]
        before.write_bytes(b'short copy')
        self.sh('finish_pending_transaction', rc=1)
        before.write_bytes(new[NAMES[0]])
        (self.nxt / NAMES[1]).unlink()
        (self.nxt / ('.sha.' + NAMES[1])).unlink()
        self.sh('finish_pending_transaction', rc=1)
        self.assertEqual(family(self.home), new)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')

    def test_restarted_supervisor_cannot_erase_unconfirmed_writes(self):
        saved, live = self.database(3), self.database(3, 9)
        self.snapshot(saved)
        self.sh('guard_first_launch "$Z" && [ "$_new_guard" = "$Z" ]')
        put(self.home, live)
        # A different shell cannot clear a guard inherited after a crash.
        self.sh('guard_first_launch "$Z" && [ -z "$_new_guard" ] && '
                'release_failed_launch "$Z" 2 143 && launch_unverified "$Z" && ! core_was_healthy "$Z"')
        self.sh('auto_rollback fixture', rc=1, processes='supervisor')
        self.assert_rollback_not_started(live)
        self.sh('mark_core_healthy "$Z" && core_was_healthy "$Z" && ! db_exists "$HEALTHD/.unverified-$Z"')
        self.sh('auto_rollback fixture', rc=1, processes='supervisor')
        self.assert_rollback_not_started(live)

    def test_proven_failure_can_release_only_its_own_guard(self):
        saved, live = self.database(3), self.database(9)
        self.snapshot(saved)
        put(self.home, live)
        self.sh('guard_first_launch "$Z" && release_failed_launch "$Z" 1 23 && ! launch_unverified "$Z" && '
                'guard_first_launch "$Z" && release_failed_launch "$A" 2 143 && launch_unverified "$Z" && '
                'release_failed_launch "$Z" 2 143 && ! launch_unverified "$Z" && auto_rollback fixture',
                processes='supervisor')
        self.checked_restore(saved, live)
        self.assertEqual((self.core / 'blocked').read_text().strip(), '2.0.0')

    def test_failed_restore_budget_allows_retry_without_premature_block(self):
        saved, live = self.database(3), self.database(9)
        self.snapshot(saved)
        put(self.home, live)
        self.sh('SPACE=10; ! auto_rollback fixture && ! db_exists "$BLOCKF" && ! db_exists "$PENDDB" && '
                '! db_exists "$CORED/.rollback-core-$$" && SPACE=9000000 && auto_rollback retry', processes='supervisor')
        self.checked_restore(saved, live)

    def test_published_intent_survives_failed_barrier_and_replays_block(self):
        saved, live = self.database(3), self.database(9)
        self.snapshot(saved)
        put(self.home, live)
        self.sh('db_barrier() { [ ! -f "$PENDDB" ]; }; auto_rollback fixture', rc=1, processes='supervisor')
        self.assertTrue(self.pending.read_text().startswith('db2 intent auto-'))
        self.assertEqual(len(list(self.core.glob('.rollback-core-*'))), 1)
        self.assertEqual(family(self.home), live)
        self.sh('finish_pending_transaction')
        self.checked_restore(saved, live)
        self.assertEqual((self.core / 'blocked').read_text().strip(), '2.0.0')

    def test_ui_repair_prefers_verified_current_generation_to_older_binary(self):
        shutil.copytree(self.active, self.core / 'good', dirs_exist_ok=True)
        (self.active / 'ui/index.html').write_text('bad')
        self.sh('core_active_recover && core_dir_valid "$ACTIVE" "$Z" && core_dir_valid "$ACTIVE.old" "$A"')
        self.assertEqual((self.active / 'ui/index.html').read_text(), 'ui 2')
        self.assertEqual(len(list(self.core.glob('active.invalid.*'))), 1)

    def test_auto_failure_uses_candidate_and_keeps_previous_until_return_ready(self):
        oldest = self.prior_snapshot()
        saved, new = self.database(3), self.database(8)
        self.snapshot(saved)
        put(self.home, new)
        # A clean-looking table is not an admission receipt. Conversely an
        # admitted supervisor still cannot restore while another process writes.
        self.sh('auto_rollback fixture', rc=1)
        self.assert_rollback_not_started(new)
        self.sh('fixture_writer "$DBF" || exit 92\nauto_rollback fixture', rc=1, processes='supervisor')
        self.assert_rollback_not_started(new)
        self.assertEqual(family(self.b), oldest)
        self.assertEqual(family(self.nxt), saved)
        self.sh('auto_rollback fixture', processes='supervisor')
        self.checked_restore(saved, new)
        self.sh('backup_db_for "$A"')  # restart, no HTTP readiness for returning A
        self.assertEqual(family(self.b), oldest)
        self.assertEqual(family(self.nxt), saved)
        self.sh('snapshot_good "$A" "$GWREF"', processes='gateway', http=200)
        self.assertEqual(family(self.b), oldest)
        self.assertFalse(self.nxt.exists())

    def test_no_old_slot_does_not_invent_predecessor_schema(self):
        saved, new = self.database(), self.database(8)
        self.snapshot(saved)  # no DBB for returning A
        put(self.home, new)
        self.sh('auto_rollback fixture', processes='supervisor')
        self.checked_restore(saved, new)
        self.sh('backup_db_for "$A"')
        self.assertEqual((self.b / '.for').read_text().strip(), self.z)
        self.assertEqual(family(self.b), saved)
        self.assertEqual((self.nxt / '.base').read_text().strip(), 'unknown')
        self.sh('backup_db_for "$A" && ! db_rollback_safe "$A" "$PREV"')
        self.assertEqual(family(self.b), saved)
        self.sh('snapshot_good "$A" "$GWREF"', processes='gateway', http=200)
        self.assertEqual((self.b / '.for').read_text().strip(), self.a)
        self.assertFalse(self.nxt.exists())

    def test_resume_keep_after_core_rename_still_checks_effective_db(self):
        saved = self.database()
        self.snapshot(saved)
        self.stage_core()
        self.sh('atomic_record "$STAGE/core/.db-keep-for" "$Z" && atomic_record "$PENDF" "$STAGE/core" && apply_pending')
        put(self.home, self.database(3, 8))
        self.sh('finish_pending_transaction', rc=1)
        self.assertTrue((self.run / 'pending-core').is_file())
        put(self.home, saved)
        self.sh('finish_pending_transaction && ! pending_transaction_present')

    def test_core_copy_consuming_space_blocks_first_db_write_then_resumes(self):
        saved, new = self.database(2, 4), self.database(9)
        self.snapshot(saved)
        put(self.home, new)
        self.queue()
        # A fake capacity change at the real active rename, not a mocked restore.
        self.sh('free_kb() { if [ -e "$FIX/after-core" ]; then echo 10; else echo 9000000; fi; }; '
                'mv() { command mv "$@" || return 1; if [ "$2" = "$ACTIVE" ]; then touch "$FIX/after-core"; fi; }; '
                'finish_pending_transaction', rc=1)
        self.assertTrue((self.p / 'after-core').is_file())
        self.assertEqual(family(self.home), new)
        self.assertEqual(family(self.txn), new)
        self.assertTrue(self.pending.read_text().startswith('db2 intent'))
        self.sh('finish_pending_transaction')
        self.checked_restore(saved, new)

    def test_no_db_restore_resumes_from_absent_main_and_existing_sidecars(self):
        self.snapshot({})
        new = self.database(2, 8)
        put(self.home, new)
        self.queue()
        self.sh('rm() { if [ "$2" = "$DBF-wal" ]; then return 1; fi; command rm "$@"; }; finish_pending_transaction', rc=1)
        self.assertFalse((self.home / NAMES[0]).exists())
        self.assertTrue((self.home / NAMES[1]).is_file())
        self.sh('finish_pending_transaction')
        self.checked_restore({}, new)

    def test_valid_but_unexpected_core_is_not_an_authorized_transaction_source(self):
        self.snapshot(self.database())
        self.sh('atomic_record "$PENDF" "$PREV"')  # sealed and local, but not a staging slot
        self.sh('finish_pending_transaction', rc=1)
        self.assertEqual((self.run / 'pending-core').read_text().strip(), str(self.core / 'previous'))
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')

    def test_interruption_before_journal_publication_changes_neither_core_nor_db(self):
        saved, new = self.database(), self.database(8)
        self.snapshot(saved)
        put(self.home, new)
        blocked = self.core / 'blocked'
        blocked.write_text('9.1.1\n')
        self.sh('mv() { if [ "$3" = "$PENDDB" ]; then return 1; fi; command mv "$@"; }; cmd_rollback --with-db', rc=1)
        self.assertEqual(blocked.read_text(), '9.1.1\n')
        self.assertFalse(self.pending.exists())
        self.assertTrue((self.run / 'pending-db.new').read_text().startswith('db2 intent stage '))
        self.assertFalse(self.txn.exists())
        self.assertEqual((self.active / 'VERSION').read_text().strip(), '2.0.0')
        self.assertEqual(family(self.nxt), saved)
        self.assertEqual(family(self.home), new)
        self.sh('! pending_transaction_present && cmd_rollback --with-db')
        self.checked_restore(saved, new)
        self.assertEqual(blocked.read_text(), '2.0.0\n')

    def test_keep_publication_failure_preserves_block_then_replays_committed_intent(self):
        blocked = self.core / 'blocked'
        blocked.write_text('9.1.1\n')
        self.sh('mv() { if [ "$3" = "$PENDF" ]; then return 1; fi; command mv "$@"; }; cmd_rollback', rc=1)
        self.assertEqual(blocked.read_text(), '9.1.1\n')
        self.sh('db_barrier() { [ ! -f "$PENDF" ]; }; cmd_rollback', rc=1)
        self.assertTrue((self.run / 'pending-core').is_file())
        self.assertEqual(blocked.read_text(), '9.1.1\n')
        self.sh('finish_pending_transaction && finish_pending_transaction')
        self.checked_keep({})
        self.assertEqual(blocked.read_text(), '2.0.0\n')

    def test_done_after_flag_cleanup_resumes_cleanup_not_restore(self):
        saved, displaced = self.database(3), self.database(6)
        self.snapshot(saved)
        put(self.home, displaced)
        self.queue()
        self.sh('rm() { if [ "$2" = "$PENDDB" ]; then return 1; fi; command rm "$@"; }; finish_pending_transaction', rc=1)
        self.assertTrue(self.pending.read_text().startswith('db2 done '))
        self.assertFalse(self.stage.exists())
        self.assertFalse(self.txn.exists())
        archived = next(self.home.glob('.db-replaced.*'))
        later = self.database(8)
        put(self.home, later)
        put(archived, self.database(9))
        self.sh('finish_pending_transaction', rc=1)  # DONE is not a waiver of archive integrity
        put(archived, displaced)
        self.sh('finish_pending_transaction && finish_pending_transaction')
        self.checked_restore(later, displaced)  # no replay over newer data


if __name__ == '__main__':
    unittest.main()
