#!/system/bin/sh
# 卸载时通过控制器的 PID / 进程组所有权验证停止，不直接信任可复用的 PID 文件。
case "$0" in */*) MODDIR=${0%/*} ;; *) MODDIR=. ;; esac
CTL="$MODDIR/agent2api-ctl"
DATA=/data/adb/agent2api

stop_rc=0
# 空脚本也会让 sh 返回 0，不能据此判定服务已停止并清除用户数据。
if [ ! -L "$CTL" ] && [ -f "$CTL" ] && [ -s "$CTL" ] && [ -r "$CTL" ]; then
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
# 清除标记仅对本次安装有效：停止失败可重试，成功重装后需重新确认。
# 想连数据一起删：卸载前先执行  su -c touch /data/adb/agent2api/.purge-on-uninstall
marker=$DATA/.purge-on-uninstall
if [ ! -L "$DATA" ] && [ ! -L "$marker" ] && [ -f "$marker" ]; then
  rm -rf "$DATA"
fi
