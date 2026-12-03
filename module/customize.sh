#!/system/bin/sh
# KernelSU / APatch / Magisk 安装脚本（由管理器在刷入时 source 执行）
# 可用变量：$MODPATH $ARCH $API $BOOTMODE；可用函数：ui_print abort set_perm set_perm_recursive

DATA=/data/adb/agent2api

# 逐级建目录。不用 mkdir -p：busybox 的 -p 会从 "/" 开始逐级 mkdir，而部分设备上
# mkdir("/") 返回 EINVAL（不是 EEXIST），于是任何绝对路径都会报 "can't create directory '/'"。
# 这里只对确实不存在的那几级调用普通 mkdir（busybox 不行再试系统 toybox）。
mkd() {
  for _mp in "$@"; do
    _mq=${_mp%/}; _ml=""
    while [ -n "$_mq" ] && [ ! -d "$_mq" ]; do _ml="$_mq $_ml"; _mn=${_mq%/*}; [ "$_mn" = "$_mq" ] && break; _mq=$_mn; done
    for _mx in $_ml; do
      mkdir "$_mx" 2>/dev/null || /system/bin/mkdir "$_mx" 2>/dev/null || [ -d "$_mx" ] \
        || { echo "无法创建目录：$_mx" >&2; return 1; }
    done
  done
  return 0
}

ui_print "*********************************************"
ui_print "  Agent2API 网关 · Root 模块版"
ui_print "  内核来自 aimod-cc/Agent2API（AGPL-3.0）"
ui_print "*********************************************"

[ "$ARCH" = "arm64" ] || abort "! 只支持 arm64-v8a 设备（当前：$ARCH）"
[ "${API:-0}" -ge 24 ] || abort "! 需要 Android 7.0（API 24）及以上"

FREE=$(df -Pk /data 2>/dev/null | awk 'END{print $4+0}')
if [ "${FREE:-0}" -gt 0 ] && [ "$FREE" -lt 204800 ]; then
  abort "! /data 空闲不足 200 MB（当前 $((FREE / 1024)) MB）：内核快照、数据库备份和更新都需要空间"
fi
if [ -f /data/adb/agent2api/run/supervisor.pid ] && kill -0 "$(cat /data/adb/agent2api/run/supervisor.pid)" 2>/dev/null; then
  ui_print "- 检测到网关正在运行：它会继续用旧版本，重启手机后切换到新模块"
fi

ui_print "- 设置权限"
set_perm_recursive "$MODPATH" 0 0 0755 0644
set_perm_recursive "$MODPATH/runtime/lib" 0 0 0755 0755
set_perm "$MODPATH/core/agent2api-server" 0 0 0755
for f in agent2api-ctl service.sh action.sh uninstall.sh libexec/launch.sh; do
  [ -f "$MODPATH/$f" ] && set_perm "$MODPATH/$f" 0 0 0755
done
[ -s "$MODPATH/module.prop" ] || abort "! 缺少 module.prop，安装包可能已损坏"
[ -s "$MODPATH/core/.core-sha256" ] || abort "! 缺少内核完整性校验文件，安装中止"

ui_print "- 检查 glibc 运行时能否在本机加载内核"
OUT=$("$MODPATH/runtime/lib/ld-linux-aarch64.so.1" --library-path "$MODPATH/runtime/lib" \
      --list "$MODPATH/core/agent2api-server" 2>&1)
if [ $? -ne 0 ] || echo "$OUT" | grep -q "not found"; then
  ui_print "$OUT"
  abort "! glibc 运行时无法加载内核，安装中止"
fi
ui_print "  ✓ 通过"

ui_print "- 检查隔离运行环境"
BB=""
for b in /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
  [ -x "$b" ] && { BB=$b; break; }
done
MISSING=""
if [ -n "$BB" ]; then
  for a in unshare chroot nsenter mount setsid; do
    "$BB" --list 2>/dev/null | grep -qx "$a" || MISSING="$MISSING $a"
  done
else
  MISSING=" busybox"
fi
if [ -z "$MISSING" ]; then
  ui_print "  ✓ busybox 具备 unshare / chroot / nsenter：支持隔离运行与插件"
else
  ui_print "! 缺少：$MISSING"
  ui_print "  将以兼容模式运行：网关可用，插件进程不可用"
fi

ui_print "- 准备数据目录 $DATA"
for d in "$DATA" "$DATA/home" "$DATA/logs" "$DATA/run" "$DATA/tmp" "$DATA/etc" "$DATA/core"; do
  mkd "$d" || abort "! 无法创建 $d"
done
chmod 0700 "$DATA"
rm -f "$DATA/run/stop"
if [ ! -f "$DATA/agent2api.env" ]; then
  cat > "$DATA/agent2api.env" <<'EOF'
# Agent2API 用户配置：这里的同名项覆盖 /data/adb/modules/agent2api/defaults/agent2api.env
# 可配置项及说明见那个文件。推荐在模块管理页里修改，或用 agent2api-ctl set KEY VALUE。
EOF
  chmod 0600 "$DATA/agent2api.env"
  ui_print "  已生成用户配置（首次安装）"
else
  ui_print "  保留已有配置与数据（账号、网关 Key、插件、请求记录不受影响）"
  ui_print "  若模块自带内核比当前使用的新，下次启动时自动切换"
fi

ui_print ""
ui_print "✅ 安装完成，重启后自动在后台运行。"
ui_print "   面板  http://127.0.0.1:3065/   （手机版 /m）"
ui_print "   API   http://127.0.0.1:3065/v1"
ui_print ""
ui_print "   首次使用：打开面板注册管理员 →「网关 Key」页建一把 Key"
ui_print "   → 客户端 base_url 填上面的 API 地址。"
ui_print "   管理及内核更新：在 KernelSU 管理器里点开本模块，进入模块 WebUI。"
ui_print "   本模块不修改 /system、不挂载任何系统分区、不改 SELinux 策略。"
