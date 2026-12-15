"""Replay FD reuse and DB-family changes in the synthetic lifecycle proc tree."""
import unittest

import test_lifecycle as t


# Keep the real parser. Interpose a deterministic event at the next reading of
# this worker's generation, after its initially readable descriptors were seen.
STAT = t.FUNCTIONS[t.FUNCTIONS.index('lock_read_stat() {'):t.FUNCTIONS.index('valid_pid() {')]
BETWEEN = STAT.replace('lock_read_stat() {', 'original_read_stat() {', 1) + r'''
lock_read_stat() {
  if [ "$1" = "$worker" ]; then
    observations=$((observations + 1))
    if [ "$observations" = "${when:-2}" ] || [ "$event" = changing ]; then
      trace "between $event"
      case "$event" in
        new) must ln -s "$DBF-wal" "$fd_dir/8" ;;
        late) : > "$DBF-wal"; must ln -s "$DBF-wal" "$fd_dir/8" ;;
        remove) must rm "$member" ;;
        replace) echo fixture > "$D/staged"; must mv "$D/staged" "$member" ;;
        relocate) must mv "$DBF-wal" "$DBF-shm" ;;
        changing) must mv "$DBF-wal" "$D/retired-$observations"; : > "$DBF-wal" ;;
        reuse) must ln -sf "$D/alias" "$slot" ;;
        second) must ln -sf "$D/missing" "$slot" ;;
        unrelated) must ln -s "$D/other" "$fd_dir/8" ;;
        generation) must proc "$worker" 33 "$worker" "$worker" ;;
      esac
    fi
  fi
  original_read_stat "$@"
}
stable() {
  arm empty unchanged; observations=0
  must rm -f "$fd_dir/8"; must ln -s "$D/other" "$slot"
}
'''


CHURN = r'''
worker=$(( $$ + 900 )); fd_dir=$P/$worker/fd; slot=$fd_dir/7
for path in "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal" "$D/other"; do echo fixture > "$path"; done
must ln "$DBF-wal" "$D/alias"
echo stopped > "$STATEF"; : > "$STOPF"

# A regular file gives glob a number but fails -L; a dangling link passes
# -L but fails -e. Change only this worker's slot at the directory recheck.
arm() {
  trace "arm $*"
  must proc "$worker" 32 "$worker" "$worker"
  must rm -f "$slot" "$D/relisted"
  case "$1" in
    nonlink) : > "$slot" ;;
    dangling) must ln -s "$D/missing" "$slot" ;;
    empty) : ;;
  esac
  replacement=$2
}
ls() {
  if [ "$2" = "$fd_dir" ]; then
    : > "$D/relisted"
    case "$replacement" in
      denied) return 1 ;;
      unchanged) : ;;
      closed) must rm -f "$slot" ;;
      generation) must proc "$worker" 33 "$worker" "$worker"; must ln -sf "$D/other" "$slot" ;;
      *) must ln -sf "$replacement" "$slot" ;;
    esac
  fi
  command ls "$@"
}
observe() {
  local rc=0
  quiescent || rc=$?
  must test "$rc:$_quiet_reason" = "$1"
}
scan() {
  arm "$1" "$2"; observe "$3"; must test -f "$D/relisted"
}
'''


# Do not intercept the initial family snapshot: exercise the actual FD retry.
DENY_ON_RELIST = r'''
stat() {
  if [ -f "$D/relisted" ]; then
    for arg do
      if [ "$arg" = "$blocked" ]; then trace "denied $arg"; return 1; fi
    done
  fi
  command stat "$@"
}
'''


class FdChurn(unittest.TestCase):
    shell = t.Lifecycle.shell

    def test_reused_number_is_classified_by_current_inode(self):
        self.shell(CHURN + r'''
        for miss in nonlink dangling; do
          scan "$miss" closed 0:
          scan "$miss" "$D/other" 0:
          for file in "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal" "$D/alias"; do
            scan "$miss" "$file" 1:db_open
          done
        done
        ''')

    def test_incomplete_observations_remain_unknown(self):
        self.shell(CHURN + r'''
        scan nonlink unchanged 3:fd_target
        scan dangling denied 3:fd_list
        scan empty denied 3:fd_list
        scan empty "$D/other" 0:  # one complete retry proves only an unrelated FD remains
        ''')

    def test_recovered_slot_can_be_verified_by_a_complete_retry(self):
        self.shell(CHURN + DENY_ON_RELIST + r'''
        # External stat still fails, but the new symlink is now readable by -ef.
        blocked=$slot; scan nonlink "$D/other" 0:
        must grep -Fxq "denied $slot" "$D/trace"
        must test "$slot" -ef "$D/other"
        ''')

    def test_complete_retry_still_detects_an_open_wal_alias(self):
        self.shell(CHURN + DENY_ON_RELIST + r'''
        blocked=$slot; scan nonlink "$D/alias" 1:db_open
        must grep -Fxq "denied $slot" "$D/trace"
        ''')

    def test_persistently_unreadable_slot_exhausts_bounded_retries(self):
        self.shell(CHURN + DENY_ON_RELIST + r'''
        blocked=$slot; scan dangling unchanged 3:fd_target
        attempts=$(grep -Fxc "denied $slot" "$D/trace")
        must test "$attempts" -gt 3; must test "$attempts" -le 12
        ''')

    def test_db_identity_failure_on_relist_is_not_retried(self):
        self.shell(CHURN + DENY_ON_RELIST + r'''
        blocked=$DBF-wal; scan nonlink "$D/other" 3:db_identity
        must test "$(grep -Fxc "denied $blocked" "$D/trace")" = 1
        ''')

    def test_changed_generation_on_relist_is_not_followed(self):
        self.shell(CHURN + r'''
        scan nonlink generation 3:proc_changed
        ''')

    def test_new_descriptor_for_an_existing_wal_is_positive_evidence(self):
        self.shell(CHURN + BETWEEN + r'''
        event=new; stable; observe 1:db_open
        must grep -Fxq 'between new' "$D/trace"
        ''')

    def test_first_scan_rejects_a_late_wal_even_without_an_open_main_db(self):
        for initially_empty in (False, True):
            with self.subTest(initially_empty=initially_empty):
                # Without a family there is no FD pass. Interpose on the worker's
                # first generation read instead of between the two passes.
                setup = 'must rm "$DBF" "$DBF-shm" "$DBF-journal"; when=1\n' if initially_empty else ''
                self.shell(CHURN + BETWEEN + setup + r'''
                event=late; stable; must rm "$DBF-wal"
                observe 3:db_changed
                must grep -Fxq 'between late' "$D/trace"
                observe 1:db_open
                ''')

    def test_removal_or_same_name_replacement_invalidates_a_negative_scan(self):
        for event in ('remove', 'replace'):
            for suffix in ('', '-wal', '-shm', '-journal'):
                with self.subTest(event=event, suffix=suffix):
                    self.shell(CHURN + BETWEEN + f'event={event}; member="$DBF{suffix}"\n' + r'''
                    stable; observe 3:db_changed
                    must grep -Fxq "between $event" "$D/trace"
                    observe 0:
                    ''')

    def test_member_presence_matters_even_when_ordered_inodes_are_identical(self):
        self.shell(CHURN + BETWEEN + r'''
        event=relocate; stable; must rm "$DBF-shm"
        observe 3:db_changed; must test "$DBF-shm" -ef "$D/alias"
        ''')

    def test_continuous_db_churn_does_not_repeat_the_whole_scan(self):
        self.shell(CHURN + BETWEEN + r'''
        event=changing; stable; observe 3:db_changed
        must test "$observations" = 3  # worker generation + two FD passes
        ''')

    def test_snapshot_requires_an_identity_for_every_path_at_both_ends(self):
        for failure in ('denied', 'partial', 'malformed'):
            for phase in ('before', 'after'):
                with self.subTest(failure=failure, phase=phase):
                    self.shell(CHURN + BETWEEN + f'failure={failure}; phase={phase}\n' + r'''
                    event=unrelated; stable
                    stat() {
                      if [ "$2" = '%d:%i' ] && { [ "$phase" = before ] || [ "$observations" -gt 0 ]; }; then
                        trace "injected $failure"
                        case $failure in
                          denied) return 1 ;;
                          partial) printf '1:2\n' ;;
                          malformed) printf '1:2\n1:3\n1:4\n1:x\n' ;;
                        esac
                      else command stat "$@"; fi
                    }
                    observe 3:db_identity
                    must grep -Fxq "injected $failure" "$D/trace"
                    ''')

    def test_device_change_alone_invalidates_the_two_batched_snapshots(self):
        self.shell(CHURN + BETWEEN + r'''
        event=unrelated; stable
        stat() {
          if [ "$2" = '%d:%i' ]; then
            trace "batch $#"; shift 2
            for path do printf '%s:42\n' "$observations"; done
          else command stat "$@"; fi
        }
        observe 3:db_changed
        must test "$(grep -c '^batch ' "$D/trace")" = 2
        must test "$(grep -c '^batch 6$' "$D/trace")" = 2
        ''')

    def test_status_budget_expires_inside_a_large_fd_table_not_on_start(self):
        self.shell(CHURN + r'''
        arm empty unchanged
        must python3 -c 'import os, sys
for n in range(1024): os.symlink(sys.argv[1], sys.argv[2] + "/1" + str(n))' "$D/other" "$fd_dir"
        must ln -s "$DBF" "$fd_dir/9"
        checks=0
        status_budget_ok() { must test "$1" = 6789; checks=$((checks+1)); [ "$checks" = 1 ]; }
        _status_deadline=6789; observe 3:status_timeout
        unset _status_deadline; rc=0; start_quiet || rc=$?
        must test "$rc:$_quiet_reason" = 1:db_open; must test "$checks" = 2
        ''')

    def test_status_budget_also_covers_processes_when_no_db_exists(self):
        self.shell(CHURN + r'''
        must rm "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal"
        n=4000
        while [ "$n" -lt 4040 ]; do must proc "$n" 17 "$n" "$n"; n=$((n+1)); done
        must proc 9000 17 9000 9000 S agent2api-serve
        checks=0
        status_budget_ok() { checks=$((checks+1)); [ "$checks" = 1 ]; }
        _status_deadline=6789; observe 3:status_timeout
        unset _status_deadline; observe 1:old_session
        must test "$checks" = 2
        ''')

    def test_readable_first_pass_rechecks_new_and_reused_numbers(self):
        self.shell(CHURN + BETWEEN + r'''
        mkdirs() { nope initialize; }; start_detached() { nope detach; }
        for event in new reuse generation unrelated; do
          stable; status_observe
          case "$event" in
            new|reuse) must test "$_state:$_state_reason" = unknown:db_open ;;
            generation) must test "$_state:$_state_reason" = unknown:proc_changed ;;
            unrelated) must test "$_state:$_state_reason" = stopped: ;;
          esac
          must grep -Fxq "between $event" "$D/trace"
          must_not test -f "$D/relisted"  # no external ls for a readable table
          [ "$event" != unrelated ] || continue
          stable; must_not cmd_start; must test -f "$STOPF"
        done
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_second_pass_recheck_finds_database_on_a_new_descriptor(self):
        self.shell(CHURN + BETWEEN + r'''
        # The first pass is readable. The second one has a disappearing slot;
        # a different slot opens the WAL only when the directory is re-listed.
        event=second; stable
        ls() {
          if [ "$2" = "$fd_dir" ]; then
            must ln -sf "$D/other" "$slot"; must ln -sf "$DBF-wal" "$fd_dir/8"
          fi
          command ls "$@"
        }
        rc=0; quiescent || rc=$?
        must test "$rc" = 1; must test "$_quiet_reason" = db_open
        ''')

    def test_status_and_start_each_observe_the_race(self):
        self.shell(CHURN + r'''
        mkdirs() { nope initialize; }; start_detached() { nope detach; }
        arm nonlink "$D/other"; status_observe; must test "$_state" = stopped
        for target in "$D/alias" denied; do
          arm dangling "$target"; status_observe; must test "$_state" = unknown
          arm dangling "$target"; must_not cmd_start
          must test -f "$D/relisted"; must test -f "$STOPF"
        done
        must_not grep -q '^signal' "$D/trace"
        ''')


if __name__ == '__main__':
    unittest.main()
