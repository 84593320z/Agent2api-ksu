#!/system/bin/sh
# KernelSU / APatch / Magisk 安装脚本（由管理器在刷入时 source 执行）
# 可用变量：$MODPATH $ARCH $API $BOOTMODE；可用函数：ui_print abort set_perm set_perm_recursive

DATA=/data/adb/agent2api

# 逐级建目录。不用 mkdir -p：busybox 的 -p 会从 "/" 开始逐级 mkdir，而部分设备上
# mkdir("/") 返回 EINVAL（不是 EEXIST），于是任何绝对路径都会报 "can't create directory '/'"。
# 这里只对确实不存在的那几级调用普通 mkdir（busybox 不行再试系统 toybox）。
mkd() {
  [ ! -L "$1" ] || return 1
  [ ! -d "$1" ] || return 0
  [ ! -e "$1" ] || return 1
  case "$1" in */*) [ -d "${1%/*}/" ] || mkd "${1%/*}" || return 1 ;; esac
  mkdir -m 0700 "$1" 2>/dev/null || /system/bin/mkdir -m 0700 "$1" 2>/dev/null || [ -d "$1" ] || return 1
  [ -d "$1" ] && [ ! -L "$1" ]
}

# 仅供安装提示：不执行旧/新 ctl，不探测端口，也不向 PID 发信号。取不到完整证据就不提示。
installed_supervisor_pid() (
  record=$DATA/run/supervisor.pid
  [ ! -L "$DATA" ] && [ ! -L "$DATA/run" ] && [ ! -L "$record" ] && [ -f "$record" ] || exit 1
  [ "$(wc -c < "$record")" -le 69 ] || exit 1  # PID(10) START(20) BOOT(36), 两个空格和 LF
  IFS=' ' read -r pid start boot extra < "$record" || exit 1
  case "$pid" in ''|0*|1|*[!0-9]*) exit 1 ;; esac
  [ "${#pid}" -le 10 ] && [ -z "$extra" ] || exit 1
  line=$pid
  if [ -n "$start$boot" ]; then
    case "$start" in ''|*[!0-9]*) exit 1 ;; esac
    IFS= read -r current_boot < /proc/sys/kernel/random/boot_id &&
      [ -n "$boot" ] && [ "$boot" = "$current_boot" ] || exit 1
    line="$pid $start $boot"
  fi
  # 固定这一次 /proc 目录查找；即使 PID 被复用，不跨两次路径查找拼接证据。
  cd "/proc/$pid" || exit 1
  # 安装目录可能是 modules_update；只认正式模块里旧守护进程的精确可执行文件和 argv。
  ctl=/data/adb/modules/agent2api/agent2api-ctl
  matched=0
  for shell in sh /system/bin/sh /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
    case "$shell" in */busybox) bin=$shell; set -- "$shell" sh ;; *) bin=/system/bin/sh; set -- "$shell" ;; esac
    # Android 的 ash/mksh 支持 -ef：核对 inode，不把可伪造的 argv[0] 当作程序身份。
    # shellcheck disable=SC3013
    [ "$bin" -ef exe ] || continue
    if printf '%s\0' "$@" "$ctl" _supervise | cmp -s - cmdline; then matched=1; break; fi
  done
  [ "$matched" = 1 ] && IFS= read -r info < stat || exit 1
  case "$info" in "$pid ("*') '*) ;; *) exit 1 ;; esac
  # comm 可包含空格和右括号。去掉最后的 ') ' 后，pgrp/sid/starttime 分别为第 3/4/20 项。
  set -f; IFS=' '
  # shellcheck disable=SC2086
  set -- ${info##*) }
  [ "$#" -ge 20 ] && [ "$3:$4" = "$pid:$pid" ] || exit 1
  case "$1" in R|S|D) ;; *) exit 1 ;; esac
  case "${20}" in ''|*[!0-9]*) exit 1 ;; esac
  [ -z "$start" ] || [ "$start" = "${20}" ] || exit 1
  # 精确回读也排除多行、截断、NUL、非标准空白和已被替换成另一代的记录。
  printf '%s\n' "$line" | cmp -s - "$record" || exit 1
  printf '%s\n' "$pid"
)

# Keep old bare-PID records readable after reboot without granting signal authority.
# A boot-bound file stamp is only a stale hint, never process ownership.
remember_legacy_pid() (
  umask 077
  file=$1; mark=$1.legacy-boot
  case "$file" in "$DATA/run/supervisor.pid"|"$DATA/run/gateway.pid"|"$DATA/run/ticker.pid") ;; *) exit 1 ;; esac
  [ -d "$DATA/run" ] && [ ! -L "$DATA/run" ] && [ -f "$file" ] && [ ! -L "$file" ] || exit 1
  [ ! -L "$mark" ] && { [ ! -e "$mark" ] || [ -f "$mark" ]; } || exit 1
  # Android may reassign dm device numbers across reboot; do not pin st_dev.
  sig=$(stat -c '%i:%s:%Y:%Z' "$file") && [ "$(wc -c < "$file")" -le 11 ] || exit 1
  IFS= read -r boot < /proc/sys/kernel/random/boot_id || exit 1
  printf '%s\n' "$boot" | grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' || exit 1
  IFS= read -r pid < "$file" || exit 1
  case "$pid" in ''|0*|1|*[!0-9]*) exit 1 ;; esac
  [ "${#pid}" -le 10 ] && printf '%s\n' "$pid" | cmp -s - "$file" || exit 1
  # Preserve a still-matching older attestation. Re-stamping it with this
  # boot on every reinstall would lose the pre-reboot observation and could
  # leave a reused live PID conservatively blocking startup until reboot.
  if [ -f "$mark" ] && [ ! -L "$mark" ]; then
    { IFS=' ' read -r oldboot oldpid oldsig && ! IFS= read -r extra && [ -z "$extra" ]; } < "$mark" || :
    if [ -n "$oldboot" ] && [ "$oldpid" = "$pid" ] && [ "$oldsig" = "$sig" ] &&
       printf '%s %s %s\n' "$oldboot" "$oldpid" "$oldsig" | cmp -s - "$mark"; then
      printf '%s\n' "$oldboot" | grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' && exit 0
    fi
  fi
  tmp=$(mktemp "$mark.XXXXXX") || exit 1
  trap 'rm -f "$tmp"' 0
  trap 'exit 1' HUP INT TERM
  printf '%s %s %s\n' "$boot" "$pid" "$sig" > "$tmp" &&
    [ ! -L "$file" ] && [ "$(stat -c '%i:%s:%Y:%Z' "$file")" = "$sig" ] &&
    mv -f "$tmp" "$mark"
)

# A v1.7 supervisor can exit cleanly without unlinking launch.conf. Observe
# that exact file BEFORE reboot, independently of any surviving PID records.
# Never remove a live record, source its contents, or infer that a writer exited.
remember_legacy_launch() (
  umask 077
  file=$DATA/run/launch.conf; mark=$file.legacy-boot
  [ -d "$DATA/run" ] && [ ! -L "$DATA/run" ] && [ -f "$file" ] && [ ! -L "$file" ] || exit 1
  [ ! -L "$mark" ] && { [ ! -e "$mark" ] || [ -f "$mark" ]; } || exit 1
  # Bound the read from stat data first. Keep this signature across the read so
  # a replacement or in-place rewrite cannot be attested as the observed row.
  sig=$(stat -c '%i:%s:%Y:%Z' "$file") || exit 1
  size=${sig#*:}; size=${size%%:*}
  case "$size" in ''|*[!0-9]*) exit 1 ;; esac
  [ "${#size}" -le 3 ] && [ "$size" -le 192 ] || exit 1
  IFS= read -r line < "$file" || exit 1
  [ "$(stat -c '%i:%s:%Y:%Z' "$file")" = "$sig" ] || exit 1
  # A matching first line is not enough: reject trailing rows, NULs, and
  # missing final LF before either silently skipping or creating a marker.
  printf '%s\n' "$line" | cmp -s - "$file" || exit 1
  # Modern records are already boot-bound (pid start boot|host|proxy|panel);
  # they need no migration mark. A private success token distinguishes this
  # case without reserving a failure status that an external tool can return.
  if printf '%s\n' "$line" | grep -Eq '^[1-9][0-9]{0,9} [1-9][0-9]{0,19} [0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}[|][0-9a-fA-F:.]+[|][1-9][0-9]{0,4}[|][1-9][0-9]{0,4}$'; then
    printf '%s' modern
    exit 0
  fi
  # Only the old three-field shape. The controller also validates the IP and port ranges.
  printf '%s\n' "$line" | grep -Eq '^[0-9a-fA-F:.]+[|][1-9][0-9]{0,4}[|][1-9][0-9]{0,4}$' || exit 1
  [ "$size" -le 64 ] || exit 1
  IFS= read -r boot < /proc/sys/kernel/random/boot_id || exit 1
  printf '%s\n' "$boot" | grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' || exit 1
  if [ -f "$mark" ] && [ ! -L "$mark" ]; then
    oldboot= oldsig= oldline= extra=
    { IFS=' ' read -r oldboot oldsig oldline && ! IFS= read -r extra && [ -z "$extra" ]; } < "$mark" || :
    if [ -n "$oldboot" ] && [ -n "$oldsig" ] && [ "$oldline" = "$line" ] &&
       printf '%s\n' "$oldboot" | grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' &&
       printf '%s %s %s\n' "$oldboot" "$oldsig" "$oldline" | cmp -s - "$mark" &&
       [ "$oldsig" = "$sig" ] && printf '%s\n' "$line" | cmp -s - "$file" &&
       [ "$(stat -c '%i:%s:%Y:%Z' "$file")" = "$sig" ]; then exit 0; fi
  fi
  tmp=$(mktemp "$mark.XXXXXX") || exit 1
  trap 'rm -f "$tmp"' 0
  trap 'exit 1' HUP INT TERM
  printf '%s %s %s\n' "$boot" "$sig" "$line" > "$tmp" &&
    printf '%s\n' "$line" | cmp -s - "$file" && [ ! -L "$file" ] &&
    [ "$(stat -c '%i:%s:%Y:%Z' "$file")" = "$sig" ] && mv -f "$tmp" "$mark"
)

# 安装时不能 source ctl / 配置，也不能先运行包内程序。用管理器提供的工具按
# ctl 的 core_tree_sha 格式核对内核封印；不写入/修复封印。临时文件不在 core 树内。
verify_bundled_core() (
  umask 077
  cd "$MODPATH/core" || exit 1
  expected=$(cat .core-sha256) || exit 1
  case "$expected" in ''|*[!0-9a-f]*) exit 1 ;; esac
  [ "${#expected}" -eq 64 ] || exit 1
  scratch=$(mktemp -d ../.a2a-hash.XXXXXX) || exit 1
  trap 'rm -rf "$scratch"' 0
  trap 'exit 1' HUP INT TERM
  hash_file() {
    row=$(sha256sum < "$1") || return 1
    printf '%s\n' "${row%% *}"
  }
  server=$(hash_file agent2api-server) || exit 1
  version=absent
  if [ -f VERSION ]; then version=$(hash_file VERSION) || exit 1; fi
  # 排序的是完整的「哈希  ./相对路径」行（包括两个空格），不是路径。
  # 不依赖 BusyBox find 的 -exec ... {} +。用 NUL 分隔路径（含空格也不拆分）；
  # 分步检查枚举、子命令哈希和排序的退出码，不把不完整的清单当作成功。
  (cd ui && find . -type f -print0) > "$scratch/paths" || exit 1
  [ -s "$scratch/paths" ] || exit 1
  # standalone ash 能调用的 applet 不一定在 xargs 子进程的 PATH 中。
  if [ -n "${1:-}" ]; then set -- "$1" sha256sum; else set -- sha256sum; fi
  (cd ui && xargs -0 "$@") < "$scratch/paths" > "$scratch/files" || exit 1
  [ -s "$scratch/files" ] || exit 1
  printf 'server %s\nversion %s\n' "$server" "$version" > "$scratch/manifest" || exit 1
  LC_ALL=C sort "$scratch/files" >> "$scratch/manifest" || exit 1
  actual=$(hash_file "$scratch/manifest") || exit 1
  [ "$actual" = "$expected" ]
)

ui_print "*********************************************"
ui_print "  Agent2API 网关 · Root 模块版"
ui_print "  内核来自 aimod-cc/Agent2API（AGPL-3.0）"
ui_print "*********************************************"

[ "$ARCH" = "arm64" ] || abort "! 只支持 arm64-v8a 设备（当前：$ARCH）"
[ "${API:-0}" -ge 24 ] || abort "! 需要 Android 7.0（API 24）及以上"

# 区分 df 无可用读数和确实只剩 0 KiB，避免满盘时继续安装。
FREE=$(df -Pk /data 2>/dev/null | awk 'END{if ($4 ~ /^[0-9]+$/) print $4}')
if [ -n "$FREE" ] && [ "$FREE" -lt 204800 ]; then
  abort "! /data 空闲不足 200 MB（当前 $((FREE / 1024)) MB）：内核快照、数据库备份和更新都需要空间"
fi
if live_pid=$(installed_supervisor_pid 2>/dev/null); then
  ui_print "- 检测到现有 Agent2API 守护进程（PID $live_pid）；本次安装不会重启它。"
fi

ui_print "- 核对模块入口和内核内容"
[ -d "$MODPATH" ] && [ ! -L "$MODPATH" ] || abort "! 无效模块目录"
BAD=$(find "$MODPATH" ! -type f ! -type d -print) || abort "! 无法检查安装包"
[ -z "$BAD" ] || abort "! 安装包中存在链接或特殊文件"
for f in module.prop agent2api-ctl service.sh action.sh uninstall.sh libexec/launch.sh \
         libexec/db-snapshot.sh libexec/db-transaction.sh libexec/release-json.awk \
         defaults/agent2api.env webroot/index.html runtime/lib/ld-linux-aarch64.so.1 \
         core/.core-sha256 core/agent2api-server core/ui/index.html; do
  [ ! -L "$MODPATH/$f" ] && [ -f "$MODPATH/$f" ] && [ -s "$MODPATH/$f" ] || abort "! 缺少非空普通文件：$f"
done
BB="" APPLETS="" HASH_BB=""
for b in /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
  [ -x "$b" ] && { BB=$b; break; }
done
if [ -n "$BB" ]; then
  APPLETS=$("$BB" --list 2>/dev/null) || APPLETS=""
  if printf '%s\n' "$APPLETS" | grep -qx sha256sum; then HASH_BB=$BB; fi
fi
verify_bundled_core "$HASH_BB" || abort "! 内核内容校验失败，未加载内核，安装中止"

ui_print "- 设置权限"
set_perm_recursive "$MODPATH" 0 0 0755 0644 || abort "! 无法设置模块权限"
set_perm_recursive "$MODPATH/runtime/lib" 0 0 0755 0755 || abort "! 无法设置运行库权限"
for f in "$MODPATH/core/agent2api-server" "$MODPATH/agent2api-ctl" "$MODPATH/service.sh" \
         "$MODPATH/action.sh" "$MODPATH/uninstall.sh" "$MODPATH"/libexec/*.sh; do
  set_perm "$f" 0 0 0755 && [ -x "$f" ] || abort "! 无法设置可执行权限：$f"
done

ui_print "- 检查 glibc 运行时能否在本机加载内核"
if ! OUT=$("$MODPATH/runtime/lib/ld-linux-aarch64.so.1" --library-path "$MODPATH/runtime/lib" \
           --list "$MODPATH/core/agent2api-server" 2>&1) || printf '%s\n' "$OUT" | grep -q "not found"; then
  ui_print "$OUT"
  abort "! glibc 运行时无法加载内核，安装中止"
fi
ui_print "  ✓ 通过"

ui_print "- 检查隔离运行环境"
MISSING=""
if [ -n "$BB" ]; then
  for a in unshare chroot mount setsid; do
    printf '%s\n' "$APPLETS" | grep -qx "$a" || MISSING="$MISSING $a"
  done
else
  MISSING=" busybox"
fi
if [ -z "$MISSING" ]; then
  ui_print "  ✓ busybox 具备隔离启动所需工具；实际运行模式以启动自检为准"
else
  ui_print "! 缺少：$MISSING"
  ui_print "  可能退回兼容模式（插件进程不可用）；缺少 setsid 时可能无法启动后台服务"
fi

ui_print "- 准备数据目录 $DATA"
mkd "$DATA" || abort "! 无法创建 $DATA"
chmod 0700 "$DATA" || abort "! 无法保护数据目录 $DATA"
for d in home logs run tmp etc core; do
  mkd "$DATA/$d" || abort "! 无法创建 $DATA/$d"
done
CFG="$DATA/agent2api.env"
if [ -e "$CFG" ] || [ -L "$CFG" ]; then
  [ -f "$CFG" ] && [ ! -L "$CFG" ] || abort "! 用户配置不是普通文件：$CFG"
  chmod 0600 "$CFG" || abort "! 无法保护已有用户配置"
  ui_print "  保留已有配置与数据（账号、网关 Key、插件、请求记录不受影响）"
  ui_print "  若模块自带内核比当前使用的新，下次启动时自动切换"
else
  # 先私下写完再发布；ln 不会覆盖并发创建的用户配置。
  (
    umask 077
    tmp_cfg=$(mktemp "$DATA/.agent2api.env.XXXXXX") || exit 1
    trap 'rm -f "$tmp_cfg"' 0
    trap 'exit 1' HUP INT TERM
    cat > "$tmp_cfg" <<'EOF' || exit 1
# Agent2API 用户配置：这里的同名项覆盖 /data/adb/modules/agent2api/defaults/agent2api.env
# 可配置项及说明见那个文件。推荐在模块管理页里修改，或用 agent2api-ctl set KEY VALUE。
EOF
    chmod 0600 "$tmp_cfg" && ln "$tmp_cfg" "$CFG" && [ -f "$CFG" ] && [ ! -L "$CFG" ]
  ) || abort "! 无法创建或保护用户配置：$CFG"
  ui_print "  已生成用户配置（首次安装）"
fi
# 保留正在处理的停止请求。下次 ctl start 会在取得生命周期锁后清除该标记。
for role in supervisor gateway ticker; do
  remember_legacy_pid "$DATA/run/$role.pid" 2>/dev/null || :
done
if [ -e "$DATA/run/launch.conf" ] || [ -L "$DATA/run/launch.conf" ]; then
  if launch_result=$(remember_legacy_launch 2>/dev/null); then
    [ "$launch_result" = modern ] || ui_print "  已为现存监听记录登记跨重启核验线索；重启后控制器会重新检查"
  else
    ui_print "⚠️ 发现现存监听记录，但未能登记跨重启核验线索；保留记录与数据。若管理页仍显示状态未知，请查看安装日志和开机日志，不要强行启动或删除记录。"
  fi
fi

# 仅在所有安装检查和写入成功后废止旧决定。此前任何一步中止，仍可按原决定重试卸载。
PURGE_MARKER="$DATA/.purge-on-uninstall"
if [ ! -L "$PURGE_MARKER" ] && [ -f "$PURGE_MARKER" ]; then
  rm -f "$PURGE_MARKER" && [ ! -e "$PURGE_MARKER" ] || abort "! 无法废止上一次安装遗留的卸载清除决定"
  ui_print "  已废止上一次安装遗留的卸载清除决定；默认保留数据，如需清除请在卸载前重新确认。"
fi

ui_print ""
ui_print "✅ 安装完成。重启后新模块生效。"
ui_print "   只有启用开机自启时才会尝试启动网关；未启用时，可在模块 WebUI 手动启动。"
ui_print "   网关启动后，在模块 WebUI 查看面板和 API 地址；两者的端口可以不同。"
ui_print ""
ui_print "   首次使用：打开面板注册管理员 →「网关 Key」页建一把 Key"
ui_print "   → 客户端 base_url 填实际的 API 地址（以 /v1 结尾）。"
ui_print "   管理及内核更新：在 KernelSU 管理器里点开本模块，进入模块 WebUI。"
ui_print "   本模块不修改 /system、不挂载任何系统分区、不改 SELinux 策略。"
