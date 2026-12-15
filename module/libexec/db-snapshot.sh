# Sourced by agent2api-ctl. Snapshot/restore writers are serialized by the core lock.
# Only the caller establishes writer quiescence; a live preflight is NOT a commit check.
# Trust boundary: fixed module-private (0700) roots, one writer under the core lock,
# working local rename/sync and no hostile root changing names between checks.
# Checksums detect torn or mispaired files, not malicious rewrites of the journal.
db_exists() { [ -e "$1" ] || [ -L "$1" ]; }
db_file() { [ -f "$1" ] && [ ! -L "$1" ]; }
db_dir() { [ -d "$1" ] && [ ! -L "$1" ] && [ -r "$1" ] && [ -x "$1" ]; }
db_digest() { [ "${#1}" = 64 ] && case $1 in *[!0-9a-f]*) false;; *) true;; esac; }
db_uint() { case $1 in ''|*[!0-9]*|0[0-9]*) return 1;; esac; [ "${#1}" -le 16 ]; }
db_roots() { staging_dirs_valid && db_dir "$HOMED"; }
# BusyBox variants differ in sync -f / fsync support. Only barrier at transaction edges.
db_barrier() { sync; }
db_text() { db_file "$1" && [ "$(stat -c %s "$1")" -le 1024 ] && cat "$1"; }
db_hash() { local h; db_file "$1" && h=$(sha_of "$1") && db_digest "$h" && printf '%s\n' "$h"; }
db_member() {
  if ! db_exists "$1"; then printf '%s\n' -; else db_file "$1" && db_hash "$1"; fi
}
db_kb() {
  local n
  if ! db_exists "$1"; then echo 0; return; fi
  db_file "$1" && n=$(stat -c %s "$1") && db_uint "$n" || return 1
  echo $(((n + 1023) / 1024))  # logical size, including sparse files copied by cp
}
db_space() {
  local avail
  avail=$(free_kb "$1") && db_uint "$avail" && [ "$avail" -ge "$2" ] || {
    sup_log "❌ 数据库操作空间不足或不可测：需要 $2 KiB 可用空间"; return 1; }
}
db_family() { # Complete quiescent main/WAL/SHM, or a specifically empty family.
  local n
  db_dir "$1" && ! db_exists "$1/agent2api.db-journal" || return 1
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    ! db_exists "$1/$n" || db_file "$1/$n" || return 1
  done
  [ -s "$1/agent2api.db" ] || { ! db_exists "$1/agent2api.db" && ! db_exists "$1/agent2api.db-wal" && ! db_exists "$1/agent2api.db-shm"; }
}
# Identity for ALL presence bits and content digests. Never interpret a missing staged
# member/hash as an instruction to delete live data. Legacy .schema is not evidence.
db_slot_layout() { # also accepts *partial* flat scratch/tombstones, never unknown contents
  local f
  db_dir "$1" || return 1
  for f in "$1"/* "$1"/.[!.]* "$1"/..?*; do
    db_exists "$f" || continue
    case ${f##*/} in
      .image.tmp)
        case $1 in "$DBB.tmp"|"$DBB.return.tmp") ;; *) return 1;; esac
        db_file "$f" && ! db_exists "$1/.image" || return 1;;
      agent2api.db|agent2api.db-wal|agent2api.db-shm|.sha.agent2api.db|.sha.agent2api.db-wal|.sha.agent2api.db-shm|.base|.image|.for|.no-db|.schema|.time|.epoch|.return-seed) db_file "$f" || return 1;;
      *) return 1;;
    esac
  done
}
db_seal_matches() {
  db_file "$1" && [ "$(stat -c %s "$1")" = 65 ] && [ "$(db_text "$1")" = "$2" ]
}
db_image_id() {
  local d=$1 tag=$2 n h m base=legacy seal
  db_digest "$tag" && db_family "$d" && ! db_exists "$d/.image.tmp" && [ "$(db_text "$d/.for")" = "$tag" ] || return 1
  for n in .schema .time .epoch; do ! db_exists "$d/$n" || db_file "$d/$n" || return 1; done
  if db_exists "$d/.base"; then
    base=$(db_text "$d/.base") && { db_digest "$base" || [ "$base" = unknown ]; } && db_file "$d/.image" || return 1
  else db_file "$d/.schema" && ! db_exists "$d/.image" || return 1; fi
  if db_exists "$d/.no-db"; then
    db_file "$d/.no-db" && [ ! -s "$d/.no-db" ] && ! db_exists "$d/agent2api.db" || return 1
  else [ -s "$d/agent2api.db" ] || return 1; fi
  m="$tag $base"
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    h=$(db_member "$d/$n") || return 1
    if [ "$h" = - ]; then ! db_exists "$d/.sha.$n" || return 1
    else [ "$h" = "$(db_text "$d/.sha.$n")" ] || return 1; fi
    m="$m $h"
  done
  seal=$(printf '%s\n' "$m" | sha256sum) || return 1; seal=${seal%% *}; db_digest "$seal" || return 1
  if db_exists "$d/.image"; then db_seal_matches "$d/.image" "$seal" || return 1; fi
  if [ "$#" -eq 3 ]; then
    # Pin the complete member vector to the journal, including explicit '-'
    # absences. Never decide a live deletion from a subsequently missing file.
    [ "$seal" = "$3" ] && printf '%s\n' "${m#"$tag $base "}"
  else printf '%s\n' "$seal"; fi
}
# Write only into a freshly created PRIVATE scratch directory. Seal last, after
# comparing all three members (including absence) with their quiescent source.
db_copy_family() {
  local dst=$1 tag=$2 base=$3 src=${4:-$HOMED} n h copied m seal f
  db_roots && db_dir "$dst" || return 1
  case $dst in "$HOMED/.db-restore-stage"|"$DBB.tmp"|"$DBB.return.tmp") ;; *) return 1;; esac
  # Never open an existing member for writing, even in a correctly named stage.
  for f in "$dst"/* "$dst"/.[!.]* "$dst"/..?*; do
    db_exists "$f" || continue
    case $f in "$HOMED/.db-restore-stage/.txn"|"$DBB.return.tmp/.return-seed") db_file "$f" || return 1;; *) return 1;; esac
  done
  case $src in "$HOMED"|"$DBB"|"$DBB.next"|"$DBB.old") ;; *) return 1;; esac
  db_family "$src" && db_digest "$tag" || return 1
  printf '%s\n' "$tag" > "$dst/.for" && printf '%s\n' "$base" > "$dst/.base" || return 1
  m="$tag $base"
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    h=$(db_member "$src/$n") || return 1
    if [ "$h" != - ]; then
      cp -p "$src/$n" "$dst/$n" && copied=$(db_hash "$dst/$n") && [ "$copied" = "$h" ] && printf '%s\n' "$h" > "$dst/.sha.$n" || return 1
    fi
    m="$m $h"
  done
  [ -s "$dst/agent2api.db" ] || : > "$dst/.no-db" || return 1
  # A visible .image is the completion witness, never a work file. Flush the
  # verified scratch bytes before rename; callers fence the directory handoff.
  seal=$(printf '%s\n' "$m" | sha256sum) || return 1; seal=${seal%% *}
  db_digest "$seal" && printf '%s\n' "$seal" > "$dst/.image.tmp" && db_seal_matches "$dst/.image.tmp" "$seal" &&
    db_barrier && ! db_exists "$dst/.image" && mv "$dst/.image.tmp" "$dst/.image" && db_image_id "$dst" "$tag" >/dev/null
}
db_backup_preflight() {
  local n k total=0
  db_roots && db_family "$HOMED" || { sup_log '❌ 数据库文件不完整或存在 rollback journal；保留现场'; return 1; }
  db_exists "$DBF" || return 0
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do k=$(db_kb "$HOMED/$n") || return 1; total=$((total+k)); done
  [ "$total" -le $((A2A_DB_BACKUP_MAX_MB * 1024)) ] && db_space "$CORED" $((total*2+204800)) || { sup_log '❌ 无法为内核建立安全数据库备份'; return 1; }
}
# DBB is the last promoted snapshot. .next is immutable from BEFORE first launch
# until the actual HTTP-ready branch. .old exists only across the promotion rename
# (or from an older controller). Lookups never silently choose between generations.
db_locate_slot() { # location only; callers MUST verify its image before use
  local d tag found=''
  db_roots && db_digest "$1" || return 1
  for d in "$DBB" "$DBB.next" "$DBB.old" "$DBB.hold"; do
    db_exists "$d" || continue
    db_dir "$d" && tag=$(db_text "$d/.for") && db_digest "$tag" || return 1
    [ "$tag" = "$1" ] || continue
    [ -z "$found" ] || return 1; found=$d
  done
  [ -n "$found" ] && printf '%s\n' "$found"
}
db_snapshot_for() {
  local d
  d=$(db_locate_slot "$1") && db_image_id "$d" "$1" >/dev/null && printf '%s\n' "$d"
}
db_backup_valid() { db_snapshot_for "$1" >/dev/null; }
db_backup_recent() {
  local d at t
  d=$(db_snapshot_for "$1") && at=$(db_text "$d/.epoch") && t=$(now) && db_uint "$at" && db_uint "$t" && [ "$t" -ge "$at" ] && [ $((t-at)) -le 604800 ]
}
db_slot_valid() { local tag; db_slot_layout "$1" && tag=$(db_text "$1/.for") && db_image_id "$1" "$tag" >/dev/null; }
# Count/validate distinct generations BEFORE any destructive slot rotation. No
# ordering is inferred from timestamps; duplicated tags are not interchangeable.
db_slots_valid() {
  local slot tag seen=' '
  for slot in "$DBB" "$DBB.old" "$DBB.next" "$DBB.hold"; do
    db_exists "$slot" || continue
    db_slot_valid "$slot" && tag=$(db_text "$slot/.for") || return 1
    case $seen in *" $tag "*) return 1;; esac; seen="$seen$tag "
  done
}
# Never recursively remove a published slot in place: a torn deletion must not
# look like an invalid backup on the next boot. The trash name is private/fixed.
db_clear_trash() {
  ! db_exists "$DBB.retired" || { db_slot_layout "$DBB.retired" && rm -rf "$DBB.retired"; }
}
db_retire_slot() {
  case $1 in "$DBB.old"|"$DBB.next") ;; *) return 1;; esac
  ! db_exists "$1" || { db_slot_valid "$1" && db_clear_trash && mv "$1" "$DBB.retired" && db_barrier && db_clear_trash; }
}
# Shared admission check: don't commit a repair if the normal backup lookup
# on the very next boot would reject this namespace. No deletions or renames.
db_slot_paths_ok() {
  local d
  for d in "$DBB" "$DBB.next" "$DBB.old" "$DBB.hold" "$DBB.tmp" "$DBB.retired"; do
    ! db_exists "$d" || db_dir "$d" || return 1
  done
}
db_recover_slots() {
  local d empty
  db_slot_paths_ok || return 1
  # An interrupted post-readiness cleanup can leave the prior snapshot here.
  # Do not discard even retired evidence on startup before validating a successor.
  # .hold is the displaced primary during a FULL three-slot promotion, not
  # garbage. Fold it back into the unique vacated slot without deleting a byte.
  if db_exists "$DBB.hold"; then
    db_slots_valid || return 1; empty=''
    for d in "$DBB" "$DBB.old" "$DBB.next"; do
      db_exists "$d" || { [ -z "$empty" ] || return 1; empty=$d; }
    done
    [ -n "$empty" ] && mv "$DBB.hold" "$empty" && db_barrier || return 1
  fi
  if ! db_exists "$DBB" && db_exists "$DBB.old"; then
    db_slot_valid "$DBB.old" && mv "$DBB.old" "$DBB" && db_barrier || return 1
  fi
}
# An immutable snapshot for a retried upgrade may predate newer writes made
# after returning to the predecessor. Preserve it, but never let a failed
# first launch replay it automatically unless both the base and live bytes
# still match. This is NOT a normal restart: live changes there are expected.
db_guard_reused_backup() {
  local tag=$1 slot=$2 prev members sum _new_guard
  core_was_healthy "$tag" && return 0
  if core_dir_valid "$GOOD" && prev=$(db_hash "$GOOD/agent2api-server") &&
     core_dir_valid "$ACTIVE" "$prev" && [ "$(db_text "$slot/.base")" = "$prev" ] &&
     members=$(db_live_members) && sum=$(printf '%s\n' "$tag $prev $members" | sha256sum) &&
     db_digest "${sum%% *}" && [ "$(db_text "$slot/.image")" = "${sum%% *}" ]; then return 0; fi
  # Install the veto BEFORE changing ACTIVE. guard_first_launch for the real
  # child will inherit it, so release_failed_launch cannot withdraw it.
  guard_first_launch "$tag" && db_barrier || return 1
  sup_log '⚠️ 已有恢复点无法证明与本次切换一致；保留快照，禁止自动恢复旧数据库'
  return 0
}
# Under the core lock. A new image stays PRIVATE until the matching core is
# installed. If we lose power before then, the old core is still allowed to run:
# never reuse its stale scratch image as the next pre-migration checkpoint.
db_prepare_backup() {
  local tag=$1 predecessor=$2 base=unknown prev d
  _db_prepared=''
  db_roots && db_digest "$tag" && db_recover_slots || return 1
  case $predecessor in "$ACTIVE"|"$ACTIVE.old") ;; *) return 1;; esac
  if d=$(db_snapshot_for "$tag"); then
    [ "$predecessor" != "$ACTIVE" ] || db_guard_reused_backup "$tag" "$d"
    return
  fi
  # A published but invalid snapshot may already have been used for a launch.
  # Never reseed it from a potentially migrated live DB.
  for d in "$DBB" "$DBB.next" "$DBB.old"; do ! db_exists "$d" || { db_slot_valid "$d" && [ "$(db_text "$d/.for")" != "$tag" ]; } || return 1; done
  if db_exists "$DBB.next"; then
    # E.g. returning to an older installation with no prior DBB after a failed
    # first boot. Keep its verified recovery point; do not label it HTTP-ready.
    if db_exists "$DBB"; then
      ! db_exists "$DBB.old" && mv "$DBB" "$DBB.old" && db_barrier || { sup_log '❌ 备份槽仍被未就绪内核占用；保留所有恢复点'; return 1; }
    fi
    mv "$DBB.next" "$DBB" && db_barrier || return 1
  fi
  # A previous binary (even the same hash on reinstall) is evidence of DB
  # compatibility only if it was the last known-good predecessor, not just PREV.
  if core_dir_valid "$GOOD" && prev=$(db_hash "$GOOD/agent2api-server") && core_dir_valid "$predecessor" "$prev"; then base=$prev; fi
  # .tmp has NEVER authorized a launch. Once .next exists it is never treated as scratch.
  if db_exists "$DBB.tmp"; then db_slot_layout "$DBB.tmp" && rm -rf "$DBB.tmp" || return 1; fi
  db_backup_preflight && mkdir "$DBB.tmp" && db_copy_family "$DBB.tmp" "$tag" "$base" &&
    { db_effective_version "$DBB.tmp" || echo unknown; } > "$DBB.tmp/.schema" &&
    ts > "$DBB.tmp/.time" && now > "$DBB.tmp/.epoch" && db_barrier &&
    _db_prepared=$(db_text "$DBB.tmp/.image") && db_digest "$_db_prepared" || return 1
}
db_publish_backup() {
  local tag=$1
  if [ -z "$_db_prepared" ]; then db_backup_valid "$tag"; return; fi
  # db_copy_family checked the bytes before the switch. Check again before
  # publishing; rename keeps the same image, so verify the slot, not a third hash.
  ! db_exists "$DBB.next" && [ "$(db_image_id "$DBB.tmp" "$tag")" = "$_db_prepared" ] &&
    mv "$DBB.tmp" "$DBB.next" && db_barrier && [ "$(db_locate_slot "$tag")" = "$DBB.next" ] &&
    [ "$(db_text "$DBB.next/.image")" = "$_db_prepared" ] || return 1
  sup_log '已校验启动前的数据库恢复点；保留此前快照直至本次 HTTP 就绪'
}
backup_db_for() {
  local _db_prepared
  db_prepare_backup "$1" "$ACTIVE.old" || return 1
  # No intervening core switch on the normal restart path. A reused image
  # was already fully validated in db_prepare_backup, even for large databases.
  [ -z "$_db_prepared" ] || db_publish_backup "$1"
}
# Called under core lock, ONLY after this specific launch passed readiness AND its
# core snapshot was saved. Historical HEALTHD files are not a commit indication.
db_finish_ready() {
  local d spare
  db_roots && ! pending_transaction_present && core_dir_valid "$ACTIVE" "$1" && db_recover_slots && db_slots_valid && d=$(db_locate_slot "$1") || return 1
  if [ "$d" != "$DBB" ]; then
    if db_exists "$DBB"; then
      case $d in "$DBB.next") spare=$DBB.old;; "$DBB.old") spare=$DBB.next;; *) return 1;; esac
      db_exists "$spare" && spare=$DBB.hold
      ! db_exists "$spare" && mv "$DBB" "$spare" && db_barrier || return 1
    fi
    mv "$d" "$DBB" && db_barrier || return 1
  fi
  # If all slots were occupied, d is now empty. Keep the displaced primary in
  # the inventory, including across a reboot, until the new primary verifies.
  db_image_id "$DBB" "$1" >/dev/null && db_recover_slots || return 1
  db_retire_slot "$DBB.old" && db_retire_slot "$DBB.next" && db_clear_trash
}
# A privileged shell must not pick a sqlite binary from a caller-supplied PATH.
# immutable=1 is ONLY used for checkpointed, journal-free images. In particular
# it would silently ignore a WAL. No SQLite connection ever writes to the snapshot.
db_sqlite() { [ -x /system/bin/sqlite3 ] && /system/bin/sqlite3 "$@"; }
db_effective_version() {
  local v
  db_family "$1" && [ -s "$1/agent2api.db" ] && [ ! -s "$1/agent2api.db-wal" ] || return 1
  v=$(db_sqlite -batch -bail -readonly -init /dev/null "file:$1/agent2api.db?immutable=1" 'SELECT count(*) FROM sqlite_schema; PRAGMA user_version;' 2>/dev/null) || return 1
  # Force SQLite to parse the schema first, then accept a single bounded version.
  case $v in *'
'*) db_uint "${v%%'
'*}" || return 1; v=${v#*'
'};; *) return 1;; esac
  db_uint "$v" && [ "$v" -le 2147483647 ] && [ ! -s "$1/agent2api.db-wal" ] && ! db_exists "$1/agent2api.db-journal" && printf '%s\n' "$v"
}
db_schema() { # display only (doctor); never a rollback authorization
  [ "$1" = "$DBF" ] && db_roots && db_effective_version "$HOMED" || echo unknown
}
# v1's .for identifies the outgoing binary, NOT the predecessor. Require the
# still-intact pre-switch generation and exact predecessor TREE; PREV alone is
# not evidence (C can fail with GOOD=B, PREV=A). Absent/damaged evidence stays.
db_legacy_pair() {
  local tree good
  core_dir_valid "$ACTIVE" "$1" && core_dir_valid "$ACTIVE.old" && tree=$(db_text "$2/.core-sha256") &&
    [ "$(db_text "$ACTIVE.old/.core-sha256")" = "$tree" ] && core_dir_valid "$GOOD" && good=$(db_text "$GOOD/.core-sha256") || return 1
  # Either the predecessor is still GOOD (candidate never promoted), or the
  # outgoing tree became GOOD and this predecessor is its verified PREV. A
  # third, unrelated GOOD makes the history ambiguous even if PREV matches.
  [ "$good" = "$tree" ] || { [ "$good" = "$(db_text "$ACTIVE/.core-sha256")" ] &&
    core_dir_valid "$PREV" && [ "$(db_text "$PREV/.core-sha256")" = "$tree" ]; }
}
db_keep_schema_ok() { # image fully validated; $2 is current main digest
  local ver before
  [ ! -s "$DBF-wal" ] && [ ! -s "$1/agent2api.db-wal" ] || return 1
  if [ "$(od -An -tx1 -N16 "$DBF" | tr -d ' \n')" = 53514c69746520666f726d6174203300 ] && [ "$(stat -c %s "$DBF")" -ge 512 ] &&
     [ "$2" = "$(db_text "$1/.sha.agent2api.db")" ]; then return 0; fi
  ver=$(db_effective_version "$HOMED") && before=$(db_effective_version "$1") && [ "$ver" -le "$before" ]
}
db_rollback_safe() { # GOOD/PREV = read-only preflight; stage/core = locked, quiescent consumer
  local d id base target tree h wal shm from_tree proof record=$STAGE/core/.db-keep-approved
  db_roots && db_digest "$1" && db_family "$HOMED" || return 1
  case $2 in
    "$PREV"|"$GOOD") core_dir_valid "$2" || return 1;;
    "$STAGE/core") db_source_valid "$2" && [ "$(db_text "$PENDF")" = "$2" ] && [ "$(db_text "$2/.db-keep-for")" = "$1" ] || return 1;;
    *) return 1;;
  esac
  # A missing family/changed format cannot bypass a prior nonempty approval.
  if ! db_exists "$DBF"; then [ "$2" != "$STAGE/core" ] || ! db_exists "$record"; return; fi
  d=$(db_locate_slot "$1") && id=$(db_image_id "$d" "$1") && [ -s "$d/agent2api.db" ] &&
    target=$(db_hash "$2/agent2api-server") && h=$(db_hash "$DBF") && db_keep_schema_ok "$d" "$h" || return 1
  if db_exists "$d/.base"; then
    { [ "$2" != "$STAGE/core" ] || ! db_exists "$record"; } && base=$(db_text "$d/.base") && [ "$base" = "$target" ]; return
  fi
  if [ "$2" != "$STAGE/core" ]; then db_legacy_pair "$1" "$2"; return; fi
  # install_core_dir may discard active.old even BEFORE it copies the new core.
  # Bind the witness while it exists. On every retry validate BOTH generations,
  # the image AND the quiescent family again, never guess from PREV or .keep-for.
  tree=$(db_text "$2/.core-sha256") && wal=$(db_member "$DBF-wal") && shm=$(db_member "$DBF-shm") || return 1
  if db_exists "$record"; then
    proof=$(db_text "$record") || return 1
    if core_dir_valid "$ACTIVE" "$1" && from_tree=$(db_text "$ACTIVE/.core-sha256") &&
       [ "$proof" = "keep1 $1 $from_tree $target $tree $id $h $wal $shm" ]; then db_barrier; return; fi
    # The server hash alone cannot distinguish a UI-only core generation.
    { ! db_exists "$ACTIVE" || { core_dir_valid "$ACTIVE" "$target" && [ "$(db_text "$ACTIVE/.core-sha256")" = "$tree" ]; }; } &&
      core_dir_valid "$ACTIVE.old" "$1" && from_tree=$(db_text "$ACTIVE.old/.core-sha256") &&
      [ "$proof" = "keep1 $1 $from_tree $target $tree $id $h $wal $shm" ] && db_barrier; return
  fi
  db_legacy_pair "$1" "$2" && from_tree=$(db_text "$ACTIVE/.core-sha256") &&
    (umask 077; atomic_record "$record" "keep1 $1 $from_tree $target $tree $id $h $wal $shm") && db_barrier
}
