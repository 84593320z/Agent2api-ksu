"""Replay fd-number reuse in the lifecycle harness's synthetic proc tree."""
import unittest

import test_lifecycle as t


# Keep the real parser. Interpose a deterministic event at the next reading of
# this worker's generation, after its initially readable descriptors were seen.
STAT = t.FUNCTIONS[t.FUNCTIONS.index('lock_read_stat() {'):t.FUNCTIONS.index('valid_pid() {')]
BETWEEN = STAT.replace('lock_read_stat() {', 'original_read_stat() {', 1) + r'''
lock_read_stat() {
  if [ "$1" = "$worker" ]; then
    observations=$((observations + 1))
    if [ "$observations" = 2 ]; then
      trace "between $event"
      case "$event" in
        new) must ln -s "$DBF-wal" "$fd_dir/8" ;;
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
scan() {
  arm "$1" "$2"
  rc=0; quiescent || rc=$?
  must test "$rc" = "$3"; must test -f "$D/relisted"
}
'''


class FdChurn(unittest.TestCase):
    shell = t.Lifecycle.shell

    def test_reused_number_is_classified_by_current_inode(self):
        self.shell(CHURN + r'''
        for miss in nonlink dangling; do
          scan "$miss" closed 0
          scan "$miss" "$D/other" 0
          for file in "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal" "$D/alias"; do
            scan "$miss" "$file" 1
          done
        done
        ''')

    def test_incomplete_observations_remain_unknown(self):
        self.shell(CHURN + r'''
        scan nonlink unchanged 3
        scan dangling unchanged 3
        scan nonlink generation 3
        scan dangling denied 3
        scan empty denied 3
        scan empty "$D/other" 0  # one complete retry proves only an unrelated FD remains
        ''')

    def test_failed_identity_lookup_is_not_a_mismatch(self):
        self.shell(CHURN + r'''
        stat() {
          for arg do
            if [ "$arg" = "$blocked" ]; then trace "denied $arg"; return 1; fi
          done
          command stat "$@"
        }
        for blocked in "$slot" "$DBF-wal"; do
          scan nonlink "$D/other" 3
          must grep -Fxq "denied $blocked" "$D/trace"
        done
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
