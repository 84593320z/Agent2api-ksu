#!/system/bin/sh
# ─────────────────────────────────────────────────────────────────────────────
# 由 agent2api-ctl 经 `busybox unshare -m` 调用：此时已在网关专属的新挂载命名空间里。
#
# 做的事：在这个命名空间里搭一个「最小根目录」，chroot 进去直接运行官方内核。
#
#   最小根（tmpfs，nosuid/nodev/noexec，只有本网关能看见）：
#     /data   ← rbind（内核、数据、插件、busybox、glibc 运行时都在 /data 下）
#     /dev    ← bind，非递归（只要 null / urandom 这些设备节点）
#     /proc   ← bind，非递归
#     /sys    ← bind，非递归（jemalloc 读透明大页设置，可缺）
#     /lib    ← 指向模块自带 glibc 的符号链接（另有 /lib/aarch64-linux-gnu、/usr/lib）
#     /etc    ← 网关专用的几个文件：resolv.conf nsswitch.conf hosts passwd group
#               localtime timezone os-release
#     /tmp    → /data/adb/agent2api/tmp
#
#   刻意不映射 /system /vendor /apex /storage /mnt /sdcard：官方内核与插件都用不到
#  （已逐个核对二进制里的路径）。少映射一个，就少一份对系统挂载的引用——
#   尤其是 SD 卡、U 盘这类会被拔掉的存储，不会因为网关握着引用而卸不干净。
#
# 为什么必须这样：
#   · 官方内核和官方插件都是 glibc 程序，解释器写死 /lib/ld-linux-aarch64.so.1。
#     插件是网关自己 spawn 的子进程，没有 /lib 就一个都起不来。
#   · 直接 exec 官方内核，让 /proc/self/exe 指向 agent2api-server 而非动态加载器。
#   · glibc 的 DNS 读 /etc/resolv.conf，Android 没有这个文件。
#
# 安全闸（任何一条不满足都不做任何挂载，直接退回兼容模式）：
#   1. 确认已身处新的挂载命名空间（不是父进程的，也不是 init 的）；
#   2. 把挂载树改成 private 后，逐行核对 /proc/self/mountinfo 里没有 shared 传播。
#   网关和插件全部退出后命名空间自动销毁，不留痕迹。不改 /system，不改 SELinux。
#
# 环境变量（agent2api-ctl 传入）：
#   A2A_BB A2A_LD A2A_LIB A2A_BIN A2A_ROOT A2A_ETC_SRC A2A_HOME A2A_TMP
#   A2A_MODEF A2A_PARENT_NS A2A_TZ_POSIX；A2A_PROBE=1 = 只自检、不启动网关
# ─────────────────────────────────────────────────────────────────────────────

bb() { "$A2A_BB" "$@"; }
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
log() { echo "[launch] $*"; }

# proc files normally have stat size zero. Read the whole table, validate its
# records, and distinguish zero matches from an unreadable/empty table.
probe_mount_count() {  # mountinfo, root, private|self|init
  LC_ALL=C awk -v r="$2" -v ns="$3" '
    $1 !~ /^[0-9]+$/ || $2 !~ /^[0-9]+$/ || $3 !~ /^[0-9]+:[0-9]+$/ || NF < 10 || $(NF-3) != "-" { bad=1; next }
    $5=="/" { root=1 }
    ns=="private" { for (i=7; i<NF-3; i++) if ($i ~ /^(shared|master|propagate_from):/) n++; next }
    $5 == r || index($5,r "/") == 1 || (ns=="init" && $(NF-1)=="a2a-root") { n++ }
    END { if (!NR || bad || (!root && (ns=="private" || (ns=="init" && !n)))) exit 1; print n+0 }' "$1" 2>/dev/null
}

SAFE=0
PROBE=${A2A_PROBE:-0}

legacy() {
  if [ "$PROBE" = 1 ]; then echo "PROBE_FAIL $1"; exit 1; fi
  log "⚠️ 隔离根目录不可用（$1），退回兼容模式：插件子进程不可用；内核更新请使用 KernelSU 模块管理页或运行 agent2api-ctl update"
  echo legacy > "$A2A_MODEF" 2>/dev/null
  export AGENT2API_SELF_UPDATE=0
  unset AGENT2API_DEPLOY
  [ -n "$A2A_TZ_POSIX" ] && export TZ="$A2A_TZ_POSIX"
  # 只有确认传播已是 private，才在本命名空间里给 /etc 叠一层 DNS 配置
  if [ "$SAFE" = 1 ]; then
    _re=$(readlink -f /etc 2>/dev/null); [ -d "$_re" ] || _re=/system/etc
    if bb mount -t overlay a2a-etc -o "lowerdir=$A2A_ETC_SRC:$_re" "$_re" 2>/dev/null; then
      log "DNS：已在私有命名空间叠加 resolv.conf（overlay）"
    else
      log "⚠️ overlay 不可用，域名解析可能失败"
    fi
  fi
  exec "$A2A_LD" --library-path "$A2A_LIB" "$A2A_BIN"
  log "❌ 无法执行 $A2A_LD"
  exit 127
}

[ -n "$A2A_BB" ] && [ -x "$A2A_BB" ] || legacy "找不到 busybox"
R=$A2A_ROOT
case "$R" in /data/adb/agent2api/run/?*) ;; *) legacy "隔离根路径异常：$R" ;; esac

# ── 安全闸 1：必须已身处新的挂载命名空间 ─────────────────────────────────────────
ME=$(readlink /proc/self/ns/mnt 2>/dev/null)
INIT=$(readlink /proc/1/ns/mnt 2>/dev/null)
if [ -z "$ME" ] || [ -z "$INIT" ] || [ -z "$A2A_PARENT_NS" ] || [ "$ME" = "$A2A_PARENT_NS" ] || [ "$ME" = "$INIT" ]; then
  legacy "未能确认已进入独立挂载命名空间"
fi

# ── 安全闸 2：挂载传播必须是 private（busybox unshare 默认就会改，这里再做一次并核对）──
bb mount --make-rprivate / 2>/dev/null
_prop=$(probe_mount_count /proc/self/mountinfo / private) || legacy "无法核实 /proc/self/mountinfo，不搭建隔离根"
[ "$_prop" = 0 ] || legacy "挂载传播没能改成 private（为免影响系统，不搭建隔离根）"
SAFE=1

# ── 最小根：tmpfs ──────────────────────────────────────────────────────────────
mkd "$R" || legacy "无法创建 $R"
bb mount -t tmpfs -o mode=0755,size=8m,nosuid,nodev,noexec a2a-root "$R" || legacy "无法挂载 tmpfs"
mkdir "$R/data" "$R/dev" "$R/proc" "$R/sys" "$R/etc" "$R/lib" "$R/usr" || legacy "无法创建根目录结构"

# /data 用 rbind：模块目录在部分 KernelSU 版本上是单独挂载的镜像（modules.img），
# 非递归绑定会看不到 glibc 运行时。$R 本身就在 /data 下，副本里会带上它自己，摘掉。
bb mount -o rbind /data "$R/data" || legacy "绑定 /data 失败"
bb umount -l "$R$R" 2>/dev/null

bb mount -o bind /dev "$R/dev" || legacy "绑定 /dev 失败"
bb mount -o bind /proc "$R/proc" 2>/dev/null || bb mount -t proc proc "$R/proc" 2>/dev/null || legacy "挂载 /proc 失败"
bb mount -o bind /sys "$R/sys" 2>/dev/null || bb mount -t sysfs sysfs "$R/sys" 2>/dev/null || log "⚠️ 挂载 /sys 失败（不影响运行）"
for n in null zero random urandom; do [ -c "$R/dev/$n" ] || legacy "/dev/$n 不可用"; done
[ -r "$R/proc/self/stat" ] || legacy "/proc 不可用"

# /lib：逐个链接到模块自带的 glibc，并补上 glibc 默认会搜的另外几个目录名
for f in "$A2A_LIB"/*; do [ -f "$f" ] && ln -s "$f" "$R/lib/${f##*/}"; done
ln -s . "$R/lib/aarch64-linux-gnu"
ln -s ../lib "$R/usr/lib"
ln -s "$A2A_TMP" "$R/tmp"
[ -e "$R/lib/ld-linux-aarch64.so.1" ] || legacy "找不到 ld-linux-aarch64.so.1"

# /etc：只放网关需要的文件
for f in resolv.conf nsswitch.conf passwd group localtime timezone; do
  [ -f "$A2A_ETC_SRC/$f" ] && cat "$A2A_ETC_SRC/$f" > "$R/etc/$f"
done
[ -s "$R/etc/resolv.conf" ] || legacy "缺少 resolv.conf"
# hosts 取系统当前的（去广告模块改过的也照样生效），但不允许大文件挤满 8 MiB tmpfs。
_hosts_ok=0
if [ -r /system/etc/hosts ]; then
  _hosts_bytes=$(wc -c < /system/etc/hosts 2>/dev/null | tr -d ' ')
  case $_hosts_bytes in ''|*[!0-9]*) _hosts_bytes=999999999 ;; esac
  if [ "$_hosts_bytes" -le 4194304 ]; then
    if cat /system/etc/hosts > "$R/etc/hosts" 2>/dev/null; then _hosts_ok=1
    else log "⚠️ 系统 hosts 未能完整复制；使用最小 hosts 文件"; fi
  else log "⚠️ 系统 hosts 超过 4 MiB；避免占满 tmpfs，使用最小 hosts 文件"; fi
fi
if [ "$_hosts_ok" -ne 1 ]; then
  printf '127.0.0.1 localhost\n::1 ip6-localhost\n' > "$R/etc/hosts" || legacy "无法创建 hosts 文件"
else
  grep -q localhost "$R/etc/hosts" 2>/dev/null || printf '127.0.0.1 localhost\n::1 ip6-localhost\n' >> "$R/etc/hosts"
fi
# os-release：面板「系统信息」里显示的系统版本
_rel=$(getprop ro.build.version.release 2>/dev/null | tr -cd '[:alnum:]._-')
_sdk=$(getprop ro.build.version.sdk 2>/dev/null | tr -cd '0-9')
printf 'NAME="Android"\nID=android\nVERSION_ID="%s"\nPRETTY_NAME="Android %s (API %s) · Root 模块"\n' \
  "$_rel" "${_rel:-?}" "${_sdk:-?}" > "$R/etc/os-release"

# ── 进去之前先在隔离根里试一次：内核的依赖能不能全部解析、busybox 能不能跑 ─────────────
_out=$(bb chroot "$R" /lib/ld-linux-aarch64.so.1 --list "$A2A_BIN" 2>&1)
if [ $? -ne 0 ] || printf '%s' "$_out" | grep -q 'not found'; then
  printf '%s\n' "$_out" | sed 's/^/[launch]   /'
  legacy "隔离根里加载不了内核"
fi
bb chroot "$R" "$A2A_BB" true 2>/dev/null || legacy "隔离根里执行不了 busybox"

probe_plugins() {
  local _p _name _out _why _rc=0 _any=0
  for _p in "$A2A_HOME"/plugins/*/*/*.wasm "$A2A_HOME"/plugins/*/*/bin/* "$A2A_HOME"/runtimes/bun/*/*/bun; do
    case "$_p" in "$A2A_HOME"/plugins/*/current/*) continue ;; esac
    [ -f "$_p" ] || [ -L "$_p" ] || continue
    _any=1; _name=${_p#"$A2A_HOME"/}; _name=${_name#plugins/}
    # File names are data, not additional lines of the probe protocol.
    _name=$(printf '%s' "$_name" | tr '\r\n' '??')
    case "$_p" in
      "$A2A_HOME"/plugins/*/*/bin/*)
        if [ -f "$_p" ] && [ ! -x "$_p" ]; then printf 'PROBE_PLUGIN_SKIP %s (不是可执行文件)\n' "$_name"; continue; fi ;;
      *.wasm)
        if [ -f "$_p" ] && [ -r "$_p" ] && [ -s "$_p" ]; then printf 'PROBE_PLUGIN_SKIP %s (WASM 文件非空，未验证运行时加载)\n' "$_name"
        else printf 'PROBE_PLUGIN_FAIL %s (WASM 文件缺失、不可读或为空)\n' "$_name"; _rc=1; fi
        continue ;;
    esac
    if [ ! -f "$_p" ] || [ ! -r "$_p" ] || [ ! -s "$_p" ] || [ ! -x "$_p" ]; then _why='文件缺失、为空、不可读或不可执行'
    elif _out=$(bb chroot "$R" /lib/ld-linux-aarch64.so.1 --list "$_p" 2>&1); then
      case "$_out" in
        *'not found'*) _why='缺少依赖' ;;
        *[![:space:]]*) printf 'PROBE_PLUGIN_OK %s\n' "$_name"; continue ;;
        *) printf 'PROBE_PLUGIN_UNKNOWN %s (加载器没有返回依赖信息)\n' "$_name"; _rc=1; continue ;;
      esac
    else _why="加载器退出码 $?"
    fi
    printf 'PROBE_PLUGIN_FAIL %s (%s)\n' "$_name" "$_why"; _rc=1
  done
  [ "$_any" = 1 ] || echo 'PROBE_PLUGIN_SKIP 未找到可检查的插件或 bun 运行时'
  return "$_rc"
}

probe_diagnostics() {  # core loader output, self mountinfo, init mountinfo
  local _rc=0 _n
  case "$1" in *[![:space:]]*) echo PROBE_CORE_OK ;; *) echo PROBE_CORE_UNKNOWN; _rc=1 ;; esac
  probe_plugins || _rc=1
  if bb --list 2>/dev/null | grep -qx nslookup; then
    if bb chroot "$R" "$A2A_BB" nslookup api.github.com >/dev/null 2>&1; then echo PROBE_DNS_OK; else echo PROBE_DNS_FAIL; fi
  else echo PROBE_DNS_SKIP; fi
  if _n=$(probe_mount_count "$2" "$R" self) && [ "$_n" -gt 0 ]; then echo "PROBE_MOUNTS $_n"
  else echo PROBE_MOUNTS_UNKNOWN; _rc=1; fi
  if ! _n=$(probe_mount_count "$3" "$R" init); then echo PROBE_LEAK_UNKNOWN; _rc=1
  elif [ "$_n" -gt 0 ]; then echo PROBE_LEAK; _rc=1
  else echo PROBE_NOLEAK; fi
  [ "$_rc" = 0 ] && echo PROBE_OK
  return "$_rc"
}

if [ "$PROBE" = 1 ]; then
  probe_diagnostics "$_out" /proc/self/mountinfo /proc/1/mountinfo
  exit $?
fi

# ── 进入隔离根，直接 exec 官方内核 ─────────────────────────────────────────────
echo chroot > "$A2A_MODEF" 2>/dev/null
# 保留 Docker 部署标记；与 prep_launch_env 一致，关闭上游内核原地替换，避免绕过模块的回滚流程。
# 内核通过 KernelSU 模块管理页或 CLI（agent2api-ctl update）更新；插件更新仍走上游管理面板。
export AGENT2API_DEPLOY=docker
export AGENT2API_SELF_UPDATE=0
if [ -s "$R/etc/localtime" ]; then unset TZ; elif [ -n "$A2A_TZ_POSIX" ]; then export TZ="$A2A_TZ_POSIX"; fi
unset A2A_PROBE
log "隔离根目录就绪：/data /dev /proc /sys + 网关专用 /lib /etc（$(grep -c " $R" /proc/self/mountinfo) 个挂载，只有本网关可见）"

exec "$A2A_BB" chroot "$R" "$A2A_BB" sh -c 'cd "$1" 2>/dev/null || cd /; exec "$2"' a2a "$A2A_HOME" "$A2A_BIN"
log "❌ chroot 失败"
exit 127
