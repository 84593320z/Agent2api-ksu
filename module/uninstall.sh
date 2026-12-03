#!/system/bin/sh
# 卸载时通过控制器的 PID / 进程组所有权验证停止，不直接信任可复用的 PID 文件。
MODDIR=${0%/*}
CTL="$MODDIR/agent2api-ctl"
DATA=/data/adb/agent2api

stop_rc=0
if [ -r "$CTL" ]; then
  sh "$CTL" stop || stop_rc=$?
else
  echo "无法访问 agent2api-ctl；为避免 PID 复用误杀，不直接向 PID 文件发信号。" >&2
  stop_rc=127
fi

if [ "$stop_rc" -ne 0 ]; then
  echo "控制器停止失败（退出码 $stop_rc）；保留进程状态文件和数据。" >&2
  exit "$stop_rc"
fi

# 默认保留数据：账号凭据、网关 Key、插件、请求记录都在 $DATA/home，重装模块即可原样恢复。
# 想连数据一起删：卸载前先执行  su -c touch /data/adb/agent2api/.purge-on-uninstall
if [ -f "$DATA/.purge-on-uninstall" ]; then
  rm -rf "$DATA"
fi
