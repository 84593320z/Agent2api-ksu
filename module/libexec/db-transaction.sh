# With-DB protocol (under core lock): publish ONE intent in pending-db, stage a
# verified before-image, switch core and DB, persist DONE, archive and clean up,
# unlink pending-db LAST. Never infer DONE from a missing file or matching core.
# pending-core remains the independent core-only update protocol.
db_source_key() {
  local pid
  case $1 in
    "$STAGE/core") echo stage;;
    "$CORED"/.rollback-core-*) pid=${1#"$CORED/.rollback-core-"}; db_uint "$pid" && [ "$pid" != 0 ] && [ "${#pid}" -le 10 ] && printf 'auto-%s\n' "$pid";;
    *) return 1;;
  esac
}
db_source_path() {
  local p
  case $1 in stage) p=$STAGE/core;; auto-*) p=$CORED/.rollback-core-${1#auto-};; *) return 1;; esac
  [ "$(db_source_key "$p")" = "$1" ] && printf '%s\n' "$p"
}
db_source_valid() {
  db_roots && db_source_key "$1" >/dev/null && { [ "$1" != "$STAGE/core" ] || db_dir "$STAGE"; } && core_dir_valid "$1"
}
# Called before reading any legacy marker. Invalid parents or multiple candidates
# are also pending (but cannot be adopted). Never dereference a path from a flag.
db_marked_source() {
  local d found=''
  if db_exists "$STAGE" && ! db_dir "$STAGE"; then return 1; fi
  for d in "$STAGE/core" "$CORED"/.rollback-core-*; do
    db_exists "$d" || continue
    db_dir "$d" || return 1
    db_exists "$d/.db-restore-for" || continue
    db_source_key "$d" >/dev/null || return 1
    [ -z "$found" ] || return 1; found=$d
  done
  printf '%s\n' "$found"
}
db_restore_pending() {
  local marked
  db_exists "$PENDDB" || db_exists "$HOMED/.db-restore" || ! db_roots || ! marked=$(db_marked_source) || [ -n "$marked" ] ||
    { db_exists "$PENDF" && db_exists "$STAGE/core/.db-keep-approved" && ! db_file "$STAGE/core/.db-keep-for"; }
}
db_nonce_valid() {
  local a=${1%%-*} c=${1##*-} b
  b=${1#*-}; b=${b%-*}; [ "$1" = "$a-$b-$c" ] && db_uint "$a" && db_uint "$b" && db_uint "$c"
}
# j_* are transaction-local (db_begin_restore / db_run_restore run in subshells).
db_write_phase() {
  local tmp=$PENDDB.new
  ! db_exists "$PENDDB" || db_file "$PENDDB" || return 1
  if db_exists "$tmp"; then db_file "$tmp" && rm -f "$tmp" || return 1; fi
  (umask 077; printf 'db2 %s %s %s %s %s %s %s%s\n' "$1" "$j_key" "$j_from" "$j_tree" "$j_image" "$j_nonce" "$2" "${j_pair:+ $j_pair}" > "$tmp") &&
    db_barrier && mv -f "$tmp" "$PENDDB" && db_barrier
}
db_read_phase() {
  local text magic extra
  text=$(db_text "$PENDDB") || return 1
  IFS=' ' read -r magic j_phase j_key j_from j_tree j_image j_nonce j_old j_pair extra <<EOF
$text
EOF
  case $j_pair in ""|pre1) ;; *) return 1;; esac
  [ "$magic" = db2 ] && [ -z "$extra" ] && [ "$text" = "db2 $j_phase $j_key $j_from $j_tree $j_image $j_nonce $j_old${j_pair:+ $j_pair}" ] &&
    j_src=$(db_source_path "$j_key") && db_digest "$j_from" && db_digest "$j_tree" && db_digest "$j_image" && db_nonce_valid "$j_nonce" || return 1
  case $j_phase in intent) [ "$j_old" = - ];; done) db_digest "$j_old";; *) return 1;; esac
}
db_new_intent() { # callers have checked for conflicting new/legacy evidence
  local t i=0 d base
  j_from=$1; j_src=$2
  db_source_valid "$j_src" && j_key=$(db_source_key "$j_src") && j_tree=$(db_text "$j_src/.core-sha256") &&
    d=$(db_locate_slot "$j_from") && j_image=$(db_image_id "$d" "$j_from") || return 1
  j_pair=''
  if [ -s "$d/agent2api.db" ]; then
    if db_exists "$d/.base"; then
      base=$(db_text "$d/.base") && db_digest "$base" && core_dir_valid "$j_src" "$base" || return 1
    else
      db_legacy_pair "$j_from" "$j_src" || { sup_log '❌ 旧版非空备份没有可验证的直接前任；保留备份与事务现场'; return 1; }
      j_pair=pre1 # attests the exact j_tree/j_image pair, not just a version string
    fi
  fi
  db_restore_budget "$d" "$j_src" || return 1
  t=$(now) && db_uint "$t" && ! db_exists "$CORED/.db-committed-core" || return 1
  while :; do
    j_nonce=$t-$$-$i; ! db_exists "$HOMED/.db-replaced.$j_nonce" && break
    i=$((i+1)); [ "$i" -le 99 ] || return 1
  done
  db_write_phase intent -
}
db_begin_restore() (
  db_roots && ! pending_transaction_present && core_dir_valid "$ACTIVE" "$1" && db_source_valid "$2" &&
    [ "$(db_text "$ACTIVE/.core-sha256")" != "$(db_text "$2/.core-sha256")" ] && db_new_intent "$1" "$2"
)
db_adopt_legacy() {
  local src=$1 tag evidence
  [ -n "$src" ] && db_source_valid "$src" && tag=$(db_text "$src/.db-restore-for") && db_digest "$tag" || return 1
  ! db_exists "$PENDDB" || [ "$(db_text "$PENDDB")" = "$tag" ] || return 1
  ! db_exists "$PENDF" || [ "$(db_text "$PENDF")" = "$src" ] || return 1
  # Manual rollback copied PREV; the automatic path copied GOOD or BUNDLED.
  # The legacy marker itself was not covered by the core tree digest.
  case $src in
    "$STAGE/core") core_dir_valid "$PREV" && [ "$(db_text "$src/.core-sha256")" = "$(db_text "$PREV/.core-sha256")" ] || return 1;;
    *) { core_dir_valid "$GOOD" && [ "$(db_text "$src/.core-sha256")" = "$(db_text "$GOOD/.core-sha256")" ]; } ||
         [ "$(db_text "$src/.core-sha256")" = "$(core_tree_sha "$BUNDLED")" ] || return 1;;
  esac
  # A marker alone was published both BEFORE switching and left behind AFTER
  # cleanup in v1.7. The latter has no durable DB commit witness. Never replay it.
  if ! db_exists "$PENDDB" && ! db_exists "$PENDF"; then
    for evidence in "$HOMED"/.db-replaced.* "$HOMED"/.db-restore-stage.* "$HOMED"/.db-restore-file.*; do
      if db_exists "$evidence"; then sup_log '❌ 旧版孤立标记伴随既有恢复证据；无法识别代次，不重放'; return 1; fi
    done
  fi
  if db_exists "$HOMED/.db-restore" || { core_dir_valid "$ACTIVE" && [ "$(db_text "$ACTIVE/.core-sha256")" = "$(db_text "$src/.core-sha256")" ]; }; then
    sup_log '❌ 旧版数据库事务可能已经恢复，缺少明确提交凭据；保留现场，不重放'; return 1
  fi
  { core_dir_valid "$ACTIVE" "$tag" || { ! db_exists "$ACTIVE" && core_dir_valid "$ACTIVE.old" "$tag"; }; } && db_new_intent "$tag" "$src"
}
# Initial reservation: complete incoming family + complete displaced family +
# largest single install temp on HOMED, plus a second incoming family on CORED
# only for a missing return slot. Reserve 200 MiB once per affected device.
# After old is staged, it is already allocated. We install from the immutable
# backup, NOT a second copy of 'new'. Charge only members still needing install
# plus the largest remaining temp. Do not credit future deletes: old files may
# be sparse and their logical size is not the number of blocks freed by rename.
db_restore_budget() {
  local d=$1 old='' n b c h dest prior need=0 current=0 incoming=0 largest=0
  local src=${2:-} target slot seed=0 home_dev core_dev
  db_roots || return 1
  case $d in "$DBB"|"$DBB.next"|"$DBB.old"|"$DBB.hold") db_dir "$d" || return 1;; *) return 1;; esac
  if [ "$src" = "$HOMED/.db-restore" ]; then
    old=$src; db_dir "$old" && ! db_exists "$DBF-journal" || return 1
    # Only db_ensure_return knows whether a verified scratch copy already
    # exists. Charge a new one after reclaiming any interrupted, unsealed work.
    case ${3:-} in '') ;; seed) seed=1;; *) return 1;; esac
  else
    case $src in "$GOOD"|"$PREV") ;; *) db_source_key "$src" >/dev/null || return 1;; esac
    db_dir "$src" && db_family "$HOMED" && target=$(db_hash "$src/agent2api-server") &&
      slot=$(db_return_slot "$target") || return 1
    db_exists "$slot" || seed=1
  fi
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    b=$(db_kb "$d/$n") && c=$(db_kb "$HOMED/$n") || return 1
    incoming=$((incoming+b))
    if [ -z "$old" ]; then need=$((need+b+c)); current=$((current+c))
    else
      h=$(db_member "$HOMED/$n") || return 1
      dest=-; prior=-
      if db_exists "$d/$n"; then dest=$(db_text "$d/.sha.$n") || return 1; fi
      if db_exists "$old/$n"; then prior=$(db_text "$old/.sha.$n") || return 1; fi
      [ "$h" != "$dest" ] || continue
      [ "$h" = "$prior" ] || { sup_log '❌ 当前数据库既非恢复前副本也非目标副本；保留事务'; return 1; }
      need=$((need+b))
    fi
    [ "$b" -le "$largest" ] || largest=$b
  done
  if [ "$incoming" -gt $((A2A_DB_BACKUP_MAX_MB * 1024)) ] || [ "$current" -gt $((A2A_DB_BACKUP_MAX_MB * 1024)) ]; then
    sup_log '❌ 传入或替换前的数据库副本超过当前配置的备份上限；未切换'; return 1
  fi
  if [ "$seed" = 1 ]; then
    home_dev=$(stat -c %d "$HOMED") && db_uint "$home_dev" &&
      core_dev=$(stat -c %d "$CORED") && db_uint "$core_dev" || return 1
    if [ "$home_dev" = "$core_dev" ]; then need=$((need+incoming))
    else db_space "$CORED" $((incoming+204800)) || return 1; fi
  fi
  db_space "$HOMED" $((need+largest+204800))
}
db_live_members() {
  local m w s
  m=$(db_member "$DBF") && w=$(db_member "$DBF-wal") && s=$(db_member "$DBF-shm") && printf '%s %s %s\n' "$m" "$w" "$s"
}
# A vacant slot is NOT permission to discard an unknown or invalid generation.
# Prefer .next. During the restore never move the immutable incoming image away
# from under the consumer. .hold is exclusively a readiness-transfer slot.
db_return_slot() {
  local d
  db_digest "$1" && db_slot_paths_ok && db_slots_valid || return 1
  if d=$(db_locate_slot "$1"); then printf '%s\n' "$d"; return; fi
  if db_exists "$DBB.hold"; then return 1; fi
  for d in "$DBB.next" "$DBB.old" "$DBB"; do
    if ! db_exists "$d"; then printf '%s\n' "$d"; return; fi
  done
  sup_log '❌ 没有可用备份槽，不覆盖其它代次'; return 1
}
# Run BEFORE any core/DB replacement. Do not merely promise a future backup:
# preserve a valid historical snapshot for the returning binary, or install a
# separately verified copy of exactly the incoming bytes under its digest. This
# is a return checkpoint, not evidence for a still older schema (.base=unknown).
# The receipt travels with the displaced DB; a vanished/changed published slot
# on retry is not permission to create a substitute after the switch.
db_ensure_return() {
  local target slot id members k n total=0 scratch=$DBB.return.tmp claim receipt
  db_roots && db_slot_paths_ok && db_nonce_valid "$j_nonce" && db_dir "$1" || return 1
  case $1 in "$HOMED/.db-restore"|"$HOMED/.db-replaced.$j_nonce") ;; *) return 1;; esac
  case $2 in "$ACTIVE") core_dir_valid "$ACTIVE" || return 1;; *) db_source_valid "$2" || return 1;; esac
  [ "$(db_text "$2/.core-sha256")" = "$j_tree" ] && target=$(db_hash "$2/agent2api-server") || return 1
  claim="$j_nonce $j_tree $j_image $target"; receipt=$1/.return-id
  if db_exists "$receipt"; then
    # No provisioning or broad rescans on resume. In particular, do not silently
    # replace a now-missing approved historical generation with the incoming DB.
    ! db_exists "$scratch" && slot=$(db_locate_slot "$target") && id=$(db_image_id "$slot" "$target") &&
      [ "$(db_text "$receipt")" = "$claim $id" ] && db_barrier; return
  fi
  slot=$(db_return_slot "$target") || return 1
  if db_exists "$slot"; then
    ! db_exists "$scratch" && id=$(db_image_id "$slot" "$target") || return 1
  else
    members=$(db_image_id "$image" "$j_from" "$j_image") || return 1
    for n in agent2api.db agent2api.db-wal agent2api.db-shm; do k=$(db_kb "$image/$n") || return 1; total=$((total+k)); done
    [ "$total" -le $((A2A_DB_BACKUP_MAX_MB * 1024)) ] || return 1
    if db_exists "$scratch"; then
      db_slot_layout "$scratch" || return 1
      if ! db_exists "$scratch/.return-seed"; then rmdir "$scratch" || return 1
      elif [ "$(db_text "$scratch/.return-seed")" != "$claim" ]; then return 1
      elif ! db_exists "$scratch/.image"; then rm -rf "$scratch" || return 1; fi
    fi
    if ! db_exists "$scratch"; then
      # An older DONE record may lack a receipt; only the return copy remains.
      if [ "$1" = "$HOMED/.db-restore" ]; then db_restore_budget "$image" "$1" seed || return 1
      else db_space "$CORED" $((total+204800)) || return 1; fi
      (umask 077; mkdir "$scratch" && printf '%s\n' "$claim" > "$scratch/.return-seed") && db_barrier &&
        db_copy_family "$scratch" "$target" unknown "$image" || return 1
    fi
    id=$(db_image_id "$scratch" "$target") && [ "$(db_image_id "$scratch" "$target" "$id")" = "$members" ] &&
      printf 'unknown\n' > "$scratch/.schema" && ts > "$scratch/.time" && now > "$scratch/.epoch" &&
      db_barrier && ! db_exists "$slot" && mv "$scratch" "$slot" && db_barrier && [ "$(db_image_id "$slot" "$target")" = "$id" ] || return 1
  fi
  ! db_exists "$receipt" && (umask 077; atomic_record "$receipt" "$claim $id") && db_barrier
}
# Normally only the incoming .next existed. Restore its original role as the
# prior primary and leave the newly seeded target in .next awaiting HTTP. Each
# intermediate has both tagged, findable images; never remove either one.
db_return_placed() {
  local target slot
  target=$(db_hash "$ACTIVE/agent2api-server") && slot=$(db_locate_slot "$target") || return 1
  if [ "$slot" = "$DBB.old" ] && [ "$(db_text "$slot/.return-seed")" = "$j_nonce $j_tree $j_image $target" ]; then
    if ! db_exists "$DBB" && [ "$image" = "$DBB.next" ]; then mv "$image" "$DBB" && db_barrier || return 1; fi
    if ! db_exists "$DBB.next"; then mv "$slot" "$DBB.next" && db_barrier || return 1; fi
    image=$(db_locate_slot "$j_from") && db_image_id "$image" "$j_from" "$j_image" >/dev/null || return 1
  fi
}
db_restore_stage_layout() {
  local p=$HOMED/.db-restore-stage f
  db_dir "$p" || return 1
  for f in "$p"/* "$p"/.[!.]* "$p"/..?*; do
    db_exists "$f" || continue
    case ${f##*/} in
      .image.tmp) db_file "$f" && ! db_exists "$p/.image" || return 1;;
      .txn|.for|.base|.image|.no-db|agent2api.db|agent2api.db-wal|agent2api.db-shm|.sha.agent2api.db|.sha.agent2api.db-wal|.sha.agent2api.db-shm) db_file "$f" || return 1;;
      *) return 1;;
    esac
  done
}
db_clear_restore_scratch() {
  local p=$HOMED/.db-restore-stage
  db_restore_stage_layout && ! db_exists "$p/.image" || return 1
  if ! db_exists "$p/.txn"; then rmdir "$p"; return; fi
  [ "$(db_text "$p/.txn")" = "$j_nonce" ] || return 1
  rm -rf "$p"
}
db_before_id() {
  db_dir "$1" && db_file "$1/.image" && [ "$(db_text "$1/.txn")" = "$j_nonce" ] && db_image_id "$1" "$j_from"
}
db_prepare_restore() {
  local scratch=$HOMED/.db-restore-stage staged live
  db_roots && db_nonce_valid "$j_nonce" && [ "$txn" = "$HOMED/.db-restore" ] && [ "$archive" = "$HOMED/.db-replaced.$j_nonce" ] || return 1
  ! db_exists "$archive" || return 1
  if db_exists "$scratch"; then
    ! db_exists "$txn" && db_restore_stage_layout || return 1
    if db_exists "$scratch/.image"; then
      # Completed copy, crash before stage->txn: don't destroy the only before-
      # image or charge its bytes again. Both generation AND contents must match.
      before=$(db_before_id "$scratch") && db_family "$HOMED" && live=$(db_live_members) &&
        staged=$(db_image_id "$scratch" "$j_from" "$before") && [ "$staged" = "$live" ] &&
        db_barrier && mv "$scratch" "$txn" && db_barrier || return 1
    else db_clear_restore_scratch || return 1; fi
  fi
  if ! db_exists "$txn"; then
    db_restore_budget "$image" "$j_src" && mkdir "$scratch" && printf '%s\n' "$j_nonce" > "$scratch/.txn" &&
      db_copy_family "$scratch" "$j_from" unknown && db_barrier && mv "$scratch" "$txn" && db_barrier || return 1
  fi
  before=$(db_before_id "$txn") || { sup_log '❌ 替换前的数据库副本校验失败；不从可能已部分恢复的库重新生成'; return 1; }
  if db_exists "$txn/.switch.tmp"; then db_file "$txn/.switch.tmp" && rm -f "$txn/.switch.tmp" || return 1; fi
  db_restore_budget "$image" "$txn"
}
restore_db() { # db_run_restore already authenticated both images; caller holds core lock
  local n h want members tmp=$HOMED/.db-restore/.switch.tmp
  [ "$j_phase" = intent ] && [ "$txn" = "$HOMED/.db-restore" ] && db_dir "$txn" || return 1
  db_restore_budget "$image" "$txn" || return 1 # core installation itself may have consumed space
  members=$(db_image_id "$image" "$j_from" "$j_image") || return 1
  # Only verified hex digests or '-' tokens, exactly three in fixed order.
  # shellcheck disable=SC2086
  set -- $members; [ "$#" -eq 3 ] || return 1
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    want=$1; shift
    h=$(db_member "$HOMED/$n") || return 1; [ "$h" != "$want" ] || continue
    if [ "$want" = - ]; then rm -f "$HOMED/$n" || return 1
    else
      db_file "$image/$n" && ! db_exists "$tmp" && cp -p "$image/$n" "$tmp" && [ "$(db_hash "$tmp")" = "$want" ] && db_barrier && mv -f "$tmp" "$HOMED/$n" || return 1
    fi
  done
  db_family "$HOMED" || return 1
  # shellcheck disable=SC2086
  set -- $members
  for n in agent2api.db agent2api.db-wal agent2api.db-shm; do
    want=$1; shift
    [ "$(db_member "$HOMED/$n")" = "$want" ] || return 1
  done
  db_barrier
}
db_finish_commit() {
  local retired=$CORED/.db-committed-core txn=$HOMED/.db-restore archive
  db_roots && db_read_phase && [ "$j_phase" = "done" ] || return 1
  archive=$HOMED/.db-replaced.$j_nonce
  core_dir_valid "$ACTIVE" && [ "$(db_text "$ACTIVE/.core-sha256")" = "$j_tree" ] || return 1
  if db_exists "$txn"; then
    ! db_exists "$archive" && [ "$(db_before_id "$txn")" = "$j_old" ] && mv "$txn" "$archive" && db_barrier || return 1
  fi
  [ "$(db_before_id "$archive")" = "$j_old" ] && db_ensure_return "$archive" "$ACTIVE" || return 1
  # Source may be absent ONLY on this DONE path. Rename before recursive cleanup
  # so even a power loss during rm -r cannot leave an unidentifiable source marker.
  if db_exists "$j_src"; then
    db_source_valid "$j_src" && [ "$(db_text "$j_src/.core-sha256")" = "$j_tree" ] && ! db_exists "$retired" && mv "$j_src" "$retired" && db_barrier || return 1
  fi
  if db_exists "$retired"; then db_dir "$retired" && rm -rf "$retired" || return 1; fi
  if [ "$j_key" = stage ] && db_dir "$STAGE"; then rmdir "$STAGE" 2>/dev/null || :; fi
  if db_exists "$PENDF"; then [ "$(db_text "$PENDF")" = "$j_src" ] && rm -f "$PENDF" || return 1; fi
  db_barrier && rm -f "$PENDDB" && db_barrier || return 1
  sup_log "✅ 数据库事务已提交；替换前数据库保留在 $archive"
}
# Pre-upgrade manual intents already wrote BLOCKF. New ones carry the outgoing
# version with the sealed staging copy. Never use metadata from an uncommitted
# stage; the caller has validated the journal / pending-core and source first.
db_replay_manual_block() {
  local record version
  [ "$1" = "$STAGE/core" ] && db_digest "$2" || return 1
  db_exists "$1/.rollback-block" || return 0
  record=$(db_text "$1/.rollback-block") || return 1
  version=${record#* }
  [ "$record" = "$2 $version" ] && [ -n "$version" ] || return 1
  case $version in *[!0-9A-Za-z.-]*) return 1;; esac
  if [ "$(db_text "$BLOCKF")" = "$version" ]; then db_barrier; return; fi
  { ! db_exists "$BLOCKF" || db_file "$BLOCKF"; } && atomic_record "$BLOCKF" "$version" && db_barrier
}
db_run_restore() (
  db_roots && marked=$(db_marked_source) || return 1
  if ! db_read_phase; then db_adopt_legacy "$marked" && db_read_phase || return 1; fi
  [ -z "$marked" ] || { [ "$marked" = "$j_src" ] && [ "$(db_text "$marked/.db-restore-for")" = "$j_from" ]; } || return 1
  ! db_exists "$PENDF" || [ "$(db_text "$PENDF")" = "$j_src" ] || return 1
  if db_exists "$DBB.hold"; then db_recover_slots || return 1; fi
  image=$(db_locate_slot "$j_from") && db_image_id "$image" "$j_from" "$j_image" >/dev/null || return 1
  txn=$HOMED/.db-restore; archive=$HOMED/.db-replaced.$j_nonce
  if [ "$j_phase" = intent ]; then
    db_source_valid "$j_src" && [ "$(db_text "$j_src/.core-sha256")" = "$j_tree" ] || return 1
    # An older db2 intent did NOT attest a v1 pairing. Upgrade it only while
    # the predecessor witness still exists. DONE is cleanup only, never replay.
    if [ -s "$image/agent2api.db" ] && ! db_exists "$image/.base" && [ -z "$j_pair" ]; then
      db_legacy_pair "$j_from" "$j_src" || return 1
      j_pair=pre1; db_write_phase intent - || return 1
    fi
    if db_exists "$ACTIVE"; then
      core_dir_valid "$ACTIVE" "$j_from" || { db_exists "$txn" && {
        { core_dir_valid "$ACTIVE" && [ "$(db_text "$ACTIVE/.core-sha256")" = "$j_tree" ]; } ||
        { db_dir "$ACTIVE" && ! core_dir_valid "$ACTIVE" && core_dir_valid "$ACTIVE.old" "$j_from"; }
      }; } || return 1
    else db_exists "$txn" && core_dir_valid "$ACTIVE.old" "$j_from" || return 1; fi
    # The block belongs to the durable intent, including on first replay.
    case $j_key in
      stage) db_replay_manual_block "$j_src" "$j_from" || return 1 ;;
      auto-*)
      if core_dir_valid "$ACTIVE" "$j_from"; then
        failed_version=$(core_version) && { ! db_exists "$BLOCKF" || db_file "$BLOCKF"; } &&
          atomic_record "$BLOCKF" "$failed_version" && db_barrier || return 1
      fi ;;
    esac
    # Reserve/verify the safety copy BEFORE any core or live DB replacement.
    db_prepare_restore && db_ensure_return "$txn" "$j_src" && db_restore_budget "$image" "$txn" &&
      apply_pending_source "$j_src" && restore_db && db_return_placed &&
      db_ensure_return "$txn" "$ACTIVE" && db_write_phase "done" "$before" || return 1
  fi
  db_finish_commit
)
# Shared offline/online consumer. Owns no locks or process/liveness decisions.
finish_pending_transaction() {
  if db_restore_pending; then db_run_restore || { sup_log '❌ 数据库回滚未提交或现场不明确；保留所有证据，保持停止'; return 1; }
  elif db_exists "$PENDF"; then
    apply_pending && db_barrier && rm -f "$PENDF" && db_barrier || return 1
    cleanup_committed_stage || sup_log '⚠️ 内核已切换；暂存清理未完成'
  fi
}
