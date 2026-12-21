# Agent2API KernelSU / APatch / Magisk Module

基于 [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API)（AGPL-3.0）打包的 Android arm64 Root 模块，提供独立 glibc 隔离运行环境、KernelSU WebUI 管理面板及在线热更新能力。

**[v1.8.4](https://github.com/84593320z/Agent2api-ksu/releases/tag/v1.8.4) 是当前稳定版。** 内置 Agent2API Core 更新至 v3.7.4。修复从 v1.7 升级后，旧监听配置与更早开机留下的就绪记录同时存在时，管理页显示 `unknown:legacy_listener`、开机启动被误拦截的问题。管理页新增开机日志，安装器会提示旧监听记录的登记结果。升级前请先备份数据；手动编辑过配置的用户请核对下方的兼容性说明。

随附上游正式版 [Agent2API v3.7.4](https://github.com/aimod-cc/Agent2API/releases/tag/v3.7.4)。ARM64 服务端与上游发布包逐字节相同。302 个界面文件中，297 个保持原样，另 5 个调整了移动缓存、插件主题与菜单恢复、存储不可用时的降级和移动端配色。详见[来源与改动清单](module/core/UPSTREAM-NOTICE)。移动端沿用原有 Service Worker 注册方式，不保证所有浏览器或入口均可离线使用。发布构建还会把通过 `release-check` 的提交、原始 tag ref 对象 ID、展开后的 commit 和 ZIP 摘要写入同一次运行的 `release-provenance.json`；发布前重新读取远端展开 tag 并逐项比对，读取失败或不一致都会中止。

**启动时的“网关状态未知”**：控制器会复核进程启动时间和打开文件的身份，区分文件描述符编号被复用与数据库仍被占用。扫描前后还会比对主库、WAL、SHM 和回滚日志的存在性、设备号和 inode。检查仍有疑问时拒绝启动，不把读取失败当作已停写。两次观察不能替代数据库锁。

若健康检查期间网关、守护进程或运行记录发生变化，命令行和管理页会撤销旧状态。管理页同时禁用写操作、隐藏访问地址，并使先前打开的确认框失效。本版修复已在隔离环境中验证，尚未完成 Android 真机回归。

## 安装与升级

1. 适用于 Android 7.0（API 24）及以上的 arm64 设备。安装器要求 `/data` 至少有 200 MiB 可用空间。已有数据库还需为快照和内核切换预留额外空间。
2. 升级前先用管理页停止网关，确认已停止后，独立备份私有数据目录 `/data/adb/agent2api`。其中包含账号和密钥，请妥善保管备份。
3. 在发布页下载对应版本的模块 ZIP 并核对同名 `.zip.sha256`，再在 KernelSU、APatch 或 Magisk 管理器中安装 ZIP 并重启设备。不要刷入 GitHub 自动生成的源码归档。
4. 打开管理页检查实际运行版本、健康状态和监听端口。关闭了开机自启的设备需要手动启动。首次安装默认只在本机监听 `127.0.0.1:3065`，请先在本机面板注册管理员，再按需配置局域网访问。

升级保留已有用户配置。安装成功会撤销上一次安装遗留的卸载清除决定；如需清除数据，须在本次安装中重新选择。管理器禁用或移除模块时会尝试停止网关，请确认实际停机结果。

模块仅在备份条件满足且目标未被屏蔽时自动切换到更新的内核，保留更高版本。已在线升级到同版本的设备会核对服务端摘要，匹配后才使用模块附带的界面。后续在线更新由模块管理，默认仅提醒正式版更新。

**手工配置兼容性**：如果改过 `/data/adb/agent2api/agent2api.env`，升级前请核对写法。用户配置按字面值读取，不再作为 Shell 脚本执行。每行只写一项，例如 `AGENT2API_PROXY_PORT=3065`；允许缩进、`export`、空行、`#` 注释和空值。行尾注释前留空白，含空格的值用引号包裹。不要使用命令、变量展开、多行赋值或模块保留键。可用项见[默认配置](module/defaults/agent2api.env)。

遇到不支持的写法，控制器会提示行号并保留原文件；请手动修改或注释对应行，再重试读取。此时仍可用控制器停止网关。设置或重置某项会移除该项的所有旧赋值，包括缩进和带 `export` 的行。管理页仅在确认 DNS 覆盖已移除且读回的地址与模块默认值相同时报告重置成功。

## 特性

- **系统无侵入**：不修改 `/system`、不挂载系统分区、不更改 SELinux 策略。
- **隔离运行环境**：利用 `unshare` / `chroot` / `nsenter` 挂载独立运行根并内置 glibc 运行库，支持 WASM 插件及 `bun` 运行时。
- **KernelSU WebUI**：对齐 `miuix v0.9.5-rc04`（HyperOS）设计规范，支持服务启停、局域网开关、端口/DNS/代理配置、内核版本检查/热更新/自动回滚及日志自检。
- **守护进程**：支持开机自启、崩溃后重启、健康检查和新内核首次启动前的数据库备份。只有启动失败、写入进程已退出且备份符合恢复条件时，才会尝试自动回滚。

插件页属于受信任的管理扩展。Web 模式下插件 iframe 可能与宿主同源，并会收到管理 API 凭证；当前没有对插件 iframe 施加 `sandbox`，以保持现有插件 API 兼容。请只安装可信来源的插件包。宿主对插件消息只接受当前 iframe 且来源为当前网关 origin 的请求。

## 目录结构

- `module/`：模块主体文件（`agent2api-ctl`、`webroot/index.html`、`libexec/`、`defaults/`、`core/`、`runtime/`、`licenses/` 等）
- `.github/workflows/release.yml`：分支和 PR 会运行回归测试、构建 ZIP 并上传 Actions 构件。发布要求标签与 `module.prop` 一致、源码干净，且 `versionCode` 高于已有版本标签。带连字符的版本（如 `-rc1`）标为预发布，不替换最新稳定版。

## 运行状态与恢复

- 对可重试的暂时性状态，管理页先做最多 5 次有退避的只读复核；若仍未确认，页面可见时每约 30 秒只读复查，切回前台立即复核。启动进度推进到交接、守护进程待确认 / 准备阶段时，各新阶段各有最多 5 次快速复核；阶段回退不会反复刷新预算。可信稳定状态或手动重读会为后续复核重新开启有界预算。协议错误和非重试类 `unknown` 不自动循环；读状态、复核任务头都不会重发写操作。需要时可点**重试读取**立即再核对。

  `status-json` 的 `state_reason` 会区分 `supervisor_pending`（守护进程已登记，网关待确认）、`proc_changed` / `fd_changed`（进程或打开的文件发生变化）、`db_changed`（主库或辅助文件集合变化）、`db_open`（仍被打开）和 `status_timeout`（本次读取超时）。`timing_ms` 可帮助定位慢步骤。6 秒是协作式预算，不会强制中断阻塞的系统调用。请勿强行启动或手动删除数据库文件。

  `legacy_listener` 表示无法确认旧网关已停止；该状态本身不能证明旧网关仍在运行。请保留运行记录与数据，并查看管理页的开机和守护日志。安装器提示只在 KernelSU、APatch 或 Magisk 当次的安装输出中，不会写入 `boot.log`。先根据日志判断后续处理，不要盲目重刷、强行启动或删除数据。
- 端口冲突且旧网关已确认退出时，可以在设置中改端口。`health_state` 分别报告通过、失败、无法确认和未运行；地址只按已确认的实际监听显示。首次就绪不明时，守护会继续核验同一进程，不会因为晚到的失败响应就自动恢复旧库。
- WebUI 的“已保存配置”和“当前实际监听”分开显示。状态过期或监听无法确认时，不要把开关位置当成网关已上线或局域网已关闭的证明。退出码 `75` 表示请求已受理、结果待确认，请先刷新，不要立刻重复操作。
- 日志页可按字面关键词和级别筛选网关、守护、开机日志与后台任务。每次读取同时限制行数和字节数，正文最多 256 KiB，超出时显示截断提示。

  开机日志记录 `service.sh` 开机阶段输出，包括 `ctl start` 的 stdout/stderr 和退出码；安装器提示需从模块管理器当次的安装输出查看。开机日志裁剪成功后保留末尾 64 KiB。复制、导出的是**当前已加载的整段**，不是仅匹配的行；默认隐藏常见凭据，手动分享前仍应检查内容。
- 升级时，停写后按实际数据库文件和复制内核后的剩余空间核验恢复点。空间不足时请腾出空间，再检查待处理事务；不要删除事务标记或快照。已通过健康检查，或已收到成功响应却无法确认进程身份的内核，不会自动用旧快照覆盖当前数据库。
- 手动回滚时，候选内核尚未通过健康检查则先核对最近健康版本与切换前副本；正常轮转后使用上一个健康版本。管理页将确认绑定到当前内核和目标副本，发生变化时必须重新确认。恢复数据库需要单独确认，恢复后可能看不到快照之后新增的数据。任务结果待确认时请重连查询原任务，不要重复提交。

## 本地验证与构建

完整回归请使用 Linux 或 WSL 2。需要可读的 `/proc`、`/bin/sh`、dash、BusyBox、GNU coreutils、sqlite3 CLI、Python 3.11+（命令 `python3`，带 `sqlite3.Connection.serialize`）和 Node.js 18+。跨语言回滚测试会在临时目录中调用 Python 和 POSIX shell。浏览器渲染测试需要 Node.js 20+，可用 `CHROME_BIN` 指定本机 Chromium 浏览器。所有命令都在仓库根目录运行，无需手机或真实网关。

```sh
python3 -m unittest discover -v -s tests -p 'test_*.py'
# 第二轮让安装器、生命周期、回滚、后台任务及诊断等测试使用 BusyBox ash
A2A_TEST_BUSYBOX="$(command -v busybox)" python3 -m unittest discover -v -s tests -p 'test_*.py'
node --test tests/*.mjs
node scripts/webui-smoke.mjs            # 没有 Chrome 时明确跳过；CI 使用 --required
# 使用新的输出目录；本地验证不是发布，版本字段相同不代表归档内容相同。
out="dist/local-$(date +%Y%m%d-%H%M%S)"
python3 scripts/verify-module.py --build "$out"
python3 scripts/verify-module.py --verify-zip "$out"/*.zip
# 有已下载且经可信来源校验的上游发布包时，再核对内核与完整 UI 来源：
python3 scripts/verify-module.py --upstream-archive /path/to/agent2api-server-linux-arm64.tar.gz
```

构建器拒绝设备状态、运行时缓存和常见临时文件。ZIP 和 `.sha256` 在同一临时目录中生成并校验，一起移入新的输出目录，再复核清单、权限、压缩方法和文件内容。已有目录不会被覆盖。`--upstream-archive` 会流式比对本地官方归档，核对压缩包摘要、服务端和完整 UI 清单，检查差异是否仅限已声明的五个文件，不解包或执行其中的程序。

`--tag` 只核对版本字符串。发布验证还需在拥有完整历史和全部版本标签的干净仓库中加 `--release-check`，核对提交、打包文件清单及版本码；该选项不联网，也不创建标签。构建发布还会生成同一次运行的 `release-provenance.json`，记录通过检查的提交、原始 tag ref 对象 ID、展开后的 commit 和 ZIP 摘要；发布阶段必须重新读取远端展开 tag 并与该文件比较，任何不一致或读取失败都中止发布。`gh release create --verify-tag` 只能确认 tag 存在，不能在构建与发布之间锁住 tag；仓库应启用 tag 的更新/删除保护。不可变 Release 只能防止发布后的改写，不能替代发布前的 tag 保护。不要用未发布修订覆盖已有发布包。

## 开源协议

内核遵循 `AGPL-3.0`，详见 `module/licenses/Agent2API-LICENSE-AGPL-3.0.txt`。
