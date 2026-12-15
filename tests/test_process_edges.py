"""Process edge cases in the production controller, using the lifecycle harness.

Only synthetic proc entries, private files, a fake clock and a local curl double.
No device procfs, signals, gateway binary, sockets, network or system DB.
"""
import json
import unittest

import test_lifecycle as fixture


# Enforce the transport boundary even if the controller changes its URL/flags.
SOCKETS = r'''
net=$P/402/net; fd=$P/402/fd; ref='402 7'; port=3065
proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
mkdir -p "$net" "$D/system/bin"; : > "$net/tcp"; : > "$net/tcp6"
addr4=0200007F; other4=0100007F; any4=00000000
any6=00000000000000000000000000000000; loop6=00000000000000000000000001000000
map=0000000000000000FFFF0000
row() { printf '0: %s:0BF9 0:0000 0A 0 0 0 0 0 %s\n' "$2" "$3" >> "$net/$1"; }
own() { ln -s "socket:[$1]" "$fd/$2"; }
bind() { echo "$ref $B|$1|$port|$port" > "$LIVEF"; }
check_port() { gateway_owns_port "$ref" "$port" "$1"; must test "$?" = "$2"; }
check_http() { health 3 '' "$ref"; must test "$?" = "$1"; }
cat > "$D/system/bin/curl" <<'DOUBLE'
#!/bin/sh
for url do :; done
case "$url" in 'http://127.0.0.2:3065/health'|'http://127.0.0.1:3065/health'|'http://[::1]:3065/health') ;;
  *) printf 'FORBIDDEN URL %s\n' "$url" >> "$D/trace"; exit 96;; esac
printf 'probe %s\n' "$url" >> "$D/trace"
case "$url" in *'[::1]'*) CODE=${V6_CODE:-${CODE:-200}};; esac
if [ -f "$D/exit-at-http" ]; then
  # Child disappears AFTER the transport chose its response but BEFORE the
  # controller validates socket ownership a second time.
  read -r pid birth boot < "$R_GATEWAY" || exit 92
  printf '%s (fixture) Z 1 401 401 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' "$pid" "$birth" > "$P/$pid/stat" || exit 93
fi
printf %s "${CODE:-200}"; exit "${CURL_RC:-0}"
DOUBLE
chmod 0700 "$D/system/bin/curl"; bind 127.0.0.2
'''


class ProcessEdges(unittest.TestCase):
    shell = fixture.Lifecycle.shell  # Share the isolation, not its test cases.

    def test_disjoint_binds_and_other_ports_are_not_responders(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 37 7; row tcp "$other4" 38
        row tcp6 "$loop6" 39; row tcp6 "$map$other4" 40
        echo '1: 0200007F:0BFA 0:0000 0A 0 0 0 0 0 99' >> "$net/tcp"
        check_port 127.0.0.2 0; check_http 0; must wait_candidate_health 402 2 7
        # Native IPv6 loopback is disjoint even from the IPv4 wildcard.
        bind ::1; own 39 8; row tcp "$any4" 41; check_port ::1 0; check_http 0
        ''')

    def test_all_potential_responders_must_be_owned(self):
        for table, addr in [('tcp', '$addr4'), ('tcp', '$any4'), ('tcp6', '$any6'),
                            ('tcp6', '$map$addr4'), ('tcp6', '$map$any4')]:
            with self.subTest(table=table, addr=addr):
                self.shell(SOCKETS + f'row {table} "{addr}" 38\n' + r'''
                row tcp "$addr4" 37; own 37 7; check_port 127.0.0.2 3; check_http 3
                own 38 8; check_port 127.0.0.2 0; check_http 0
                ''')

    def test_no_inferred_wildcard_or_dual_stack_bind(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 37 7; must_not gateway_owns_port "$ref" "$port" 0.0.0.0
        row tcp6 "$any6" 38; own 38 8; must_not gateway_owns_port "$ref" "$port" 0.0.0.0
        bind ::; row tcp "$other4" 39; check_port :: 3; check_http 3
        own 39 9; check_port :: 0; check_http 0
        ''')

    def test_ipv4_fallback_cannot_infer_v6only_flag(self):
        self.shell(SOCKETS + r'''
        bind ::; V6_CODE=503; export V6_CODE; row tcp6 "$any6" 37; own 37 7
        check_http 3; must grep -Fqx 'probe http://[::1]:3065/health' "$D/trace"
        must grep -Fqx 'probe http://127.0.0.1:3065/health' "$D/trace"
        row tcp "$other4" 38; check_http 3; own 38 8; check_http 0
        ''')

    def test_owner_must_bracket_the_successful_transfer(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 99 7
        # The correct socket only appears in this child's fd table after curl.
        # The first 200 cannot be assigned retroactively; a fresh probe can.
        readlink() {
          if [ "$1" = "$fd/7" ] && grep -q '^probe ' "$D/trace"; then printf 'socket:[37]\n'
          else command readlink "$@"; fi
        }
        check_http 3; check_http 0
        ''')

    def test_positive_http_requires_successful_complete_transfer(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 37 7; check_http 0
        CURL_RC=18; export CURL_RC; check_http 1; wait_candidate_health 402 2 7; must test "$?" = 2
        CURL_RC=0; CODE=503; export CODE; check_http 1
        ''')

    def test_unknown_net_table_fd_listing_and_readlink_are_not_foreign(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 99 7; check_port 127.0.0.2 1; check_http 1
        # Simulate withheld observations without relying on chmod under uid 0.
        readlink() { [ "$1" != "$fd/7" ] && command readlink "$@"; }; check_http 3; unset -f readlink
        mv "$fd" "$D/fd"; check_http 3; mv "$D/fd" "$fd"; own 37 8
        rm "$net/tcp6"; mkdir "$net/tcp6"; check_http 3; rmdir "$net/tcp6"; check_http 0
        echo 'truncated listener data' > "$net/tcp6"; check_http 3; rm "$net/tcp6"
        mv "$net" "$D/net"; check_http 3; wait_candidate_health 402 2 7; must test "$?" = 3
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_unknown_can_become_verified_but_not_if_generation_changes(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; mv "$fd" "$D/fd"
        sleep() { mv "$D/fd" "$fd"; own 37 7; echo 1000 > "$D/clock"; }
        must wait_candidate_health 402 2 7
        readlink() { if [ "$1" = "$fd/7" ]; then proc 402 77 401 401; rec "$PIDF" 402 77; fi; command readlink "$@"; }
        must_not health 3 '' "$ref"
        ''')

    def test_unobservable_responding_launch_not_killed_promoted_or_rolled_back(self):
        # The background shell exits immediately. Its $! is used ONLY as a key
        # in the synthetic proc tree; wait/kill never target a real process.
        self.shell(SOCKETS + r'''
        rm -rf "$P/401" "$P/402"; rm -f "$PIDF" "$SUPF" "$LIVEF"; rollback_images
        sync_core() { :; }; backup_db_for() { :; }; escape_cgroup() { :; }; start_ticker() { :; }
        trim_logs() { :; }; log_begin_launch() { echo fixture; }; write_etc() { :; }
        registered_gateway() { :; }; child_start() { proc "$1" 7 $$ $$ S child $$; echo 7; }
        sleep() { echo 200000 > "$D/clock"; if [ "$1" = 1 ]; then proc "$GW" 7 $$ $$ Z; fi; }
        stop_candidate() { nope stop-unverified; }
        snapshot_good() { nope snapshot; }; mark_core_healthy() { nope mark; }; auto_rollback() { nope rollback; }
        finish_pending_transaction() { nope consume; }; log_failure_reason() { echo schema; }
        wait() { must test "$1" = "$GW"; trace unsolicited-exit; proc "$GW" 7 $$ $$ Z; return 23; }
        sup_nap() { touch "$STOPF"; }
        must cmd_supervise; must grep -qx unsolicited-exit "$D/trace"; must grep -q '^probe ' "$D/trace"
        must_not grep -q '^signal' "$D/trace"; must assert_displaced_untouched; must_not db_exists "$PENDDB"
        must launch_unverified "$source_sha"; must_not core_was_healthy "$source_sha"
        ''')

    def test_unreadable_birth_during_readiness_is_not_a_definite_exit(self):
        self.shell(SOCKETS + r'''
        echo incomplete > "$P/402/stat"
        wait_candidate_health 402 2 7; must test "$?" = 3
        proc 402 7 401 401 Z
        wait_candidate_health 402 2 7; must test "$?" = 1
        ''')

    def test_positive_response_racing_exit_preserves_launch_guard(self):
        self.shell(SOCKETS + r'''
        health() { proc 402 7 401 401 Z; return 0; }
        wait_candidate_health 402 2 7; must test "$?" = 3
        ''')

    def test_exit_in_transport_never_releases_the_first_launch_guard(self):
        self.shell(SOCKETS + r'''
        row tcp "$addr4" 37; own 37 7; check_port 127.0.0.2 0
        rollback_images; R_GATEWAY=$PIDF; export R_GATEWAY; touch "$D/exit-at-http"
        must guard_first_launch "$source_sha"
        result=0; wait_candidate_health 402 2 7 || result=$?
        must test "$result" = 3; must ref_gone "$ref"; must grep -q '^probe ' "$D/trace"
        rm "$PIDF"; must release_failed_launch "$source_sha" "$result" 23
        # Simulate another supervisor's later, conclusively failed attempt.
        must guard_first_launch "$source_sha"; must release_failed_launch "$source_sha" 1 23
        must launch_unverified "$source_sha"; must_not core_was_healthy "$source_sha"
        must assert_displaced_untouched
        ''')

    def test_three_transport_exits_cannot_erase_an_earlier_success(self):
        # Run the entire supervisor + reap loop. Only the local transport double
        # causes the simulated exit. The negative control must still reach the
        # recovery decision on the third unambiguously failed launch.
        for first, expected in ((200, 0), (503, 1)):
            with self.subTest(first=first):
                trace, _ = self.shell(SOCKETS + f'CODE={first}\n' + r'''
                rm -rf "$P/401" "$P/402"; rm -f "$PIDF" "$SUPF" "$LIVEF"; rollback_images
                R_GATEWAY=$PIDF; export R_GATEWAY CODE; touch "$D/exit-at-http"
                sync_core() { :; }; backup_db_for() { :; }; escape_cgroup() { :; }; start_ticker() { :; }
                trim_logs() { :; }; log_begin_launch() { echo fixture; }; write_etc() { :; }
                registered_gateway() { :; }; log_failure_reason() { echo crash; }
                child_start() {
                  proc "$1" 7 $$ $$ S child $$; net=$P/$1/net; fd=$P/$1/fd
                  must mkdir -p "$net"; row tcp "$addr4" 37; own 37 7; echo 7
                }
                snapshot_good() { nope snapshot; }; stop_candidate() { nope kill; }
                auto_rollback() { trace recover; must_not launch_unverified "$source_sha"; }
                wait() { must ref_gone "$GW $_gw_id"; trace exit23; return 23; }
                rounds=0
                sup_nap() {
                  rounds=$((rounds+1)); CODE=503; must test "$rounds" -le 3
                  if [ "$rounds" = 3 ]; then touch "$STOPF"; fi
                }
                must cmd_supervise; must test "$rounds" = 3; must_not db_exists "$READYF"
                must_not core_was_healthy "$source_sha"; must assert_displaced_untouched
                ''')
                self.assertEqual(trace.count('exit23'), 3)
                self.assertEqual(sum(line.startswith('probe ') for line in trace), 3)
                self.assertEqual(trace.count('recover'), expected)

    def test_repeated_conflicts_can_recover_on_new_port_without_lifting_db_guard(self):
        for inherited in (0, 1):
            with self.subTest(inherited=inherited):
                trace, output = self.shell(f'inherited={inherited}\n' + r'''
                rollback_images; rounds=0
                if [ "$inherited" = 1 ]; then must guard_first_launch "$source_sha"; fi
                notify() { must_not db_exists "$PIDF"; trace "notice $1"; }
                sync_core() { :; }; backup_db_for() { :; }; escape_cgroup() { :; }; start_ticker() { :; }
                trim_logs() { :; }; write_etc() { :; }; registered_gateway() { :; }
                log_begin_launch() { touch "$LOG"; stat -c '%d:%i:%s' "$LOG"; }
                child_start() { proc "$1" 7 $$ $$ S child $$; echo 7; }
                load_env() { if [ "$rounds" = 3 ]; then AGENT2API_PROXY_PORT=3071; fi; }
                health() {
                  must test "$3" = "$GW 7"
                  if [ "$AGENT2API_PROXY_PORT" = 3065 ]; then
                    echo '网关启动失败：端口 3065' >> "$LOG"; proc "$GW" 7 $$ $$ Z; return 1
                  fi
                  must test "$AGENT2API_PROXY_PORT" = 3071
                }
                gateway_owns_port() { must test "$2" = 3071; }
                stop_candidate() { nope kill; }; auto_rollback() { nope rollback; }
                snapshot_good() { must supervisor_ready "$GW 7"; trace promoted; ( cmd_status_json ); }
                wait() {
                  if [ "$rounds" = 3 ]; then
                    must core_was_healthy "$source_sha"; proc "$GW" 7 $$ $$ Z; touch "$STOPF"; return 0
                  fi
                  must ref_gone "$GW 7"; return 23
                }
                sup_nap() {
                  rounds=$((rounds+1)); must test "$rounds" -le 3; must test "$1" = "$((1 << rounds))"
                  must_not db_exists "$PIDF"; must_not db_exists "$READYF"
                  if [ "$inherited" = 1 ]; then must launch_unverified "$source_sha"; fi
                  ( cmd_status_json )
                }
                must cmd_supervise; must test "$rounds" = 3; must assert_displaced_untouched
                ''')
                states = [json.loads(line) for line in output.splitlines()]
                self.assertEqual(len(states), 4)
                for s in states[:3]:
                    self.assertEqual((s['state_reason'], s['health_state'], s['live_port']), ('port_conflict', 'inactive', ''))
                    self.assertTrue(s['running'] and not s['live_listener_known'])
                self.assertEqual((states[-1]['health_state'], states[-1]['live_port']), ('passed', '3071'))
                self.assertEqual(trace.count('promoted'), 1)
                self.assertEqual(sum(t.startswith('notice ') and '3065' in t for t in trace), 1)

    def test_late_ready_and_failed_ready_publication_reprobe_only_the_same_child(self):
        for mode in ('late', 'write-failure', 'read-failure', 'stop', 'replacement'):
            with self.subTest(mode=mode):
                self.shell('mode=' + mode + '\n' + r'''
                rollback_images; sync_core() { :; }; backup_db_for() { :; }; escape_cgroup() { :; }; start_ticker() { :; }
                trim_logs() { :; }; log_begin_launch() { echo fixture; }; write_etc() { :; }
                registered_gateway() { :; }; child_start() { proc "$1" 7 $$ $$ S child $$; echo 7; }
                wait_candidate_health() {
                  if [ "$mode" = write-failure ]; then mkdir "$READYF"; return 0; fi
                  return 3
                }
                n=0; health() { must test "$3" = "$GW 7"; trace retry; return 0; }
                sleep() {
                  must test "$1" = 1; n=$((n+1)); must test "$n" -le 20
                  case "$mode:$n" in
                    stop:1) touch "$STOPF";; replacement:1) proc "$GW" 9 $$ $$;;
                    write-failure:1) rmdir "$READYF";;
                    read-failure:10) mv "$PIDF" "$D/unreadable";;
                    read-failure:11) mv "$D/unreadable" "$PIDF";;
                  esac
                }
                stop_candidate() { nope stop-unverified; }; auto_rollback() { nope rollback; }
                snapshot_good() { must supervisor_ready "$GW 7"; trace promote; }
                wait() { must test "$1" = "$GW"; proc "$GW" 7 $$ $$ Z; touch "$STOPF"; return 23; }
                must cmd_supervise
                case "$mode" in read-failure) must test "$n" = 20;; stop|replacement) must test "$n" = 1;; *) must test "$n" = 10;; esac
                case "$mode" in
                  late|write-failure|read-failure) must grep -qx retry "$D/trace"; must grep -qx promote "$D/trace"; must core_was_healthy "$source_sha";;
                  *) must_not grep -Eq '^(retry|promote)$' "$D/trace"; must launch_unverified "$source_sha"; must_not db_exists "$READYF";;
                esac
                ''')

    def test_legacy_alias_needs_same_inode_exact_argv_and_session(self):
        self.shell(r'''
        proc 401 9 401 401; echo 401 > "$SUPF"; proc 402 7 401 401; echo 402 > "$PIDF"
        : > "$ACTIVE/agent2api-server"; : > "$LD"; mkdir "$D/alias"
        for target in "$ACTIVE/agent2api-server" "$LD"; do
          f=${target##*/}; ln "$target" "$D/alias/$f"; ln -s "$D/alias/$f" "$P/402/exe"
          if [ "$target" = "$LD" ]; then set -- "$LD" --library-path "$LIB" "$ACTIVE/agent2api-server"
          else set -- "$target"; fi
          printf '%s\0' "$@" > "$P/402/cmdline"; must test "$(owned_ref "$PIDF")" = '402 7'
          printf '%s\0' "$@" extra > "$P/402/cmdline"; must_not owned_ref "$PIDF"
          proc 402 7 499 499; printf '%s\0' "$@" > "$P/402/cmdline"; must_not owned_ref "$PIDF"
          proc 402 7 401 401; printf '%s\0' "$@" > "$P/402/cmdline"
          rm "$D/alias/$f"; cp "$target" "$D/alias/$f"; must_not owned_ref "$PIDF"; rm "$P/402/exe"
        done
        ''')

    def test_child_requires_exact_regular_complete_record(self):
        self.shell(r'''
        must admit_supervisor; proc 420 7 $$ $$ S child $$; rm "$P/self"; ln -s 420 "$P/self"
        expected="420 7 $B"; launch_gateway() { nope unpublished; }; sleep() { touch "$STOPF"; }
        for shape in bare short nul multiline blank symlink stale; do
          rm -f "$PIDF" "$STOPF"
          case $shape in bare) echo 420;; short) printf %s "$expected";; nul) printf '%s\0\n' "$expected";;
            multiline) printf '%s\nx\n' "$expected";; blank) printf '%s\n\n' "$expected";;
            symlink) echo "$expected" > "$D/ref"; ln -s "$D/ref" "$PIDF";; stale) echo "420 7 00000000-0000-0000-0000-000000000001";; esac > "$D/tmpref"
          [ "$shape" = symlink ] || mv "$D/tmpref" "$PIDF"
          must_not registered_gateway fixture
        done
        rm -f "$PIDF" "$STOPF"; rec "$PIDF" 420 7; launch_gateway() { return 37; }
        registered_gateway fixture; must test "$?" = 37
        ''')

    def test_similar_launcher_does_not_exempt_fds_or_session(self):
        self.shell(r'''
        echo fixture > "$DBF-wal"; proc 490 18 490 490 S sh; mkdir -p "$D/other/libexec"
        : > "$D/other/libexec/launch.sh"; printf '%s\0' sh "$D/other/libexec/launch.sh" > "$P/490/cmdline"
        must quiescent; writers_quiet '' 490; must test "$?" = 1
        ln -s "$DBF-wal" "$P/490/fd/4"; writers_quiet ''; must test "$?" = 1
        rm -r "$P/490/fd"; writers_quiet ''; must test "$?" = 3; must_not quiescent
        mkdir "$P/490/fd"; ls() { [ "$2" != "$P/490/fd" ] && command ls "$@"; }
        writers_quiet ''; must test "$?" = 3; unset -f ls
        ln -s "$D/unobservable" "$P/490/fd/4"; writers_quiet ''; must test "$?" = 3
        rm "$P/490/fd/4"; printf '%s\0' sh "$MODDIR/libexec/launch.sh" > "$P/490/cmdline"
        writers_quiet ''; must test "$?" = 1; must_not quiescent
        ''')


if __name__ == '__main__':
    unittest.main()
