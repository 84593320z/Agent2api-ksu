#!/system/bin/sh
# KernelSU / Magisk 管理器里的「操作」按钮：一键启动 / 停止
MODDIR=${0%/*}
CTL="$MODDIR/agent2api-ctl"

if sh "$CTL" is-running; then
  echo "正在停止 Agent2API…"
  if sh "$CTL" stop; then rc=0; else rc=$?; fi
else
  echo "正在启动 Agent2API…"
  if sh "$CTL" start; then rc=0; else rc=$?; fi
fi
echo
sh "$CTL" status
status_rc=$?
# Keep the requested operation's failure even when the follow-up status succeeds.
[ "$rc" -eq 0 ] || exit "$rc"
exit "$status_rc"
