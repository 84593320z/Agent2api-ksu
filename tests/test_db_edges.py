"""DB transition edges in the combined controller. Each call is a new Linux sh.

Only fixture roots, inert text core trees, and synthetic families are used. The
one checkpointed SQLite image is serialized from memory. No dispatcher, system
SQLite, live process probes, global sync, gateway, installation or network.
"""
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

from fixture_shell import fixture_shell

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'module'
SOURCE = (MOD / 'agent2api-ctl').read_text()
DEFS = SOURCE[SOURCE.index('\nmkd() {'):SOURCE.rindex('\ncase "$1" in')]
ENV = '''
DATA=$F/data; CORED=$DATA/core; RUND=$DATA/run; HOMED=$DATA/home; DBF=$HOMED/agent2api.db
ACTIVE=$CORED/active; GOOD=$CORED/good; PREV=$CORED/previous; STAGE=$CORED/.staging
DBB=$CORED/db-backup; PENDF=$RUND/pending-core; PENDDB=$RUND/pending-db
SUPLOG=$F/log; TMPD=$F/tmp; BUNDLED=$F/B; HEALTHD=$CORED/healthy; A2A_DB_BACKUP_MAX_MB=16
'''
API = r'''
set -e; umask 077
forbidden() { echo "unexpected $*" >&2; exit 96; }
kill() { forbidden signal; }; launch_gateway() { forbidden gateway; }; http_get() { forbidden net; }
db_sqlite() { return 1; }; free_kb() { echo 9000000; }; db_barrier() { :; }
now() { echo 1700000000; }; ts() { echo fixture; }
for v in A B C D; do
  if [ ! -d "$F/$v" ]; then
    mkdir -p "$F/$v/ui"; echo "fixture: $v" > "$F/$v/agent2api-server"; chmod 0700 "$F/$v/agent2api-server"
    echo "ui $v" > "$F/$v/ui/index.html"; echo "$v" > "$F/$v/VERSION"; core_dir_seal "$F/$v"
  fi
done
a=$(db_hash "$F/A/agent2api-server"); b=$(db_hash "$F/B/agent2api-server"); c=$(db_hash "$F/C/agent2api-server"); d=$(db_hash "$F/D/agent2api-server")
stage() { mkdir "$STAGE"; cp -R "$F/$1" "$STAGE/core"; }
modern() { cp "$F/input" "$DBF"; backup_db_for "$c"; }
legacy() { modern; rm "$DBB.next/.base" "$DBB.next/.image"; echo 99 > "$DBB.next/.schema"; }
keep() { atomic_record "$STAGE/core/.db-keep-for" "$c"; atomic_record "$PENDF" "$STAGE/core"; }
three_slots() {
  for v in A B C; do
    case $v in A) s=$DBB.old; tag=$a;; B) s=$DBB; tag=$b;; C) s=$DBB.next; tag=$c;; esac
    printf 'before-%s' "$v" > "$DBF"; mkdir "$DBB.tmp"; db_copy_family "$DBB.tmp" "$tag" unknown; mv "$DBB.tmp" "$s"
  done
}
'''


class DBEdges(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='.db-edges-', dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.f = Path(tmp.name)
        for d in ('data/core', 'data/run', 'data/home', 'tmp'):
            (self.f / d).mkdir(parents=True)
        con = sqlite3.connect(':memory:')
        try:
            con.execute('CREATE TABLE fixture(x)')
            con.execute('PRAGMA user_version=3')
            (self.f / 'input').write_bytes(con.serialize())
        finally:
            con.close()
        self.lib = self.f / 'functions.sh'
        self.lib.write_text(ENV + DEFS + '\n' + API)
        # Realistic failed C: its *immediate* predecessor is B, not PREV=A.
        self.sh('cp -R "$F/A" "$PREV"; cp -R "$F/B" "$GOOD"; cp -R "$GOOD" "$ACTIVE.old"; cp -R "$F/C" "$ACTIVE"')

    def sh(self, body, status=0):
        env = dict(PATH=os.defpath, LC_ALL='C', F=str(self.f), MODDIR=str(MOD), LIBRARY=str(self.lib),
                   HOME=str(self.f), TMPDIR=str(self.f / 'tmp'))
        p = subprocess.run([*fixture_shell(env), '-c', '. "$LIBRARY" || exit 97\n' + body], cwd=self.f,
                           capture_output=True, text=True, env=env, timeout=60)
        log = self.f / 'log'
        self.assertEqual(p.returncode, status, f'{body}\n{p.stdout}{p.stderr}\n{log.read_text() if log.exists() else ""}')

    def test_legacy_c_to_a_rejected_for_fresh_marker_and_unattested_db2(self):
        self.sh('legacy; stage A; printf displaced > "$DBF"; ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]')
        self.sh('atomic_record "$STAGE/core/.db-restore-for" "$c"; ! finish_pending_transaction || exit 81; '
                '[ -f "$STAGE/core/.db-restore-for" ]; [ ! -e "$PENDDB" ]; [ ! -e "$HOMED/.db-restore" ]')
        self.sh('tree=$(db_text "$STAGE/core/.core-sha256"); image=$(db_image_id "$DBB.next" "$c"); '
                'record="db2 intent stage $c $tree $image 1-2-0 -"; atomic_record "$PENDDB" "$record"; '
                '! finish_pending_transaction || exit 81; [ "$(db_text "$PENDDB")" = "$record" ]; '
                '[ "$(cat "$DBF")" = displaced ]; core_dir_valid "$ACTIVE" "$c"')

    def test_v1_old_and_prev_must_agree_with_the_healthy_generation_chain(self):
        self.sh('legacy; stage A; mv "$ACTIVE.old" "$F/saved-b"; cp -R "$F/A" "$ACTIVE.old"; '
                '! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]; '
                'mv "$GOOD" "$F/saved-good"; cp -R "$ACTIVE" "$GOOD"; '
                'db_begin_restore "$c" "$STAGE/core"; grep -q " pre1$" "$PENDDB"')

    def test_correct_v1_pair_survives_lost_predecessor_after_core_switch(self):
        self.sh('legacy; stage B; printf displaced > "$DBF"; db_begin_restore "$c" "$STAGE/core"; '
                'grep -q " pre1$" "$PENDDB"; restore_db() { return 1; }; ! finish_pending_transaction || exit 81; '
                'core_dir_valid "$ACTIVE.old" "$c"; core_dir_valid "$ACTIVE" "$b"; [ "$(cat "$DBF")" = displaced ]')
        self.sh('finish_pending_transaction; cmp "$DBF" "$F/input"; ! pending_transaction_present; db_backup_valid "$b"')

    def test_v1_keep_copy_failure_loses_active_old_but_not_approval(self):
        self.sh('legacy; stage B; keep; db_barrier() { if [ -f "$STAGE/core/.db-keep-approved" ]; then touch "$F/approved"; fi; }; '
                'cp() { if [ "$2" = "$STAGE/core/agent2api-server" ]; then [ -f "$F/approved" ] || exit 96; return 1; fi; command cp "$@"; }; '
                '! apply_pending || exit 81; [ ! -e "$ACTIVE.old" ]; [ -s "$STAGE/core/.db-keep-approved" ]; core_dir_valid "$ACTIVE" "$c"')
        self.sh('printf wal > "$DBF-wal"; ! finish_pending_transaction || exit 81; [ -f "$PENDF" ]; rm "$DBF-wal"; '
                'finish_pending_transaction; cmp "$DBF" "$F/input"; core_dir_valid "$ACTIVE" "$b"')

    def test_v1_keep_after_active_to_old_requires_same_approved_tree_and_image(self):
        self.sh('legacy; stage B; keep; mv() { command mv "$@" || return 1; '
                'if [ "$1" = "$ACTIVE" ] && [ "$2" = "$ACTIVE.old" ]; then exit 71; fi; }; finish_pending_transaction', 71)
        self.sh('[ ! -e "$ACTIVE" ]; core_dir_valid "$ACTIVE.old" "$c"; p=$STAGE/core; '
                'cp -R "$p" "$F/orig"; rm "$p/.core-sha256"; echo different > "$p/ui/index.html"; core_dir_seal "$p"; '
                '! finish_pending_transaction || exit 81; [ ! -e "$ACTIVE" ]; mv "$p" "$F/changed"; mv "$F/orig" "$p"; '
                'cp "$DBB.next/agent2api.db" "$F/saved"; printf x >> "$DBB.next/agent2api.db"; '
                'db_hash "$DBB.next/agent2api.db" > "$DBB.next/.sha.agent2api.db"; ! finish_pending_transaction || exit 81; '
                'cp "$F/saved" "$DBB.next/agent2api.db"; db_hash "$DBB.next/agent2api.db" > "$DBB.next/.sha.agent2api.db"; '
                'finish_pending_transaction; core_dir_valid "$ACTIVE" "$b"; cmp "$DBF" "$F/input"')

    def test_no_retroactive_v1_approval_after_unwitnessed_rename(self):
        self.sh('legacy; stage A; keep; install_core_dir "$STAGE/core" "$ACTIVE"; '
                '! finish_pending_transaction || exit 81; [ ! -e "$STAGE/core/.db-keep-approved" ]; [ -f "$PENDF" ]; cmp "$DBF" "$F/input"')

    def full_slots(self, stop):
        self.sh('three_slots; mv "$ACTIVE" "$F/outgoing"; cp -R "$F/A" "$ACTIVE"; '
                'mv() { command mv "$@" || return 1; if ' + stop + '; then exit 72; fi; }; db_finish_ready "$a"', 72)
        self.sh('backup_db_for "$a"; for tag in "$a" "$b" "$c"; do db_backup_valid "$tag"; done; '
                'db_finish_ready "$a"; [ "$(cat "$DBB/agent2api.db")" = before-A ]; '
                '[ ! -e "$DBB.hold" ]; [ ! -e "$DBB.old" ]; [ ! -e "$DBB.next" ]; '
                'backup_db_for "$d"; db_backup_valid "$d"; db_backup_valid "$a"')

    def test_full_three_slots_crash_before_promoting_old_a(self):
        self.full_slots('[ "$2" = "$DBB.hold" ]')

    def test_full_three_slots_crash_after_promoting_old_a(self):
        self.full_slots('[ "$1" = "$DBB.old" ] && [ "$2" = "$DBB" ]')

    def test_ambiguous_sibling_generations_and_unknown_contents_are_not_retired(self):
        self.sh('three_slots; cp -R "$DBB.old" "$F/saved-a"; mv "$DBB.next" "$F/saved-c"; cp -R "$DBB" "$DBB.next"; '
                'mv "$ACTIVE" "$F/outgoing"; cp -R "$F/A" "$ACTIVE"; ! db_finish_ready "$a" || exit 81; '
                '[ "$(cat "$DBB/agent2api.db")" = before-B ]; [ "$(cat "$DBB.next/agent2api.db")" = before-B ]; '
                'mv "$DBB.next" "$F/duplicate"; mv "$F/saved-c" "$DBB.next"; touch "$DBB.next/manual-note"; '
                '! db_finish_ready "$a" || exit 81; [ -f "$DBB.next/manual-note" ]; [ ! -e "$DBB.hold" ]')

    def test_cap_counts_incoming_wal_even_on_prepared_stage_restart(self):
        self.sh('cp "$F/input" "$DBF"; dd if=/dev/zero of="$DBF-wal" bs=1024 count=1024 2>/dev/null; '
                'backup_db_for "$c"; rm "$DBF-wal"; printf small > "$DBF"; stage B; '
                'A2A_DB_BACKUP_MAX_MB=1; ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]; '
                'A2A_DB_BACKUP_MAX_MB=2; db_begin_restore "$c" "$STAGE/core"; '
                'mv() { if [ "$1" = "$HOMED/.db-restore-stage" ]; then exit 73; fi; command mv "$@"; }; finish_pending_transaction', 1)
        self.sh('old=$HOMED/.db-restore-stage; [ -s "$old/.image" ]; stat -c %i "$old/agent2api.db" > "$F/inode"; '
                'A2A_DB_BACKUP_MAX_MB=1; ! finish_pending_transaction || exit 81; core_dir_valid "$ACTIVE" "$c"; '
                '[ "$(cat "$DBF")" = small ]; [ "$(stat -c %i "$HOMED/.db-restore/agent2api.db")" = "$(cat "$F/inode")" ]; '
                'A2A_DB_BACKUP_MAX_MB=2; finish_pending_transaction; db_backup_valid "$b"; cmp "$DBF" "$F/input"; '
                '[ "$(stat -c %s "$DBF-wal")" = 1048576 ]')

    def test_shared_disk_peak_rejects_before_intent_and_tracks_actual_allocations(self):
        self.sh(r'''
        modern; stage B; size_kb=$(db_kb "$DBF")
        dd if=/dev/zero of="$DBF" bs=1024 count="$size_kb" 2>/dev/null
        # Current, incoming, largest install temp and missing return family.
        initial=$((204800+4*size_kb-1))
        free_kb() {
          avail=$initial
          [ ! -s "$HOMED/.db-restore/.image" ] || avail=$((avail-size_kb))
          [ ! -s "$DBB.old/.return-seed" ] || avail=$((avail-size_kb))
          echo "$avail"
        }
        ! db_restore_budget "$DBB.next" "$GOOD" || exit 81
        ! db_begin_restore "$c" "$STAGE/core" || exit 81
        [ ! -e "$PENDDB" ]; [ ! -e "$HOMED/.db-restore" ]; core_dir_valid "$ACTIVE" "$c"
        initial=$((initial+1)); db_begin_restore "$c" "$STAGE/core"
        initial=$((initial-1)); ! finish_pending_transaction || exit 81
        [ -s "$PENDDB" ]; [ ! -e "$HOMED/.db-restore" ]; core_dir_valid "$ACTIVE" "$c"
        initial=$((initial+1)); finish_pending_transaction
        cmp "$F/input" "$DBF"; db_backup_valid "$b"; ! pending_transaction_present
        ''')

    def test_existing_return_slot_requires_no_seed_budget(self):
        self.sh(r'''
        printf historical > "$DBF"; backup_db_for "$b"; mv "$DBB.next" "$DBB"
        modern; stage B; k=$(db_kb "$DBF"); printf replaced > "$DBF"
        space=$((204800+2*k)); free_kb() { [ "$1" = "$HOMED" ] && echo "$space"; }
        ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]
        space=$((space+1)); db_restore_budget "$DBB.next" "$GOOD"
        db_begin_restore "$c" "$STAGE/core"; finish_pending_transaction
        [ "$(cat "$DBB/agent2api.db")" = historical ]; cmp "$F/input" "$DBF"; ! pending_transaction_present
        ''')

    def test_sealed_return_scratch_not_charged_or_copied_twice(self):
        self.sh(r'''
        modern; stage B; size_kb=$(db_kb "$DBF"); printf displaced > "$DBF"
        db_begin_restore "$c" "$STAGE/core"
        # Pressure appeared after reserving the old family, before the seed.
        free_kb() { if [ -f "$HOMED/.db-restore/.image" ]; then echo $((204800+3*size_kb-1)); else echo 900000; fi; }
        ! finish_pending_transaction || exit 81
        [ -s "$HOMED/.db-restore/.image" ]; [ ! -e "$DBB.old" ]; [ ! -e "$DBB.return.tmp" ]
        free_kb() { echo $((204800+3*size_kb)); }
        mv() { if [ "$1" = "$DBB.return.tmp" ]; then return 1; fi; command mv "$@"; }
        ! finish_pending_transaction || exit 81; [ -s "$DBB.return.tmp/.image" ]
        stat -c %i "$DBB.return.tmp/agent2api.db" > "$F/seed-inode"
        ''')
        self.sh(r'''
        db_copy_family() { forbidden duplicate-copy; }
        free_kb() { echo $((204800+2*$(db_kb "$F/input"))); }
        finish_pending_transaction; seed=$(db_snapshot_for "$b")
        [ "$(stat -c %i "$seed/agent2api.db")" = "$(cat "$F/seed-inode")" ]
        cmp "$F/input" "$DBF"; ! pending_transaction_present
        ''')

    def test_seed_before_switch_separate_fs_pressure_and_exact_bytes(self):
        self.sh(r'''
        cp "$F/input" "$DBF"; echo wal > "$DBF-wal"; echo shm > "$DBF-shm"; backup_db_for "$c"
        rm "$DBF-wal" "$DBF-shm"; printf small > "$DBF"; stage B
        stat() {
          if [ "$2" = %d ]; then
            case $3 in "$CORED") echo "$fixture_device";; "$HOMED") echo 7;; *) return 1;; esac
          else command stat "$@"; fi
        }
        free_kb() { if [ "$1" = "$CORED" ]; then echo "$disk_core"; else echo "$disk_home"; fi; }
        k=$(db_kb "$F/input"); disk_home=$((204800+2*k+3)); disk_core=$((204800+k+2))
        fixture_device=unknown; ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]
        fixture_device=8; disk_core=$((disk_core-1)); ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]
        disk_core=$((disk_core+1)); disk_home=$((disk_home-1)); ! db_begin_restore "$c" "$STAGE/core" || exit 81; [ ! -e "$PENDDB" ]
        disk_home=$((disk_home+1)); db_begin_restore "$c" "$STAGE/core"
        disk_core=4; ! finish_pending_transaction || exit 81; core_dir_valid "$ACTIVE" "$c"
        [ "$(cat "$DBF")" = small ]; [ -f "$PENDDB" ]; [ ! -e "$HOMED/.db-restore" ]
        ''')
        self.sh('apply_pending_source() { return 1; }; ! finish_pending_transaction || exit 81; '
                'seed=$(db_snapshot_for "$b"); original=$(db_snapshot_for "$c"); '
                'for n in agent2api.db agent2api.db-wal agent2api.db-shm; do cmp "$seed/$n" "$original/$n"; '
                '[ "$(stat -c %i "$seed/$n")" != "$(stat -c %i "$original/$n")" ]; done; '
                '[ "$(db_text "$seed/.base")" = unknown ]; [ -s "$HOMED/.db-restore/.return-id" ]')
        self.sh('free_kb() { if [ "$1" = "$CORED" ]; then echo 4; else echo 900000; fi; }; '
                'finish_pending_transaction; backup_db_for "$b"; cmp "$DBF" "$F/input"; ! pending_transaction_present')

    def test_before_seal_interruption_reclaims_only_owned_unpublished_scratch(self):
        self.sh(r'''
        modern; stage B; printf displaced > "$DBF"; db_begin_restore "$c" "$STAGE/core"
        p=$HOMED/.db-restore-stage
        mv() {
          if [ "$1" = "$p/.image.tmp" ]; then
            [ "$(stat -c %s "$1")" = 65 ] && [ ! -e "$p/.image" ] || exit 95
            : > "$1"; return 1
          fi
          command mv "$@"
        }
        ! finish_pending_transaction || exit 81
        [ -f "$p/.image.tmp" ]; [ ! -s "$p/.image.tmp" ]; [ ! -e "$p/.image" ]; [ -s "$PENDDB" ]
        ''')
        self.sh(r'''
        p=$HOMED/.db-restore-stage; touch "$p/.operator-note"
        ! finish_pending_transaction || exit 81; [ -f "$p/.operator-note" ]; rm "$p/.operator-note"
        mv "$p/.image.tmp" "$F/partial"; ln -s "$F/input" "$p/.image.tmp"
        ! finish_pending_transaction || exit 81; [ -L "$p/.image.tmp" ]; rm "$p/.image.tmp"
        mv "$F/partial" "$p/.image.tmp"; cp "$p/.txn" "$F/claim"; echo 1-2-3 > "$p/.txn"
        ! finish_pending_transaction || exit 81; [ -f "$p/.image.tmp" ]; [ "$(cat "$DBF")" = displaced ]
        cp "$F/claim" "$p/.txn"; finish_pending_transaction; cmp "$DBF" "$F/input"
        set -- "$HOMED"/.db-replaced.*; [ "$#" = 1 ]; [ "$(cat "$1/agent2api.db")" = displaced ]
        [ ! -e "$1/.image.tmp" ]; [ ! -e "$p" ]; ! pending_transaction_present
        ''')

    def test_corrupt_published_before_seal_is_never_rebuilt(self):
        self.sh(r'''
        modern; stage B; printf displaced > "$DBF"; db_begin_restore "$c" "$STAGE/core"
        mv() { command mv "$@" || return 1; if [ "$2" = "$HOMED/.db-restore-stage/.image" ]; then : > "$2"; return 1; fi; }
        ! finish_pending_transaction || exit 81
        ''')
        self.sh(r'''
        p=$HOMED/.db-restore-stage; db_copy_family() { forbidden untrusted-reseed; }
        for attempt in 1 2; do
          ! finish_pending_transaction || exit 81; [ -f "$p/.image" ]; [ ! -s "$p/.image" ]
          [ -f "$PENDDB" ]; [ ! -e "$HOMED/.db-restore" ]; [ "$(cat "$p/agent2api.db")" = displaced ]
          [ "$(cat "$DBF")" = displaced ]; core_dir_valid "$ACTIVE" "$c"
        done
        ''')

    def test_copy_never_writes_directly_into_a_published_slot(self):
        self.sh(r'''
        cp "$F/input" "$DBF"
        for slot in "$DBB" "$DBB.old" "$DBB.next"; do
          mkdir "$slot"; ! db_copy_family "$slot" "$c" unknown || exit 81; rmdir "$slot"
        done
        ''')

    def test_interrupted_return_and_backup_seals_do_not_publish_partial_slots(self):
        self.sh(r'''
        cp "$F/input" "$DBF"
        mv() { if [ "$1" = "$DBB.tmp/.image.tmp" ]; then printf short > "$1"; return 1; fi; command mv "$@"; }
        ! backup_db_for "$c" || exit 81; [ ! -e "$DBB.next" ]; [ -f "$DBB.tmp/.image.tmp" ]
        ''')
        self.sh(r'''
        backup_db_for "$c"; printf displaced > "$DBF"; stage B; db_begin_restore "$c" "$STAGE/core"
        mv() { if [ "$1" = "$DBB.return.tmp/.image.tmp" ]; then : > "$1"; return 1; fi; command mv "$@"; }
        ! finish_pending_transaction || exit 81; [ -f "$DBB.return.tmp/.image.tmp" ]; [ ! -e "$DBB.old" ]
        core_dir_valid "$ACTIVE" "$c"; [ "$(cat "$DBF")" = displaced ]
        ''')
        self.sh('finish_pending_transaction; db_backup_valid "$b"; db_backup_valid "$c"; cmp "$DBF" "$F/input"; '
                '[ ! -e "$DBB.return.tmp" ]; ! pending_transaction_present')

    def test_interrupted_return_seed_ambiguous_stage_preserved_then_verified_resume(self):
        self.sh('modern; stage B; printf small > "$DBF"; db_begin_restore "$c" "$STAGE/core"; '
                'cp() { if [ "$3" = "$DBB.return.tmp/agent2api.db" ]; then printf partial > "$3"; return 1; fi; command cp "$@"; }; '
                '! finish_pending_transaction || exit 81; [ "$(cat "$DBB.return.tmp/agent2api.db")" = partial ]; '
                'touch "$DBB.return.tmp/operator-evidence"; ! finish_pending_transaction || exit 81; [ -f "$DBB.return.tmp/operator-evidence" ]; '
                'core_dir_valid "$ACTIVE" "$c"; [ "$(cat "$DBF")" = small ]')
        self.sh('rm "$DBB.return.tmp/operator-evidence"; finish_pending_transaction; ! pending_transaction_present; '
                'cmp "$DBF" "$F/input"; [ ! -e "$DBB.return.tmp" ]')

    def test_missing_keep_marker_does_not_turn_approved_rollback_into_update(self):
        self.sh('legacy; stage B; keep; apply_pending_source() { return 1; }; ! apply_pending || exit 81; '
                '[ -f "$STAGE/core/.db-keep-approved" ]; rm "$STAGE/core/.db-keep-for"')
        self.sh('! finish_pending_transaction || exit 81; core_dir_valid "$ACTIVE" "$c"; '
                '[ -f "$PENDF" ]; cmp "$DBF" "$F/input"')

    def test_no_target_slot_refuses_instead_of_overwriting_rollback_copy(self):
        self.sh('modern; stage B; for v in A D; do if [ "$v" = A ]; then tag=$a; slot=$DBB; '
                'else tag=$d; slot=$DBB.old; fi; printf %s "$v" > "$DBF"; mkdir "$DBB.tmp"; '
                'db_copy_family "$DBB.tmp" "$tag" unknown; mv "$DBB.tmp" "$slot"; done; '
                'printf current > "$DBF"; ! db_begin_restore "$c" "$STAGE/core" || exit 81; '
                '! pending_transaction_present; core_dir_valid "$ACTIVE" "$c"; [ "$(cat "$DBF")" = current ]; '
                'for tag in "$a" "$c" "$d"; do db_backup_valid "$tag"; done')

    def test_seed_slot_normalization_crash_retries_without_a_second_archive(self):
        self.sh('modern; printf displaced > "$DBF"; stage B; db_begin_restore "$c" "$STAGE/core"; '
                'mv() { command mv "$@" || return 1; if [ "$1" = "$DBB.next" ] && [ "$2" = "$DBB" ]; then exit 74; fi; }; '
                'finish_pending_transaction', 1)
        self.sh('[ -f "$PENDDB" ]; [ ! -d "$DBB.next" ]; db_backup_valid "$b"; db_backup_valid "$c"; cmp "$DBF" "$F/input"; '
                'finish_pending_transaction; [ -d "$DBB.next" ]; ! pending_transaction_present; '
                'set -- "$HOMED"/.db-replaced.*; [ "$#" = 1 ]; [ "$(cat "$1/agent2api.db")" = displaced ]')

    def test_receipt_disallows_substitute_generation_before_commit(self):
        self.sh('modern; stage B; printf displaced > "$DBF"; db_begin_restore "$c" "$STAGE/core"; '
                'apply_pending_source() { return 1; }; ! finish_pending_transaction || exit 81; '
                'seed=$(db_snapshot_for "$b"); mv "$seed" "$F/original-seed"; mkdir "$DBB.tmp"; db_copy_family "$DBB.tmp" "$b" unknown; mv "$DBB.tmp" "$seed"; '
                '! finish_pending_transaction || exit 81; [ -f "$PENDDB" ]; [ "$(cat "$DBF")" = displaced ]; '
                'core_dir_valid "$ACTIVE" "$c"; mv "$seed" "$F/substitute"; mv "$F/original-seed" "$seed"')
        self.sh('finish_pending_transaction; cmp "$DBF" "$F/input"; db_backup_valid "$c"; db_backup_valid "$b"')


if __name__ == '__main__':
    unittest.main()
