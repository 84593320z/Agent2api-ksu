"""Exercise the actual shell functions, not the Android entry point.

No device, real procfs/signal, gateway, network or user DB is used. Import the
merged controller's paths, functions and exact DB helper source statements, not
its bootstrap or dispatcher. Process evidence lives in a synthetic proc tree.
Rollback uses sealed inert cores and private, byte-checked v2 DB images; only
capacity, clock and durability barriers are simulated.
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'module'
SOURCE = (MOD / 'agent2api-ctl').read_text()
FUNCTIONS = SOURCE[SOURCE.index('\nDATA=/data/adb/agent2api'):SOURCE.index('\ncase "$1" in\n  start)')]
FUNCTIONS = re.sub(r'(?<![\w/])/(proc|sys|system/bin|data)/', lambda m: {
    'proc': '$P/', 'sys': '$D/sys/', 'system/bin': '$D/system/bin/', 'data': '$D/mock-data/'
}[m[1]], FUNCTIONS)
PRE = r'''
umask 077
# MODDIR is supplied before the ctl's two real dot commands. No payload or
# launcher in the checkout is ever executed or written to by the fixture.
SELF=$MODDIR/agent2api-ctl; LIB=$D/inert/lib; LD=$LIB/ld-linux-aarch64.so.1; BUNDLED=$D/inert/core
A2A_BB=; AGENT2API_HOST=127.0.0.2; AGENT2API_PROXY_PORT=3065; A2A_DB_BACKUP_MAX_MB=1024
B=abcdef01-2345-6789-abcd-0123456789ab
READY_PID=712; READY_START=6409; OLD_TICK_PID=958
trace() { printf '%s\n' "$*" >> "$D/trace"; }
nope() { trace "FORBIDDEN $*"; exit 91; }
kill() { trace "signal $*"; }
sleep() { echo $(( $(cat "$D/clock") + 1000 )) > "$D/clock"; }
wait() { nope wait; }
sh() { nope sh; }; setsid() { nope setsid; }; run_detached() { nope detach; }
escape_cgroup() { nope escape; }; launch_gateway() { nope launch; }; sync_core() { nope sync; }
write_etc() { nope etc; }; backup_db_for() { nope backup; }; notify() { nope notify; }
curl() { nope curl; }; wget() { nope wget; }; http_get() { nope http; }; asset_digest() { nope asset; }
preflight() { :; }; dl_mode() { echo curl; }; bin_version() { cat "${1%/*}/VERSION" 2>/dev/null || echo unknown; }
free_kb() { echo 9000000; }; db_barrier() { :; }; db_sqlite() { nope sqlite; }
load_env() { :; }; mono_ms() { cat "$D/clock"; }; now() { echo 1700000000; }
sup_log() { trace "log $*"; }; update_desc() { :; }; desc_stopped() { :; }; desc_running() { :; }
wake_unlock() { :; }; wake_lock() { :; }; addr_line() { :; }
proc() { # pid birth pgid sid state comm parent
  mkdir -p "$P/$1/fd"
  printf '%s (%s) %s %s %s %s 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' "$1" "${6:-worker}" "${5:-S}" "${7:-1}" "$3" "$4" "$2" > "$P/$1/stat"
  : > "$P/$1/cmdline"
}
rec() { printf '%s %s %s\n' "$2" "$3" "${4:-$B}" > "$1"; }
must() { "$@" || { trace "ASSERT $*"; exit 80; }; }
must_not() { if "$@"; then trace "ASSERT NOT $*"; exit 81; fi; }
# Deterministic lock interleavings without running a second ctl process.
lock_take() {
  case "$1" in lifecycle) [ ! -d "$D/held-core" ] || nope inverted ;; esac
  mkdir "$D/held-$1" 2>/dev/null || return 1; trace "+$1"
}
lock_drop() { rmdir "$D/held-$1" || nope "drop $1"; trace "-$1"; }
# Real v2 images, with different byte families on either side of rollback.
# The predecessor's binary digest, not a VERSION label, pairs it with PREV.
rollback_images() {
  local dir version
  for dir in "$PREV" "$ACTIVE"; do
    if [ "$dir" = "$PREV" ]; then version=1.0.0; else version=2.0.0; fi
    must mkdir -p "$dir/ui"; echo "$version" > "$dir/VERSION"
    echo "inert core $version" > "$dir/agent2api-server"; must chmod 0700 "$dir/agent2api-server"
    echo "fixture UI $version" > "$dir/ui/index.html"; must core_dir_seal "$dir"
  done
  source_sha=$(db_hash "$ACTIVE/agent2api-server"); prior_sha=$(db_hash "$PREV/agent2api-server")
  must db_digest "$source_sha"; must db_digest "$prior_sha"; must_not test "$source_sha" = "$prior_sha"
  echo saved-main > "$DBF"; echo saved-wal > "$DBF-wal"
  # Seal in the real private scratch location before publishing the fixture
  # slot. Never depend on a helper permitting writes to an already public slot.
  must mkdir "$DBB.tmp"; must db_copy_family "$DBB.tmp" "$source_sha" "$prior_sha"
  must mv "$DBB.tmp" "$DBB"; image_sha=$(db_image_id "$DBB" "$source_sha"); must db_digest "$image_sha"
  echo live-main > "$DBF"; echo live-wal > "$DBF-wal"; echo live-shm > "$DBF-shm"
}
assert_intent() (
  must_not db_exists "$PENDF"; must_not db_exists "$STAGE/core/.db-restore-for"
  must db_read_phase; must test "$j_phase:$j_src:$j_old" = "intent:$STAGE/core:-"
  must test "$j_from:$j_tree:$j_image" = "$source_sha:$(db_text "$PREV/.core-sha256"):$image_sha"
)
assert_displaced_untouched() {
  must test "$(cat "$DBF")/$(cat "$DBF-wal")/$(cat "$DBF-shm")" = live-main/live-wal/live-shm
  must core_dir_valid "$ACTIVE" "$source_sha"; must_not db_exists "$HOMED/.db-restore"
  set -- "$HOMED"/.db-replaced.*; must_not db_exists "$1"
}
mkdir -p "$P/sys/kernel/random" "$RUND" "$LOGD" "$HOMED" "$PREV/ui" "$ACTIVE" "$TMPD" "$LIB"
printf '%s\n' "$B" > "$P/sys/kernel/random/boot_id"
: > "$PREV/agent2api-server"; chmod +x "$PREV/agent2api-server"
: > "$D/trace"; echo 0 > "$D/clock"
proc 1 2 1 1 S init 0
proc $$ 20 $$ $$ S sh 1
ln -s "$$" "$P/self"
'''


class Lifecycle(unittest.TestCase):
    def shell(self, body, rc=0):
        with tempfile.TemporaryDirectory() as d:
            env = dict(D=d, P=str(Path(d) / 'proc'), MODDIR=str(MOD), PATH=os.defpath,
                       LC_ALL='C', TMPDIR=d, HOME=d)
            trace_path = Path(d) / 'trace'
            trace_path.touch()  # surface source-time errors rather than masking them with FileNotFoundError
            busybox = os.environ.get('A2A_TEST_BUSYBOX')
            if busybox:
                env['ASH_STANDALONE'] = '1'
            command = [busybox, 'sh'] if busybox else ['/bin/sh']
            r = subprocess.run(command, cwd=d, input=FUNCTIONS + '\n' + PRE + '\n' + body,
                               text=True, capture_output=True, env=env, timeout=30)
            trace = trace_path.read_text().splitlines()
            self.assertFalse(any(x.startswith(('ASSERT', 'FORBIDDEN')) for x in trace), (trace, r.stderr))
            self.assertEqual(r.returncode, rc, (trace, r.stdout, r.stderr))
            return trace, r.stdout

    def test_fail_closed_command_gates(self):
        # Every sentinel must survive: no rm STOPF, reseal, staging cleanup,
        # pending publication, DB preflight/restore, detached process or signal.
        cases = {
            'orphan': 'proc 411 9 402 402; echo 411 > "$PIDF"',
            'reused': 'proc 411 10 411 411; rec "$SUPF" 411 9',
            'unreadable-stat': 'mkdir -p "$P/411"; echo 411 > "$SUPF"',
            'session-member': 'echo 402 > "$SUPF"; proc 413 9 888 402',
            'dirty-no-anchors': 'echo running > "$STATEF"',
            'unrecorded-gw': 'proc 411 9 411 411 S agent2api-serve',
            'anonymous-db-holder': ': > "$DBF-wal"; proc 413 9 413 413; ln -s "$DBF-wal" "$P/413/fd/7"',
            'legacy-stopped-but-launch-evidence': 'echo stopped > "$STATEF"; : > "$LIVEF"',
            'unrecorded-ticker': '''proc 499 9 499 499 S sh; printf '%s\\0' sh "$SELF" _ticker 401 > "$P/499/cmdline"''',
            'bad-pidfile': 'printf "%s\\n" "-1" > "$PIDF"',
        }
        for label, setup in cases.items():
            for cmd in ['cmd_start', 'cmd_update v2.0.0 --force', 'cmd_rollback --with-db', 'cmd_supervise']:
                with self.subTest(case=label, command=cmd):
                    guards = r'''
                    core_dir_valid() { nope seal; }; db_backup_preflight() { nope preflight-db; }
                    db_snapshot_for() { nope snapshot; }; db_restore_budget() { nope restore-budget; }
                    db_begin_restore() { nope publish; }; finish_pending_transaction() { nope consume; }; restore_db() { nope restore; }
                    mkdirs() { nope initialize; }; prepare_staging_area() { nope stage; }; clear_staging_area() { nope clear; }
                    apply_pending() { nope apply; }; start_detached() { nope detach; }
                    echo keep > "$FORCEL"; mkdir "$STAGE"; echo keep > "$STAGE/evidence"
                    '''
                    t, _ = self.shell(guards + setup + '\n(' + cmd + '''); rc=$?
                        must test "$rc" = 1; must test "$(cat "$FORCEL")" = keep
                        must test "$(cat "$STAGE/evidence")" = keep
                        must_not test -e "$PENDF"; must_not test -e "$PENDDB"; must_not test -e "$BLOCKF"
                    ''')
                    self.assertFalse(any(x.startswith('signal') for x in t))
                    if cmd.startswith(('cmd_update', 'cmd_rollback')):
                        self.assertEqual([x for x in t if x[0] in '+-'][:3], ['+update', '+lifecycle', '+core'])

    def test_legacy_exact_roles_not_substrings(self):
        self.shell(r'''
        proc 401 9 401 401 S sh; echo 401 > "$SUPF"
        mkdir -p "$D/system/bin"; : > "$D/system/bin/sh"; ln -s "$D/system/bin/sh" "$P/401/exe"
        printf '%s\0' sh "$SELF" _supervise > "$P/401/cmdline"
        must test "$(sup_pid)" = 401; must_not observe_lifecycle
        printf '%s\0' sh -c "printf '%s' '$SELF _supervise'" > "$P/401/cmdline"
        must_not sup_pid; must_not quiescent
        proc 404 19 401 401; echo 404 > "$PIDF"; ln -s "$ACTIVE/agent2api-server" "$P/404/exe"
        printf '%s\0' "$ACTIVE/agent2api-server" > "$P/404/cmdline"
        must test "$(owned_ref "$PIDF")" = '404 19'
        rm "$P/404/exe"; ln -s "$LD" "$P/404/exe"
        printf '%s\0' "$LD" --library-path "$LIB" "$ACTIVE/agent2api-server" > "$P/404/cmdline"
        must test "$(gw_pid)" = 404
        printf '%s\0' unrelated "$ACTIVE/agent2api-server" > "$P/404/cmdline"; must_not gw_pid
        ''')

    def test_busybox_legacy_start_is_read_only_even_when_healthy(self):
        self.shell(r'''
        proc 401 9 401 401 S busybox; proc 402 7 401 401; proc 403 11 403 403 S busybox
        A2A_BB=$D/inert/busybox; : > "$A2A_BB"  # inode evidence only, not an executable
        ln -s "$A2A_BB" "$P/401/exe"; printf '%s\0' "$A2A_BB" sh "$SELF" _supervise > "$P/401/cmdline"
        ln -s "$A2A_BB" "$P/403/exe"; printf '%s\0' "$A2A_BB" sh "$SELF" _ticker 401 > "$P/403/cmdline"
        ln -s "$ACTIVE/agent2api-server" "$P/402/exe"; printf '%s\0' "$ACTIVE/agent2api-server" > "$P/402/cmdline"
        echo 401 > "$SUPF"; echo 402 > "$PIDF"; echo 403 > "$TICKF"
        mkdir -p "$D/system/bin" "$P/402/net"; printf '#!/bin/sh\nprintf 200\n' > "$D/system/bin/curl"; chmod 0700 "$D/system/bin/curl"
        echo '0: 0200007F:0BF9 00000000:0000 0A 0 0 0 0 0 37' > "$P/402/net/tcp"; ln -s 'socket:[37]' "$P/402/fd/7"
        must test "$(tick_pid)" = 403; must cmd_start   # real argv/session/socket checks; fake HTTP transport
        must test "$(cat "$SUPF")/$(cat "$PIDF")/$(cat "$TICKF")" = 401/402/403
        must_not observe_lifecycle; must_not cmd_restart; must_not grep -q '^signal' "$D/trace"
        rm "$P/402/fd/7"; must_not health 3 '' '402 7'   # a 200 from another process isn't readiness
        # Changing only the executable or the ticker's parent argument revokes ownership.
        rm "$P/401/exe"; ln -s "$LD" "$P/401/exe"; must_not sup_pid
        printf '%s\0' "$A2A_BB" sh "$SELF" _ticker 499 > "$P/403/cmdline"; must_not tick_pid
        ''')

    def test_quiescence_excludes_only_verified_supervisor_not_its_session(self):
        self.shell(r'''
        printf '%s\0' sh "$SELF" _supervise > "$P/$$/cmdline"
        must admit_supervisor; must supervisor_offline_take 0; lock_drop core
        proc 403 11 403 403 S sh; rec "$TICKF" 403 11
        printf '%s\0' sh "$SELF" _ticker "$SUP_REF" > "$P/403/cmdline"
        must supervisor_offline_take 0; lock_drop core
        proc 409 8 718 $$ S helper $$; must_not supervisor_offline_take 0; must_not test -d "$D/held-core"
        rm -r "$P/409"; printf '%s\0' sh "$SELF" _ticker '404 11' > "$P/403/cmdline"
        must_not supervisor_offline_take 0; must_not test -d "$D/held-core"
        rm -r "$P/403"; rec "$SUPF" $$ 999; must_not quiescent "$$"; must_not grep -q '^signal' "$D/trace"
        ''')

    def test_partial_proc_evidence_is_not_no_writer(self):
        self.shell(r'''
        echo fixture > "$DBF"; proc 413 10 413 413
        echo unrelated > "$D/other"; ln -s "$D/other" "$P/413/fd/4"; must quiescent
        # Simulate denied lookups by removing the specific observation (chmod
        # 000 is NOT a reliable denial when the Linux runner is root).
        rm -r "$P/413/fd"; must_not quiescent; must mkdir "$P/413/fd"
        ln -s "$D/unobservable" "$P/413/fd/5"; must_not quiescent; rm "$P/413/fd/5"
        proc 413 10 413 413 S sh; rm "$P/413/cmdline"; must_not quiescent
        : > "$P/413/cmdline"; must quiescent; rm "$P/413/stat"; must_not quiescent
        rm -r "$P/413"; must quiescent; rm "$P/sys/kernel/random/boot_id"; must_not admit_supervisor
        must_not db_exists "$SUPF"; must_not grep -q '^signal' "$D/trace"
        ''')

    def test_malformed_records_previous_boot_and_zombies(self):
        self.shell(r'''
        proc 401 9 401 401
        for text in 'not-a-pid' '401 9' '401 9 a' '401 9 ------------------------------------' '0401' '1' '0' '-401'; do
          echo "$text" > "$SUPF"; must_not owned_ref "$SUPF"; must_not quiescent
        done
        printf '401\nother\n' > "$SUPF"; must_not read_pid_record "$SUPF"
        printf '401' > "$SUPF"; must_not read_pid_record "$SUPF"
        rm "$SUPF"; ln -s "$D/missing" "$SUPF"; must_not quiescent; rm "$SUPF"
        rec "$SUPF" 401 9 10000000-0000-4000-8000-000000000001
        must_not owned_ref "$SUPF"; must quiescent
        rec "$SUPF" 401 9; proc 401 9 401 401 Z
        must_not sup_pid; must quiescent
        ''')

    def test_installer_attested_bare_pid_is_stale_only_after_reboot_and_if_unchanged(self):
        self.shell(r'''
        new=20000000-0000-4000-8000-000000000002
        proc 401 123 401 401 S sh
        mkdir -p "$D/system/bin"; : > "$D/system/bin/sh"; ln -s "$D/system/bin/sh" "$P/401/exe"
        printf '%s\0' sh "$SELF" _supervise > "$P/401/cmdline"
        echo 401 > "$SUPF"
        sig=$(stat -c '%i:%s:%Y:%Z' "$SUPF")
        printf '%s 401 %s\n' "$B" "$sig" > "$SUPF.legacy-boot"
        # Same-boot records remain ordinary legacy observations, not stale proof.
        must read_pid_record "$SUPF"; must test -z "$_rec_boot"
        must test "$(owned_ref "$SUPF")" = '401 123'
        echo "$new" > "$P/sys/kernel/random/boot_id"
        # A matched old boot makes this observation stale and never signalable.
        must read_pid_record "$SUPF"; must test "$_rec_boot" = "$B"
        must record_quiet "$SUPF" "$new"; must test -z "$_observed"
        must_not owned_ref "$SUPF"; must_not quiescent
        printf '401\0\n' > "$SUPF"; must_not read_pid_record "$SUPF"; echo 401 > "$SUPF"
        sig=$(stat -c '%i:%s:%Y:%Z' "$SUPF")
        # Wrong PID and an atomically replaced record cannot borrow the stamp.
        printf '%s 402 %s\n' "$B" "$sig" > "$SUPF.legacy-boot"
        must read_pid_record "$SUPF"; must test -z "$_rec_boot"
        printf '%s 401 %s\n' "$B" "$sig" > "$SUPF.legacy-boot"
        mv "$SUPF" "$D/replaced"; echo 401 > "$SUPF"
        must read_pid_record "$SUPF"; must test -z "$_rec_boot"
        # A sidecar cannot attest a modern generation or a redirected path.
        rec "$SUPF" 401 9; must read_pid_record "$SUPF"; must test "$_rec_boot" = "$B"
        echo 401 > "$SUPF"
        printf '%s 401 %s\n' "$B" "$(stat -c '%i:%s:%Y:%Z' "$SUPF")" > "$D/stamp"
        rm -f "$SUPF.legacy-boot"; ln -s "$D/stamp" "$SUPF.legacy-boot"
        must read_pid_record "$SUPF"; must test -z "$_rec_boot"
        ''')

    def test_legacy_listener_requires_exact_prior_boot_file_and_clean_exit(self):
        self.shell(r'''
        mark=$LIVEF.legacy-boot; old=20000000-0000-4000-8000-000000000002
        stamp() { sig=$(stat -c '%i:%s:%Y:%Z' "$LIVEF"); printf '%s %s %s\n' "$1" "$sig" "$2" > "$mark"; }
        line='::1|3065|3066'; echo "$line" > "$LIVEF"; echo stopped > "$STATEF"
        must_not quiescent
        stamp "$B" "$line"; must_not quiescent
        stamp broken "$line"; must_not quiescent
        stamp "$old" '::1|3065|3067'; must_not quiescent
        stamp "$old" "$line"; must quiescent
        echo extra >> "$mark"; must_not quiescent; stamp "$old" "$line"
        mv "$mark" "$D/proof"; ln -s "$D/proof" "$mark"; must_not quiescent
        rm "$mark"; mv "$D/proof" "$mark"
        mv "$LIVEF" "$D/original"; echo "$line" > "$LIVEF"; must_not quiescent
        rm "$LIVEF"; ln -s "$D/original" "$LIVEF"; must_not quiescent; rm "$LIVEF"
        for bad in '256.0.0.1|3065|3065' '::|0|3065' '::|3065|65536' '::|3065|03065' \
                   '::|3065|3065|' "400 20 $old|::|3065|3065"; do
          echo "$bad" > "$LIVEF"; stamp "$old" "$bad"; must_not quiescent
        done
        for fmt in '%s' '%s\0\n' '%s\nmore\n'; do
          printf "$fmt" "$line" > "$LIVEF"; stamp "$old" "$line"; must_not quiescent
        done
        echo "$line" > "$LIVEF"; stamp "$old" "$line"; must quiescent
        printf '%s %s %s\n' "$READY_PID" "$READY_START" "$old" > "$READYF"; must quiescent; rm "$READYF"
        printf '%s %s %s\n' "$READY_PID" "$READY_START" "$B" > "$READYF"; must_not quiescent; rm "$READYF"
        printf '%s %s invalid-boot\n' "$READY_PID" "$READY_START" > "$READYF"; must_not quiescent; rm "$READYF"
        printf '%s 0 %s\n' "$READY_PID" "$old" > "$READYF"; must_not quiescent; rm "$READYF"
        printf '%s 123456789012345678901 %s\n' "$READY_PID" "$old" > "$READYF"; must_not quiescent; rm "$READYF"
        printf '%s %s %s\nextra\n' "$READY_PID" "$READY_START" "$old" > "$READYF"; must_not quiescent; rm "$READYF"
        printf '%s %s %s\n' "$READY_PID" "$READY_START" "$old" > "$D/old-ready"; ln -s "$D/old-ready" "$READYF"
        must_not quiescent; rm "$READYF"
        mkdir "$READYF"; must_not quiescent; rmdir "$READYF"
        for state in running crashloop 'stopped\n' 'stopped\0'; do
          printf '%b\n' "$state" > "$STATEF"; must_not quiescent
        done
        rm "$STATEF"; must_not quiescent; echo stopped > "$STATEF"
        : > "$READYF"; must_not quiescent; rm "$READYF"
        ln -s "$D/missing" "$STOPF"; must_not quiescent; rm "$STOPF"
        rec "$PIDF" 412 20 "$old"; must_not quiescent; rm "$PIDF"; must quiescent
        ''')

    def test_boot_log_command_reads_bounded_tail_without_modifying_source(self):
        self.shell(r'''
        printf 'one\ntwo\nthree\n' > "$LOGD/boot.log"
        expected=$(printf '[已截断：仅显示末尾最多 2 行、256 KiB 以内]\ntwo\nthree')
        must test "$(cmd_boot_log 2)" = "$expected"
        must test "$(cat "$LOGD/boot.log")" = "$(printf 'one\ntwo\nthree')"
        ''')

    def test_dead_modern_supervisor_and_listener_are_stopped_not_legacy_listener(self):
        self.shell(r'''
        # A normal v1.8 generation keeps its modern supervisor record as a
        # dead session anchor. That is enough to classify the shutdown as
        # stopped; legacy_listener requires the old launch.conf path without
        # a trusted session anchor.
        rec "$SUPF" 999 20 "$B"
        echo stopped > "$STATEF"
        printf '%s\n' "998 20 $B|0.0.0.0|3065|3066" > "$LIVEF"
        status_observe
        must test "$_state:$_state_reason" = stopped:
        ''')

    def test_device_shape_old_ready_record_and_v17_listener_pass_after_reboot(self):
        self.shell(r'''
        current=30000000-0000-4000-8000-000000000003
        launch_boot=20000000-0000-4000-8000-000000000002
        ready_boot=10000000-0000-4000-8000-000000000001
        echo "$current" > "$P/sys/kernel/random/boot_id"
        line='0.0.0.0|3065|3065'
        echo stopped > "$STATEF"; : > "$STOPF"; echo "$line" > "$LIVEF"
        sig=$(stat -c '%i:%s:%Y:%Z' "$LIVEF")
        printf '%s %s %s\n' "$launch_boot" "$sig" "$line" > "$LIVEF.legacy-boot"
        # Match the later gateway PID/start so only the old boot blocks readiness.
        printf '%s %s %s\n' 420 7 "$ready_boot" > "$READYF"
        echo "$OLD_TICK_PID" > "$TICKF"; sig=$(stat -c '%i:%s:%Y:%Z' "$TICKF")
        printf '%s %s %s\n' "$launch_boot" "$OLD_TICK_PID" "$sig" > "$TICKF.legacy-boot"
        must test "$launch_boot" != "$ready_boot"; must test "$ready_boot" != "$current"
        must test "$launch_boot" != "$current"
        # The three historical facts are separate: a marked listener/config
        # from boot N-1, readiness from boot N-2, and a bare but installer-
        # attested ticker from boot N-1. None is a live current generation.
        must quiescent
        must observe_lifecycle; must test -z "$_super"
        status_observe; must test "$_state:$_state_reason" = stopped:
        must test -z "$_sref$_gref"; must_not db_exists "$SUPF"; must_not db_exists "$PIDF"
        status_snapshot
        must test "$_state:$_state_reason:$_health_state" = stopped::inactive
        must test "$A2A_LIVE_KNOWN" != true
        # Status must not turn stale READY into a health/live witness.
        must_not status_same_launch; must_not startup_phase
        must_not grep -q '^signal' "$D/trace"

        # With the old READY still present, an open DB/WAL writer vetoes start.
        echo original > "$DBF"; echo original-wal > "$DBF-wal"
        proc 410 12 410 410 S holder 1
        ln -s "$DBF" "$P/410/fd/5"; ln -s "$DBF-wal" "$P/410/fd/6"
        handoffs=0; launches=0; health_calls=0
        start_detached() { handoffs=$((handoffs+1)); trace handoff; }
        must_not cmd_start; must test -f "$STOPF"; must_not db_exists "$SUPF"; must_not db_exists "$PIDF"
        must test "$(cat "$DBF")/$(cat "$DBF-wal")" = original/original-wal
        must test "$(cat "$READYF")" = "420 7 $ready_boot"
        must_not grep -qx handoff "$D/trace"; must_not grep -q '^signal' "$D/trace"
        rm "$P/410/fd/5" "$P/410/fd/6"; rm -rf "$P/410"

        start_detached() {
          handoffs=$((handoffs+1)); trace "handoff $handoffs"
          must test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
          must_not observe_before_stage; must admit_supervisor
          must test "$(owned_ref "$SUPF")" = "$$ 20"
          proc 420 7 $$ $$ S child $$; rec "$PIDF" 420 7 "$current"
          rm "$P/self"; ln -s 420 "$P/self"
          launch_gateway() { launches=$((launches+1)); trace "launch $launches"; }
          # The prior boot's READY cannot bless this newly registered child.
          must_not supervisor_ready '420 7'
          must registered_gateway sha
          rec "$READYF" 420 7 "$current"
          must supervisor_ready '420 7'
        }
        health() { health_calls=$((health_calls+1)); must_not test -d "$D/held-lifecycle"; return 0; }
        must cmd_start; must test "$(gw_pid)" = 420; must_not test -d "$D/held-lifecycle"
        must test "$handoffs:$launches:$health_calls" = 1:1:1
        rm "$P/self"; ln -s "$$" "$P/self"
        must cmd_start; must test "$handoffs:$launches" = 1:1
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_proc_scan_ignores_numeric_prefix_non_pid_directories(self):
        self.shell(r'''
        echo fixture > "$DBF"
        # Android exposes /proc/8350_reg. The glob /proc/[0-9]* matches it,
        # but its name is not a PID and it must not count as unobservable.
        mkdir -p "$P/8350_reg"
        echo 0x0 > "$P/8350_reg/reg"
        must quiescent
        # A true numeric PID candidate with missing stat remains fail-closed.
        missing_pid=$(( $$ + 1 ))
        must mkdir -p "$P/$missing_pid/fd"
        rc=0; quiescent || rc=$?; must test "$rc" = 3
        ''')

    def test_stale_listener_still_requires_complete_writer_scan_and_child_recheck(self):
        self.shell(r'''
        line='0.0.0.0|3065|3065'; echo "$line" > "$LIVEF"; echo stopped > "$STATEF"
        echo "20000000-0000-4000-8000-000000000002 $(stat -c '%i:%s:%Y:%Z' "$LIVEF") $line" > "$LIVEF.legacy-boot"
        touch "$STOPF"; echo original > "$DBF"; must quiescent
        proc 410 12 410 410 S agent2api-serve; must_not quiescent
        proc 410 12 410 410 S sh; printf '%s\0' sh "$MODDIR/libexec/launch.sh" > "$P/410/cmdline"
        must_not cmd_start; must test -f "$STOPF"
        rm "$P/410/cmdline"; must_not quiescent; : > "$P/410/cmdline"
        for file in "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal"; do
          touch "$file"; ln -s "$file" "$P/410/fd/6"; must_not quiescent; rm "$P/410/fd/6"
        done
        rmdir "$P/410/fd"; rc=0; quiescent || rc=$?; must test "$rc" = 3
        must_not cmd_start; must test -f "$STOPF"; mkdir "$P/410/fd"; must quiescent
        start_detached() { trace handoff; rm "$LIVEF.legacy-boot"; admit_supervisor; }
        wait_healthy() { nope wait-healthy; }
        must_not cmd_start; must grep -qx handoff "$D/trace"; must_not db_exists "$SUPF"
        must test "$(cat "$DBF")" = original; must test "$(cat "$LIVEF")" = "$line"
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_start_rechecks_legacy_listener_after_writer_scan(self):
        self.shell(r'''
        old=20000000-0000-4000-8000-000000000002
        ready_old=10000000-0000-4000-8000-000000000001
        other_old=40000000-0000-4000-8000-000000000004
        current=30000000-0000-4000-8000-000000000003
        line='0.0.0.0|3065|3065'
        echo "$current" > "$P/sys/kernel/random/boot_id"
        echo original > "$DBF"; touch "$STOPF"
        mkdirs() { nope initialize; }; start_detached() { nope detach; }
        # Prepare a distinct inode before rename; no timestamp-resolution wait.
        publish_ready() { printf '%s %s %s\n' "$READY_PID" "$READY_START" "$1" > "$D/ready-new" && mv -f "$D/ready-new" "$READYF"; }
        # Model a successful scan that overlaps a change to the original proof.
        # The second validation must catch it before start removes the stop flag.
        writers_quiet() {
          case "$change" in
            listener) must mv "$LIVEF" "$D/previous"; echo "$line" > "$LIVEF" ;;
            stamp) echo invalid > "$LIVEF.legacy-boot" ;;
            state) echo running > "$STATEF" ;;
            stop) : > "$STOPF" ;;
            ready-appear) publish_ready "$ready_old" ;;
            ready-disappear) rm -f "$READYF" ;;
            ready-current) publish_ready "$current" ;;
            ready-old)
              _ready_inode=$(stat -c '%i' "$READYF")
              printf '%s %s %s\n' "$READY_PID" "$READY_START" "$other_old" > "$READYF"
              must test "$(stat -c '%i' "$READYF")" = "$_ready_inode" ;;
            ready-same-content)
              _ready_inode=$(stat -c '%i' "$READYF"); publish_ready "$ready_old"
              must test "$(stat -c '%i' "$READYF")" != "$_ready_inode"
              must test "$(cat "$READYF")" = "$READY_PID $READY_START $ready_old" ;;
            ready-nul) printf '%s %s %s\0\n' "$READY_PID" "$READY_START" "$ready_old" > "$READYF" ;;
            ready-no-newline) printf '%s %s %s' "$READY_PID" "$READY_START" "$ready_old" > "$READYF" ;;
          esac
          trace "scan $change"; return 0
        }
        for change in listener stamp state stop ready-appear ready-disappear ready-current ready-old ready-same-content ready-nul ready-no-newline; do
          echo "$line" > "$LIVEF"; echo stopped > "$STATEF"
          echo "$old $(stat -c '%i:%s:%Y:%Z' "$LIVEF") $line" > "$LIVEF.legacy-boot"
          case "$change" in
            ready-disappear|ready-current|ready-old|ready-same-content|ready-nul|ready-no-newline)
              printf '%s %s %s\n' "$READY_PID" "$READY_START" "$ready_old" > "$READYF" ;;
            *) rm -f "$READYF" ;;
          esac
          [ "$change" != stop ] || rm "$STOPF"
          must_not cmd_start; must grep -qx "scan $change" "$D/trace"
          must test -f "$STOPF"; must_not db_exists "$SUPF"; must_not db_exists "$PIDF"
          must test "$(cat "$DBF")" = original; must test "$(cat "$LIVEF")" = "$line"
        done
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_stop_during_preflight_or_supervisor_admission_is_preserved(self):
        self.shell(r'''
        start_detached() { nope detach; }; mkdirs() { :; }
        echo keep > "$FORCEL"
        preflight() { echo new > "$D/request"; must mv -f "$D/request" "$STOPF"; }
        for initial in absent present; do
          must rm -f "$STOPF"; [ "$initial" = absent ] || echo old > "$STOPF"
          must_not cmd_start; must test "$(cat "$STOPF")" = new
          must test "$(cat "$FORCEL")" = keep
          must_not test -e "$D/held-core"; must_not test -e "$D/held-lifecycle"
        done
        must rm "$STOPF"; writers_quiet() { : > "$STOPF"; }
        must_not admit_supervisor; must test "$_quiet_reason" = stop_requested
        must test -f "$STOPF"; must_not db_exists "$SUPF"; must_not test -e "$D/held-core"
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_boot_retries_only_incomplete_proc_reads_once_and_rechecks_stop_intent(self):
        trace, _ = self.shell(r'''
        _boot_start=1; _before_stop=absent; A2A_AUTOSTART=1; n=0
        A2A_AUTOSTART=0; must_not boot_still_requested
        A2A_AUTOSTART=1; must boot_still_requested
        quiescent() { n=$((n+1)); if [ "$n" = 1 ]; then _quiet_reason=fd_list; return 3; fi; _quiet_reason=; return 0; }
        sleep() { must test "$1" = 1; trace retry-wait; }
        must start_quiet; must test "$n" = 2; must grep -qx retry-wait "$D/trace"
        n=0; sleep() { trace forbidden-wait; }
        quiescent() { n=$((n+1)); _quiet_reason=db_open; return 1; }
        must_not start_quiet; must test "$n" = 1; must_not grep -qx forbidden-wait "$D/trace"
        n=0; _boot_start=0
        quiescent() { n=$((n+1)); _quiet_reason=fd_list; return 3; }
        must_not start_quiet; must test "$n" = 1
        n=0; _boot_start=1; sleep() { : > "$STOPF"; }
        quiescent() { n=$((n+1)); _quiet_reason=fd_target; return 3; }
        must_not start_quiet; must test "$n" = 1; must test "$_quiet_reason" = stop_requested
        ''')
        self.assertEqual(trace.count('retry-wait'), 1)
        self.assertNotIn('forbidden-wait', trace)

    def test_supervisor_gate_rechecks_an_incomplete_observation_once_but_never_a_writer(self):
        trace, _ = self.shell(r'''
        _boot_start=0; n=0
        quiescent() { n=$((n+1)); if [ "$n" = 1 ]; then _quiet_reason=fd_list; return 3; fi; _quiet_reason=; return 0; }
        sleep() { must test "$1" = 1; trace supervisor-retry; }
        must supervisor_start_quiet; must test "$n" = 2
        must grep -q '^log 停写检查暂时无法完成（fd_list）' "$D/trace"
        # A second incomplete observation is still a refusal; never loop.
        n=0; quiescent() { n=$((n+1)); _quiet_reason=fd_target; return 3; }
        rc=0; supervisor_start_quiet || rc=$?; must test "$rc:$n:$_quiet_reason" = 3:2:fd_target
        # Positive writer or old-session evidence is never retried.
        sleep() { trace forbidden-wait; }
        for reason in db_open old_session; do
          n=0; quiescent() { n=$((n+1)); _quiet_reason=$reason; return 1; }
          rc=0; supervisor_start_quiet || rc=$?; must test "$rc:$n:$_quiet_reason" = "1:1:$reason"
        done
        # A stop requested during the pause still wins after a clean recheck.
        n=0; quiescent() { n=$((n+1)); if [ "$n" = 1 ]; then _quiet_reason=proc_stat; return 3; fi; _quiet_reason=; return 0; }
        sleep() { : > "$STOPF"; }
        rc=0; supervisor_start_quiet || rc=$?; must test "$rc:$n:$_quiet_reason" = 1:2:stop_requested
        # Outside the supervisor and boot paths, a manual start does not wait.
        must rm "$STOPF"; n=0; sleep() { trace forbidden-manual-wait; }
        quiescent() { n=$((n+1)); _quiet_reason=fd_list; return 3; }
        rc=0; start_quiet || rc=$?; must test "$rc:$n" = 3:1
        ''')
        self.assertEqual(trace.count('supervisor-retry'), 2)
        self.assertNotIn('forbidden-wait', trace)
        self.assertNotIn('forbidden-manual-wait', trace)

    def test_supervisor_gate_backoff_is_short_only_for_incomplete_observations(self):
        trace, _ = self.shell(r'''
        sup_nap() { trace "nap $1"; }; quiet_fails=0
        for i in 1 2 3 4 5 6 7; do _quiet_reason=fd_list; supervisor_gate_nap; done
        for reason in db_open old_session records; do _quiet_reason=$reason; supervisor_gate_nap; done
        _quiet_reason=proc_stat; supervisor_gate_nap; _quiet_reason=; supervisor_gate_nap
        ''')
        self.assertEqual([x for x in trace if x.startswith('nap ')],
                         ['nap 1', 'nap 2', 'nap 4', 'nap 8', 'nap 15', 'nap 30', 'nap 30',
                          'nap 30', 'nap 30', 'nap 30', 'nap 1', 'nap 30'])

    def test_supervisor_loop_retries_an_incomplete_backup_gate_with_short_backoff(self):
        trace, _ = self.shell(r'''
        rollback_images; rounds=0
        sync_core() { :; }; escape_cgroup() { :; }; start_ticker() { :; }
        backup_db_for() {
          rounds=$((rounds+1)); _quiet_reason=fd_list
          [ "$rounds" -lt 3 ] || : > "$STOPF"
          return 1
        }
        sup_nap() { must_not test -d "$D/held-core"; trace "nap $1"; }
        must cmd_supervise; must test "$rounds" = 3
        must_not db_exists "$PIDF"; must test "$(cat "$STATEF")" = stopped
        must assert_displaced_untouched
        ''')
        self.assertEqual([x for x in trace if x.startswith('nap ')], ['nap 1', 'nap 2', 'nap 4'])
        self.assertEqual(sum(x.startswith('log 启动前备份检查未通过（fd_list）') for x in trace), 3)

    def test_boot_retries_transient_proc_evidence_once_within_deadline(self):
        trace, _ = self.shell(r'''
        _boot_start=1; _boot_deadline=30000; _before_stop=absent; A2A_AUTOSTART=1
        for reason in proc_changed proc_stat proc_cmd; do
          n=0; quiescent() {
            n=$((n+1)); trace "scan $reason $n"
            if [ "$n" = 1 ]; then _quiet_reason=$reason; return 3; fi
            _quiet_reason=; return 0
          }
          mono_ms() { echo 1000; }
          sleep() { must test "$1" = 1; trace "wait $reason"; }
          must start_quiet; must test "$n" = 2
          must grep -qx "wait $reason" "$D/trace"
        done
        # A second incomplete observation remains a refusal; never loop.
        n=0; quiescent() { n=$((n+1)); _quiet_reason=proc_cmd; return 3; }
        sleep() { :; }; rc=0; start_quiet || rc=$?
        must test "$rc:$n:$_quiet_reason" = 3:2:proc_cmd
        # Once the absolute deadline has elapsed, do not sleep or rescan.
        n=0; mono_ms() { echo 30000; }; sleep() { trace forbidden-deadline-wait; }
        quiescent() { n=$((n+1)); _quiet_reason=proc_stat; return 3; }
        rc=0; start_quiet || rc=$?
        must test "$rc:$n:$_quiet_reason" = 3:1:proc_stat
        must_not grep -qx forbidden-deadline-wait "$D/trace"
        ''')
        for reason in ('proc_changed', 'proc_stat', 'proc_cmd'):
            self.assertEqual(trace.count('wait ' + reason), 1)
        self.assertNotIn('forbidden-deadline-wait', trace)

    def test_boot_proc_reason_with_non_three_result_is_not_retried(self):
        trace, _ = self.shell(r'''
        _boot_start=1; _boot_deadline=30000; _before_stop=absent; A2A_AUTOSTART=1
        for result in 1 2 75; do
          n=0; quiescent() { n=$((n+1)); _quiet_reason=proc_stat; return "$result"; }
          sleep() { trace "forbidden-wait-$result"; }
          rc=0; start_quiet || rc=$?
          must test "$rc:$n" = "$result:1"
          must_not grep -qx "forbidden-wait-$result" "$D/trace"
        done
        ''')
        self.assertFalse(any(line.startswith('forbidden-wait-') for line in trace))

    def test_real_quiescent_proc_stat_and_cmdline_recover_after_one_sleep(self):
        trace, _ = self.shell(r'''
        _boot_start=1; _before_stop=absent; A2A_AUTOSTART=1
        proc 411 9 411 411 S worker 1; rm "$P/411/stat"
        sleep() { must test "$1" = 1; trace restore-stat; proc 411 9 411 411 S worker 1; }
        must start_quiet; must grep -qx restore-stat "$D/trace"
        proc 412 10 412 412 S sh 1; rm "$P/412/cmdline"
        sleep() { must test "$1" = 1; trace restore-cmdline; proc 412 10 412 412 S sh 1; printf '%s\0' sh > "$P/412/cmdline"; }
        must start_quiet; must grep -qx restore-cmdline "$D/trace"
        ''')
        self.assertEqual([line for line in trace if line.startswith('restore-')],
                         ['restore-stat', 'restore-cmdline'])

    def test_boot_proc_retry_is_vetoed_by_changed_intent_and_never_retries_manual_start(self):
        self.shell(r'''
        _boot_start=1; _boot_deadline=30000; _before_stop=absent; A2A_AUTOSTART=1
        n=0; quiescent() { n=$((n+1)); _quiet_reason=proc_changed; return 3; }
        mono_ms() { echo 100; }; sleep() { trace slept; }
        boot_still_requested() { _boot_request_reason=$reason; [ "$reason" = unchanged ]; }
        for reason in autostart_off stop_requested module_disabled; do
          n=0; rc=0; start_quiet || rc=$?
          must test "$rc:$n:$_quiet_reason" = 1:1:"$reason"
          must_not grep -qx slept "$D/trace"
        done
        _boot_start=0; reason=unchanged; n=0; rc=0; start_quiet || rc=$?
        must test "$rc:$n:$_quiet_reason" = 3:1:proc_changed
        must_not grep -qx slept "$D/trace"
        ''')

    def test_cmd_start_uses_boot_retry_gate_before_single_handoff(self):
        trace, out = self.shell(r'''
        A2A_BOOT_START=1; A2A_AUTOSTART=1; scans=0; handoffs=0
        quiescent() {
          must test "$#" = 0
          scans=$((scans+1)); trace "quiescent $scans"
          if [ "$scans" = 1 ]; then _quiet_reason=proc_stat; return 3; fi
          _quiet_reason=; return 0
        }
        start_detached() { handoffs=$((handoffs+1)); trace "handoff $handoffs"; }
        wait_healthy() { must test "$#" = 6; must test "$5:$6" = handoff:1; return 0; }
        must cmd_start
        must test "$scans:$handoffs" = 2:1
        must grep -qx 'handoff 1' "$D/trace"
        must_not grep -qx 'handoff 2' "$D/trace"
        ''')
        self.assertEqual([line for line in trace if line.startswith('quiescent ')],
                         ['quiescent 1', 'quiescent 2'])
        self.assertEqual([line for line in trace if line.startswith('handoff ')], ['handoff 1'])
        self.assertIn('✅ 已启动', out)

    def test_boot_wait_releases_handoff_and_stops_observing_when_settings_change(self):
        trace, out = self.shell(r'''
        SUP_REF='411 9'; _start_wait_lock=1; _before_stop=absent; rc=0
        owned_ref() { echo "$SUP_REF"; }
        lock_drop() { trace "lock-drop $1"; }
        boot_still_requested() { _boot_request_reason=autostart_off; trace boot-setting-changed; return 1; }
        mono_ms() { echo 1000; }
        remaining_ms() { echo 10000; }
        wait_healthy 30 '' "$SUP_REF" '' handoff 1 2> "$D/wait.err" || rc=$?
        must test "$rc" = 75; must test "$_start_wait_lock" = 0
        must grep -qx 'lock-drop lifecycle' "$D/trace"
        must grep -qx boot-setting-changed "$D/trace"
        must grep -q '开机自启已关闭（仅影响后续开机）' "$D/wait.err"
        must grep -q '本次已登记的守护进程仍会继续启动' "$D/wait.err"
        must_not test -e "$STOPF"
        ''')
        self.assertIn('PENDING:', out)
        self.assertLess(trace.index('lock-drop lifecycle'), trace.index('boot-setting-changed'))

    def test_modern_pid_record_rejects_nul_bytes_even_when_shell_read_discards_them(self):
        self.shell(r'''
        proc 401 123 401 401 S sh
        rec "$SUPF" 401 123
        must read_pid_record "$SUPF"
        printf '401 123 %s\0\n' "$B" > "$SUPF"
        must_not read_pid_record "$SUPF"
        printf '401 123 %s\n\0' "$B" > "$SUPF"
        must_not read_pid_record "$SUPF"
        printf '401 123 %s\nother\0' "$B" > "$SUPF"
        must_not read_pid_record "$SUPF"
        ''')

    def test_stop_rechecks_just_before_each_signal(self):
        t, _ = self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9
        proc 402 10 401 401; rec "$PIDF" 402 10
        proc 403 11 403 403; rec "$TICKF" 403 11
        kill() { trace "signal $*"; case "$1:$2" in
          -TERM:403) proc 401 999 401 401 ;; # sup reused before its TERM
          -TERM:402) proc 402 777 402 402 ;; # GW reused during graceful wait
          -KILL:403) proc 403 11 403 403 Z ;;
        esac; }
        sleep() { echo $(( $(cat "$D/clock") + 40000 )) > "$D/clock"; }
        must_not cmd_stop; must test -f "$SUPF"; must test -f "$PIDF"; must test -f "$TICKF"
        ''')
        self.assertEqual([x for x in t if x.startswith('signal')], ['signal -TERM 403', 'signal -TERM 402', 'signal -KILL 403'])

    def test_stop_reaps_then_cleans_not_before(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
        proc 409 11 409 401
        kill() { trace "signal $*"; case "$2" in
          401) proc 401 9 401 401 Z ;; 402) proc 402 7 401 401 Z ;; *) nope stranger ;;
        esac; }
        sleep() { must test -f "$SUPF"; must test -f "$PIDF"; trace drain; rm -rf "$P/409"; echo 100 > "$D/clock"; }
        must cmd_stop; must grep -qx drain "$D/trace"; must test "$(cat "$STATEF")" = stopped
        must_not test -e "$SUPF"; must_not test -e "$PIDF"; must cmd_stop
        ''')

    def test_bad_configuration_cannot_abort_a_verified_stop(self):
        self.shell(r'''
        load_env() { exit 1; }
        update_desc() { trace "desc $1"; }
        must cmd_stop; must test "$(cat "$STATEF")" = stopped
        must grep -q '^desc .*已停止.*检查配置' "$D/trace"
        must_not test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
        must cmd_stop
        ''')

    def test_real_lock_ownership_with_synthetic_contender(self):
        locks = FUNCTIONS[FUNCTIONS.index('lock_take() {'):FUNCTIONS.index('lock_busy() {')]
        self.shell(locks + r'''
        must lifecycle_core_take 0; must lock_busy lifecycle; must lock_busy core
        proc 901 29 901 901; rm "$P/self"; ln -s 901 "$P/self"
        must_not lock_take lifecycle 0; must_not lock_take core 0
        lock_drop lifecycle; must lock_busy lifecycle
        rm "$P/self"; ln -s "$$" "$P/self"; lock_drop core
        rm "$P/self"; ln -s 901 "$P/self"; must lock_take core 0; lock_drop core
        must_not lock_take lifecycle 0
        rm "$P/self"; ln -s "$$" "$P/self"; lock_drop lifecycle; must_not lock_busy lifecycle
        ''')

    def test_handoff_parent_holds_only_lifecycle(self):
        self.shell(r'''
        start_detached() {
          must test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
          # A competing external observer cannot acquire lifecycle. The real
          # child admission can acquire core and publish while the parent waits.
          must_not observe_before_stage; must admit_supervisor
          must test "$(owned_ref "$SUPF")" = "$$ 20"
          proc 420 7 $$ $$; rec "$PIDF" 420 7; rec "$READYF" 420 7
        }
        health() { must_not test -d "$D/held-lifecycle"; return 0; }
        must cmd_start; must test "$(gw_pid)" = 420; must_not test -d "$D/held-lifecycle"
        # Direct duplicate or delayed startup must not overwrite the generation.
        must_not admit_supervisor; must test "$(cat "$SUPF")" = "$$ 20 $B"
        must cmd_start
        ''')

    def test_supervisor_gate_drain_before_relaunch(self):
        self.shell(r'''
        must admit_supervisor; GW=420; _gw_id=7; proc 420 7 $$ $$; rec "$PIDF" 420 7
        proc 421 10 888 $$; wait() { proc 420 7 $$ $$ Z; }
        must_not reap_gateway; must test -f "$PIDF"; must_not supervisor_offline_take 0
        rm -rf "$P/421"; GW=420; _gw_id=7; must reap_gateway; must_not test -e "$PIDF"
        must supervisor_offline_take 0; lock_drop core
        ''')

    def test_registered_child_requires_correct_generation(self):
        self.shell(r'''
        must admit_supervisor; proc 420 7 $$ $$ S child $$; rm "$P/self"; ln -s 420 "$P/self"
        launch_gateway() { trace launched; }; sleep() { touch "$STOPF"; }
        rec "$PIDF" 420 6; must_not registered_gateway sha; must_not grep -qx launched "$D/trace"
        rm "$STOPF"; rec "$PIDF" 420 7; must registered_gateway sha; must grep -qx launched "$D/trace"
        launch_gateway() { return 37; }; (registered_gateway sha); must test "$?" = 37
        proc 420 7 $$ 999 S child $$; launch_gateway() { nope wrong-session; }; must_not registered_gateway sha
        proc 420 7 $$ $$ S child 999; must_not registered_gateway sha
        ''')

    def test_deadline_and_same_pid_new_birth(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
        health() { return 0; }; wait_healthy 2 '402 7' '401 9'; must test "$?" = 75
        rec "$READYF" 402 7
        proc 402 8 401 401; rec "$PIDF" 402 8
        wait_healthy 1 '402 7' '401 9'; must test "$?" = 75
        rec "$READYF" 402 8; must wait_healthy 2 '402 7' '401 9'
        health() { proc 402 99 402 402; }; wait_healthy 1 '' '401 9'; must test "$?" = 75
        proc 401 77 401 401; wait_healthy 2 '' '401 9'; must test "$?" = 1
        ''')

    def test_candidate_timeout_does_not_mean_gone(self):
        t, _ = self.shell(r'''
        proc 402 7 401 401; wait_candidate_health 402 2 7; must test "$?" = 2
        kill() { trace "signal $*"; proc 402 88 402 402; }; must stop_candidate 402 7
        must_not signal_ref TERM '402 7'
        ''')
        self.assertEqual([x for x in t if x.startswith('signal')], ['signal -TERM 402'])

    def test_lan_pending_is_not_reverted(self):
        for mode in ['on', 'off']:
            t, out = self.shell(r'''
            must admit_supervisor
            cmd_set() { trace "set $*"; }; sleep() { echo 999999 > "$D/clock"; }
            cmd_lan ''' + mode, 75)
            self.assertIn('PENDING:', out)
            self.assertEqual(sum(x.startswith('signal -USR1') for x in t), 1)
            self.assertEqual(sum(x.startswith('set ') for x in t), 1)

    def test_exact_loopback_and_ticker_fallback(self):
        self.shell(r'''
        must test "$(probe_host)" = 127.0.0.2; must test "$(probe_host 0.0.0.0)" = 127.0.0.1
        must test "$(probe_host ::)" = ::1
        SUP_REF='401 9'; run_detached() { must test "$#" = 5; must test "$1:$2:$3:$4:$5" = "setsid:sh:$SELF:_ticker:401 9"; }
        must start_ticker
        proc 401 9 401 401; rec "$SUPF" 401 9
        sleep() { proc 401 33 401 401; }; auto_update_tick() { nope foreign-ticker; }
        must cmd_ticker '401 9'; must test "$(cat "$TICKF")" = "$$ 20 $B"
        ''')

    def test_offline_rollback_holds_both_locks_through_restore(self):
        self.shell(r'''
        rollback_images
        # Observe the real journal and live bytes at the I/O barrier, including
        # the barrier *after* restore but before the intent changes to DONE.
        db_barrier() {
          must test -d "$D/held-lifecycle"; must test -d "$D/held-core"; must test -d "$D/held-update"
          if [ -f "$PENDDB" ] && [ "$(cat "$DBF")" = saved-main ] && [ ! -e "$DBF-shm" ] &&
             (db_read_phase && [ "$j_phase" = intent ]); then assert_intent || exit 82; trace restored; fi
        }
        (cmd_rollback --with-db); must test "$?" = 0; must grep -qx restored "$D/trace"
        must core_dir_valid "$ACTIVE" "$prior_sha"; must test "$(cat "$DBF")/$(cat "$DBF-wal")" = saved-main/saved-wal
        must_not db_exists "$DBF-shm"; must db_backup_valid "$source_sha"
        set -- "$HOMED"/.db-replaced.*; must test "$#" = 1
        must test "$(cat "$1/agent2api.db")/$(cat "$1/agent2api.db-wal")/$(cat "$1/agent2api.db-shm")" = live-main/live-wal/live-shm
        must_not db_exists "$PENDF"; must_not db_exists "$PENDDB"; must_not db_exists "$STAGE/core"
        for lock in lifecycle core update; do must_not test -d "$D/held-$lock"; done
        ''')

    def test_damaged_snapshot_cannot_stage_or_signal(self):
        self.shell(r'''
        rollback_images; proc 401 9 401 401; rec "$SUPF" 401 9
        proc 402 7 401 401; rec "$PIDF" 402 7; echo damaged > "$DBB/agent2api.db-wal"
        must_not db_backup_valid "$source_sha"; (cmd_rollback --with-db); must test "$?" = 1
        must assert_displaced_untouched; must_not db_exists "$PENDDB"; must_not db_exists "$PENDF"
        must_not db_exists "$BLOCKF"; must_not db_exists "$STAGE"; must_not grep -q '^signal' "$D/trace"
        ''')

    def test_writer_after_v2_publication_prevents_offline_consumption(self):
        self.shell(r'''
        rollback_images
        db_barrier() {
          if [ -f "$PENDDB" ] && [ ! -d "$P/499" ]; then
            must assert_intent; proc 499 12 499 499; must ln -s "$DBF-wal" "$P/499/fd/6"
          fi
        }
        finish_pending_transaction() { nope offline-consume; }; restore_db() { nope restore; }
        (cmd_rollback --with-db); must test "$?" = 1; must assert_intent; must assert_displaced_untouched
        must db_backup_valid "$source_sha"; must core_dir_valid "$STAGE/core" "$prior_sha"
        for lock in lifecycle core update; do must_not test -d "$D/held-$lock"; done
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_interrupted_stop_preserves_session_without_pidfiles(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 412 10 412 401
        kill() { trace "signal $*"; must test "$2" = 401; proc 401 9 401 401 Z
          # Simulate an old module removing its records before the session drains.
          rm -f "$SUPF" "$PIDF"; echo stopped > "$STATEF"; }
        sleep() { echo 9999 > "$D/clock"; }
        must_not cmd_stop; must test -f "$RUND/draining.sid"; must_not quiescent
        must_not cmd_start; must test -f "$STOPF"; must_not test -e "$SUPF"
        rm -rf "$P/412"; must cmd_stop; must_not test -e "$RUND/draining.sid"
        ''')

    def test_supervisor_rechecks_before_pending_db_work(self):
        self.shell(r'''
        rollback_images; must mkdir "$STAGE"; must install_core_dir "$PREV" "$STAGE/core"
        must db_begin_restore "$source_sha" "$STAGE/core"; must assert_intent; intent=$(cat "$PENDDB")
        # The first admission scan is clean. This is a consumable v2 intent:
        # ONLY the writer appearing between admission and core can block it.
        escape_cgroup() { proc 420 7 420 420; ln -s "$DBF" "$P/420/fd/5"; }
        start_ticker() { :; }; sup_nap() { touch "$STOPF"; }; apply_pending() { nope apply; }
        finish_pending_transaction() { nope consume; }; restore_db() { nope restore; }
        (cmd_supervise); must test "$?" = 1; must assert_intent; must test "$(cat "$PENDDB")" = "$intent"
        must assert_displaced_untouched; must test -s "$SUPF"; must_not db_exists "$PIDF"
        ''')

    def test_slow_restart_ready_after_old_deadline(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
        sleep() { must_not test -d "$D/held-lifecycle"; echo $(( $(cat "$D/clock") + 55000 )) > "$D/clock"
          proc 402 8 401 401; rec "$PIDF" 402 8; rec "$READYF" 402 8; }
        health() { [ "$(cat "$D/clock")" -ge 110000 ]; }
        must cmd_restart; must test "$(cat "$D/clock")" = 110000
        ''')

    def test_disabled_ticker_retries_busy_stop_and_never_signals_itself(self):
        self.shell(r'''
        MODDIR=$D/fake; mkdir "$MODDIR"; touch "$MODDIR/disable"
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
        tick=0; mkdir "$D/held-lifecycle"
        sleep() { must test "$1" = 60; tick=$((tick+1)); must test "$tick" -le 2
          must test "$(cat "$TICKF")" = "$$ 20 $B"; must_not db_exists "$STOPF"
          if [ "$tick" = 2 ]; then rmdir "$D/held-lifecycle"; fi; return 0; }
        kill() { must test -f "$STOPF"; case "$2" in 401|402) proc "$2" 1 401 401 Z;; *) nope wrong-generation;; esac; }
        must cmd_ticker '401 9'; must test "$tick" = 2; must test -f "$STOPF"; must_not db_exists "$TICKF"
        must test "$(cat "$STATEF")" = stopped
        ''')

    def test_ticker_survives_failed_settings_reload_until_manager_stop(self):
        self.shell(r'''
        MODDIR=$D/fake; mkdir "$MODDIR"; tick=0
        proc 401 9 401 401; rec "$SUPF" 401 9
        load_env() { exit 1; }; trim_logs() { nope invalid-settings; }
        sleep() {
          must test "$1" = 60; tick=$((tick+1)); must test "$tick" -le 11
          must test "$(cat "$TICKF")" = "$$ 20 $B"
          if [ "$tick" = 11 ]; then
            must grep -q '定时轮转日志失败' "$D/trace"; touch "$MODDIR/remove"
          fi
        }
        kill() { must test -f "$STOPF"; must test "$2" = 401; proc 401 9 401 401 Z; }
        must cmd_ticker '401 9'; must test "$tick" = 11
        must test "$(cat "$STATEF")" = stopped; must_not db_exists "$TICKF"
        must_not test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
        ''')

    def test_ticker_retries_initial_registration_only_for_same_supervisor(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; mkdir "$D/held-core"
        MODDIR=$D/fake; mkdir "$MODDIR"; n=0
        sleep() {
          n=$((n+1)); must test "$n" -le 2
          if [ "$n" = 1 ]; then
            must test "$1" = 5; must_not db_exists "$TICKF"; rmdir "$D/held-core"
          else
            must test "$1" = 60; must test "$(owned_ref "$TICKF")" = "$$ 20"
            touch "$MODDIR/remove"; proc 401 10 401 401; rec "$SUPF" 401 10
          fi
        }
        kill() { nope signal; }; must cmd_ticker '401 9'; must test "$n" = 2
        must_not db_exists "$STOPF"; must test "$(owned_ref "$SUPF")" = '401 10'
        # Also cover replacement after polling but before the stop acquires core.
        must_not cmd_stop '401 9' "$$ 20 $B"; must_not db_exists "$STOPF"
        ''')

    def test_supervisor_only_releases_a_held_wake_even_on_shell_exit(self):
        for mode in ('return', 'exit', 'never-held', 'already-released'):
            with self.subTest(mode=mode):
                trace, _ = self.shell('mode=' + mode + '\n' + r'''
                wake_unlock() { trace release; }
                supervisor_loop() {
                  [ "$mode" = never-held ] && return 7
                  _held_wake=1
                  case "$mode" in exit) exit 7;; already-released) supervisor_release_wake;; esac
                  return 7
                }
                trap 'supervisor_release_wake' EXIT; cmd_supervise
                ''', rc=7)
                self.assertEqual(trace.count('release'), int(mode != 'never-held'))

    def test_stopped_wake_recovery_requires_matching_owner_and_is_once_only(self):
        for owner, count in [('401 9', 1), ('401 8', 0), ('', 0)]:
            with self.subTest(owner=owner):
                trace, _ = self.shell(f'owner="{owner}"\n' + r'''
                proc 401 9 401 401; rec "$SUPF" 401 9
                [ -z "$owner" ] || echo "$owner $B" > "$RUND/wake.owner"
                kill() { must test "$2" = 401; proc 401 9 401 401 Z; }
                wake_unlock() { must test -d "$D/held-core"; trace release; }
                must cmd_stop; must cmd_stop
                ''')
                self.assertEqual(trace.count('release'), count)

    def test_wake_setting_cycles_and_owner_publication_failure(self):
        trace, _ = self.shell(r'''
        must admit_supervisor; _held_wake=0
        wake_lock() { trace acquire; }; wake_unlock() { trace release; }
        must supervisor_acquire_wake; must supervisor_acquire_wake
        must test "$(db_text "$RUND/wake.owner")" = "$$ 20 $B"
        must supervisor_release_wake; must_not db_exists "$RUND/wake.owner"
        must supervisor_release_wake; must supervisor_acquire_wake; must supervisor_release_wake
        mkdir "$RUND/wake.owner"; must_not supervisor_acquire_wake; must test "$_held_wake" = 0
        ''')
        self.assertEqual([x for x in trace if x in ('acquire', 'release')], ['acquire', 'release'] * 3)

    def test_ticker_can_stop_while_mocked_download_is_waiting(self):
        self.shell(r'''
        MODDIR=$D/fake; mkdir "$MODDIR"; A2A_BB=fixture
        proc 401 9 401 401; rec "$SUPF" 401 9; tick=0
        sh() {
          must test "$*" = "$SELF _auto_tick"; must test "$A2A_AUTO_SUP:$A2A_AUTO_TICK" = "401 9:$$ 20"
          touch "$D/downloading"; j=0
          while [ ! -e "$STOPF" ]; do j=$((j+1)); must test "$j" -lt 200; command sleep 0.01; done
          must_not auto_context_live; touch "$D/done"
        }
        sleep() {
          must test "$1" = 60; tick=$((tick+1)); must test "$tick" -le 2
          if [ "$tick" = 2 ]; then
            i=0; while [ ! -e "$D/downloading" ]; do i=$((i+1)); must test "$i" -lt 200; command sleep 0.01; done
            touch "$MODDIR/disable"
          fi
        }
        kill() { must test "$2" = 401; proc 401 9 401 401 Z; }
        must cmd_ticker '401 9'; command wait; must test -f "$D/done"; must test "$tick" = 2
        must test "$(cat "$STATEF")" = stopped
        ''')

    def test_delayed_release_check_respects_block_and_disabled_setting(self):
        self.shell(r'''
        MODDIR=$D/fake; mkdir "$MODDIR"; A2A_AUTO_UPDATE=2; A2A_UPDATE_CHANNEL=stable
        core_version() { echo 1.0.0; }; latest_read() { _LATEST_TAG=; _LATEST_AT=0; }
        refresh_latest() { _LATEST_TAG=v2.0.0; touch "$D/after"; }
        load_env() { if [ -f "$D/after" ] && [ "$op" = disable ]; then A2A_AUTO_UPDATE=0; fi; }
        sup_pid() { :; }; notify() { trace notify; }
        op=blocked; echo 2.0.0 > "$BLOCKF"; must auto_update_tick; must_not grep -qx notify "$D/trace"
        rm "$D/after" "$BLOCKF"; op=disable; must auto_update_tick; must_not grep -qx notify "$D/trace"
        A2A_AUTO_UPDATE=2; op=enabled; must auto_update_tick; must grep -qx notify "$D/trace"
        ''')

    def test_ticker_auto_context_is_tied_to_both_generations(self):
        self.shell(r'''
        MODDIR=$D/fake; mkdir "$MODDIR"; proc 401 9 401 401; rec "$SUPF" 401 9; proc 403 12 403 403; rec "$TICKF" 403 12
        A2A_AUTO_SUP='401 9'; A2A_AUTO_TICK='403 12'; must auto_context_live
        touch "$STOPF"; must_not auto_context_live; rm "$STOPF"
        proc 403 14 403 403; rec "$TICKF" 403 14; must_not auto_context_live
        A2A_AUTO_TICK='403 14'; must auto_context_live
        proc 401 10 401 401; rec "$SUPF" 401 10; must_not auto_context_live
        ''')

    def test_online_rollback_reports_pending_not_a_local_restore(self):
        self.shell(r'''
        proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
        rollback_images; finish_pending_transaction() { nope online-consume; }; restore_db() { nope online-restore; }
        sleep() { echo 999999 > "$D/clock"; }
        (cmd_rollback --with-db); must test "$?" = 75; must assert_intent; must assert_displaced_untouched
        must core_dir_valid "$STAGE/core" "$prior_sha"; must db_backup_valid "$source_sha"
        must grep -qx 'signal -TERM 402' "$D/trace"; must grep -qx 'signal -USR1 401' "$D/trace"
        must_not test -d "$D/held-update"; must_not test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
        ''')

    def test_update_rechecks_after_download(self):
        self.shell(r'''
        # Stub only release metadata/download/extraction and the loader; the
        # stage, checksums and sealed target are real and local to the fixture.
        release_tag_valid() { [ "$1" = v2.0.0 ]; }; ASSET=a.tgz
        echo inert-archive > "$D/archive"; asset_digest() { sha_of "$D/archive"; }; http_get() { cp "$D/archive" "$2"; }
        db_backup_preflight() { trace preflight-db; }; ld_check() { :; }
        tar() { mkdir "$STAGE/x/ui" && echo ui > "$STAGE/x/ui/index.html" && echo inert > "$STAGE/x/agent2api-server"; }
        bin_version() {
          if [ "$1" = "$STAGE/core/agent2api-server" ]; then proc 411 77 410 410; rec "$PIDF" 411 77; echo 2.0.0
          else echo 1.0.0; fi
        }
        (cmd_update v2.0.0 --force); must test "$?" = 1
        must test "$(grep -cx preflight-db "$D/trace")" = 1; must test -d "$STAGE/core"
        must_not test -e "$PENDF"; must_not test -e "$PENDDB"; must_not test -d "$D/held-update"
        ''')

    def test_auto_install_window_wraps_midnight_and_rejects_bad_clock(self):
        self.shell(r'''
        # Do not shadow the test clock in BusyBox ash, whose local variables
        # are dynamically visible to nested functions.
        date() { [ "$1" = +%H ] && echo "$mock_hour"; }
        A2A_AUTO_UPDATE_HOUR=23
        for mock_hour in 23 00 01; do must auto_install_window; done
        for mock_hour in 22 02 24 1 000 bad ''; do must_not auto_install_window; done
        A2A_AUTO_UPDATE_HOUR=8; mock_hour=08; must auto_install_window
        mock_hour=09; must auto_install_window; mock_hour=11; must_not auto_install_window
        date() { return 1; }; must_not auto_install_window
        ''')

    def test_publication_reloads_policy_and_version_under_lock(self):
        common = r'''
        MODDIR=$D/fake-module; mkdir "$MODDIR"
        ASSET=a.tgz; echo inert-archive > "$D/archive"; echo 1.0.0 > "$ACTIVE/VERSION"
        asset_digest() { sha_of "$D/archive"; }; ld_check() { :; }
        if [ "$scenario" = superseded ]; then
          proc 401 9 401 401; rec "$SUPF" 401 9; proc 403 12 403 403; rec "$TICKF" 403 12
          A2A_AUTO_SUP='401 9'; A2A_AUTO_TICK='403 12'
        fi
        http_get() { cp "$D/archive" "$2" && : > "$D/downloaded" || return 1
          case $scenario in
            disable|remove) touch "$MODDIR/$scenario";;
            superseded) proc 401 11 401 401; rec "$SUPF" 401 11;;
          esac; }
        tar() { mkdir "$STAGE/x/ui" && echo ui > "$STAGE/x/ui/index.html" && echo inert > "$STAGE/x/agent2api-server"; }
        refresh_latest() { _LATEST_TAG=v2.0.0-beta.1; }
        date() {
          if [ "$1" = +%H ]; then
            if [ "$scenario" = expired ] && [ -e "$D/downloaded" ]; then echo 03; else echo 01; fi
          else command date "$@"; fi
        }
        load_env() {
          A2A_AUTO_UPDATE=1; A2A_UPDATE_CHANNEL=beta; A2A_AUTO_UPDATE_HOUR=23
          if test -e "$D/downloaded" && test -d "$D/held-config"; then
            must test -d "$D/held-core"; must test -d "$D/held-lifecycle"; trace reload
            case "$scenario" in
              disabled) A2A_AUTO_UPDATE=0 ;; notify) A2A_AUTO_UPDATE=2 ;;
              stable|manual-latest|ui-stable|explicit) A2A_UPDATE_CHANNEL=stable ;;
              schedule) A2A_AUTO_UPDATE_HOUR=7 ;;
              ui-allowed) A2A_AUTO_UPDATE=0; A2A_AUTO_UPDATE_HOUR=11 ;;
              budget) A2A_DB_BACKUP_MAX_MB=0 ;;
            esac
          fi
        }
        bin_version() {
          if [ "$1" = "$STAGE/core/agent2api-server" ]; then
            case "$scenario" in
              blocked|ui-blocked|explicit) echo 2.0.0-beta.1 > "$BLOCKF" ;; bad-block) mkdir "$BLOCKF" ;;
              ui-malformed) echo 2.0.0-beta.0 > "$BLOCKF" ;;
              newer|manual-newer|forced) echo 3.0.0 > "$ACTIVE/VERSION" ;;
              unknown|ui-unknown) echo unknown > "$ACTIVE/VERSION" ;;
              wrong-binary) echo 2.0.0; return ;;
            esac
          fi
          cat "${1%/*}/VERSION"
        }
        db_backup_preflight() {
          if test -e "$D/downloaded"; then must test -d "$D/held-config"; trace precommit; fi
          [ "$A2A_DB_BACKUP_MAX_MB" -gt 0 ]
        }
        db_barrier() { must_not test -d "$D/held-config"; }
        apply_pending() {
          must test "$(cat "$PENDF")" = "$STAGE/core"; must_not test -d "$D/held-config"
          trace apply; cp "$STAGE/core/VERSION" "$ACTIVE/VERSION"
        }
        set -- v2.0.0-beta.1 --auto
        case "$scenario" in
          manual-newer|explicit) set -- v2.0.0-beta.1 ;; manual-latest) set -- latest ;;
          ui-*) set -- v2.0.0-beta.1 --ui ;;
          forced) set -- v2.0.0-beta.1 --force ;;
        esac
        (cmd_update "$@"); rc=$?
        must test -e "$D/downloaded"; must_not db_exists "$PENDF"; must_not db_exists "$PENDDB"
        for lock in config lifecycle core update; do must_not test -d "$D/held-$lock"; done
        case "$scenario" in
          budget) must test "$rc" = 1; must test -d "$STAGE/core" ;;
          wrong-binary|ui-stable|ui-blocked|ui-malformed|ui-unknown) must test "$rc" = 1; must_not db_exists "$STAGE" ;;
          *) must test "$rc" = 0; must_not db_exists "$STAGE" ;;
        esac
        '''
        applied = ('allowed', 'forced', 'ui-allowed', 'explicit')
        for condition in ('disable', 'remove', 'superseded', 'disabled', 'notify', 'stable', 'manual-latest', 'blocked', 'bad-block', 'newer',
                          'unknown', 'manual-newer', 'budget', 'wrong-binary', 'expired', 'schedule',
                          'ui-stable', 'ui-blocked', 'ui-malformed', 'ui-unknown', *applied):
            with self.subTest(condition=condition):
                trace, _ = self.shell('scenario=' + condition + '\n' + common)
                self.assertEqual(trace.count('reload'), int(condition != 'wrong-binary'))
                self.assertEqual(trace.count('precommit'), int(condition in ('budget', *applied)))
                self.assertEqual(trace.count('apply'), int(condition in applied))
                self.assertFalse(any(x.startswith('signal') for x in trace))


if __name__ == '__main__':
    unittest.main()
