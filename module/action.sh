#!/system/bin/sh
# KernelSU / Magisk 管理器里的「操作」按钮：一键启动 / 停止
case "$0" in */*) MODDIR=${0%/*} ;; *) MODDIR=. ;; esac
CTL="$MODDIR/agent2api-ctl"

if sh "$CTL" is-running; then
  echo "正在停止 Agent2API…"
  if sh "$CTL" stop; then rc=0; else rc=$?; fi
else
  # is-running 只用 1 表示未运行。无法执行控制器等错误不能当作启动请求。
  rc=$?
  [ "$rc" -eq 1 ] || exit "$rc"
  echo "正在启动 Agent2API…"
  if sh "$CTL" start; then rc=0; else rc=$?; fi
fi
echo
sh "$CTL" status
status_rc=$?
# Keep the requested operation's failure even when the follow-up status succeeds.
[ "$rc" -eq 0 ] || exit "$rc"
exit "$status_rc"
