#!/system/bin/sh
# 开机 late_start 阶段执行：等系统启动完成后拉起网关守护进程
case "$0" in */*) MODDIR=${0%/*} ;; *) MODDIR=. ;; esac
CTL="$MODDIR/agent2api-ctl"
DATA=/data/adb/agent2api
LOGD="$DATA/logs"
BOOTLOG="$LOGD/boot.log"
# 按字节保留最新 64 KiB，包含最近一次启动的退出码。
BOOTLOG_MAX=65536

until [ "$(getprop sys.boot_completed)" = "1" ]; do sleep 3; done
sleep 5   # 留点时间给网络栈

# 单级 mkdir，避免部分设备的 busybox mkdir -p 从 / 开始时报 EINVAL。
make_dir() {
  [ ! -L "$1" ] || return 1
  [ -d "$1" ] || (umask 077; mkdir "$1") || [ -d "$1" ]
}
regular_or_missing() {
  [ ! -L "$1" ] && { [ ! -e "$1" ] || [ -f "$1" ]; }
}
trim_bootlog() (
  regular_or_missing "$BOOTLOG" || exit 1
  [ -e "$BOOTLOG" ] || exit 0
  bytes=$(stat -c %s "$BOOTLOG") || exit 1
  [ "$bytes" -le "$BOOTLOG_MAX" ] && exit 0
  umask 077
  trimmed=$(mktemp "$LOGD/.boot.log.XXXXXX") || exit 1
  trap 'rm -f "$trimmed"' 0
  trap 'exit 1' HUP INT TERM
  tail -c "$BOOTLOG_MAX" "$BOOTLOG" > "$trimmed" &&
    regular_or_missing "$BOOTLOG" && mv -f "$trimmed" "$BOOTLOG"
)
boot_warn() {
  printf 'Agent2API: %s\n' "$*" >&2
  [ ! -x /system/bin/log ] || /system/bin/log -p w -t Agent2API "boot: $*" || :
}

# 运行状态由 controller 按进程所有权处理；不删除手动启动刚写入的状态或锁。
autostart=$(sh "$CTL" get A2A_AUTOSTART) || {
  rc=$?
  boot_warn "无法读取开机自启配置，跳过启动（退出码 $rc）"
  exit "$rc"
}
case "$autostart" in
  0) sh "$CTL" desc; exit 0 ;;
  1) ;;
  *) boot_warn "开机自启配置无效，跳过启动"; exit 1 ;;
esac

# 三条日志路径共用同一标记。只允许控制器内部重新观察，不重发 start。
export A2A_BOOT_START=1

# 先打开并试写日志；一旦调用了 controller，即使后续日志写入失败也不重试。
# 修剪失败时走无日志路径，但仍只调用一次 controller。
if make_dir "$DATA" && make_dir "$LOGD" && trim_bootlog; then
  saved_umask=$(umask)
  umask 077
  started=0 recorded=0
  {
    umask "$saved_umask"
    if printf '\n[%s] agent2api-ctl start\n' "$(date '+%F %T')"; then
      started=1
      if sh "$CTL" start; then rc=0; else rc=$?; fi
      printf '[%s] agent2api-ctl start exit=%s\n' "$(date '+%F %T')" "$rc" && recorded=1
    fi
  } >> "$BOOTLOG" 2>&1 || :
  umask "$saved_umask"
  if [ "$started" = 1 ]; then
    [ "$recorded" = 1 ] || boot_warn "无法写入 $BOOTLOG；agent2api-ctl start exit=$rc"
    trim_bootlog || boot_warn "无法限制 $BOOTLOG 大小"
    exit "$rc"
  fi
fi

boot_warn "无法写入 $BOOTLOG；继续启动"
if [ -x /system/bin/log ]; then
  if output=$(sh "$CTL" start 2>&1); then rc=0; else rc=$?; fi
  if [ -n "$output" ]; then
    printf '%s\n' "$output" | while IFS= read -r line; do boot_warn "start: $line"; done
  fi
  boot_warn "agent2api-ctl start exit=$rc"
  exit "$rc"
fi
sh "$CTL" start
