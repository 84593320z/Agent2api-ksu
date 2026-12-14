# Agent2API KernelSU / APatch / Magisk Module

基于 [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API)（AGPL-3.0）打包的 Android arm64 Root 模块，提供独立 glibc 隔离运行环境、KernelSU WebUI 管理面板及在线热更新能力。

**[候选版 v1.8.3-rc1](https://github.com/84593320z/Agent2api-ksu/releases/tag/v1.8.3-rc1)** 随附 [Agent2API v3.6.9 正式版](https://github.com/aimod-cc/Agent2API/releases/tag/v3.6.9)。ARM64 服务端与上游发布包逐字节相同。219 个界面文件中，216 个保持原样，另 3 个调整了移动缓存、插件主题消息和移动端配色。详见[来源与改动清单](module/core/UPSTREAM-NOTICE)。如需正式版，请使用[最新稳定版](https://github.com/84593320z/Agent2api-ksu/releases/latest)。

**从 v1.8.2 继续修复启动时的“网关状态未知”**：控制器会再次检查文件描述符，区分编号被无关文件复用和数据库仍被占用。遇到关闭后又出现的编号，会核对进程启动时间以及文件的设备号和 inode。检查仍有疑问时拒绝启动，不把读取失败当作已停写。两次观察不能替代数据库锁。

启动检查期间收到新的停止请求时，控制器会取消启动。若健康检查期间网关、守护进程或运行记录发生变化，命令行和管理页会撤销旧状态。管理页同时禁用写操作、隐藏访问地址，并使先前打开的确认框失效。上述场景已在本地模拟验证，尚未在 Android 真机上验证此候选。

## 安装与升级

1. 适用于 Android 7.0（API 24）及以上的 arm64 设备。安装器要求 `/data` 至少有 200 MiB 可用空间。已有数据库还需为快照和内核切换预留额外空间。
2. 升级前先用管理页停止网关，确认已停止后，独立备份私有数据目录 `/data/adb/agent2api`。其中包含账号和密钥，请妥善保管备份。
3. 在发布页下载 `agent2api-ksu-v1.8.3-rc1.zip` 并核对同名 `.zip.sha256`，再在 KernelSU、APatch 或 Magisk 管理器中安装 ZIP 并重启设备。不要刷入 GitHub 自动生成的源码归档。
4. 打开管理页检查实际运行版本、健康状态和监听端口。关闭了开机自启的设备需要手动启动。首次安装默认只在本机监听 `127.0.0.1:3065`，请先在本机面板注册管理员，再按需配置局域网访问。

升级保留已有用户配置。模块仅在备份条件满足且目标未被屏蔽时自动切换到更新的内核，保留更高版本。已在线升级到同版本的设备会核对服务端摘要，匹配后才使用模块附带的界面。后续在线更新由模块管理，默认仅提醒正式版更新。

## 特性

- **系统无侵入**：不修改 `/system`、不挂载系统分区、不更改 SELinux 策略。
- **隔离运行环境**：利用 `unshare` / `chroot` / `nsenter` 挂载独立运行根并内置 glibc 运行库，支持 WASM 插件及 `bun` 运行时。
- **KernelSU WebUI**：对齐 `miuix v0.9.5-rc04`（HyperOS）设计规范，支持服务启停、局域网开关、端口/DNS/代理配置、内核版本检查/热更新/自动回滚及日志自检。
- **守护进程**：支持开机自启、崩溃后重启、健康检查和新内核首次启动前的数据库备份。只有启动失败、写入进程已退出且备份符合恢复条件时，才会尝试自动回滚。

## 目录结构

- `module/`：模块主体文件（`agent2api-ctl`、`webroot/index.html`、`libexec/`、`defaults/`、`core/`、`runtime/`、`licenses/` 等）
- `.github/workflows/release.yml`：分支和 PR 会运行回归测试、构建 ZIP 并上传 Actions 构件；只有与 `module.prop` 完全一致的版本标签才会发布 Release。带连字符的版本（如 `-rc1`）标为预发布，不替换最新稳定版。

## 运行状态与恢复

- 出现“网关状态未知”时，先点**重试读取**。`status-json` 的 `state_reason` 会区分 `supervisor_pending`（守护进程已登记，网关待确认）、`proc_changed` / `fd_changed`（检查过程中进程或打开的文件发生变化）和 `db_open`（数据库或辅助文件仍被打开）。如果一直无法确认，请保留运行记录，查看启动和守护日志，不要强行启动或删除数据库文件。
- WebUI 的“已保存配置”和“当前实际监听”分开显示。状态过期或监听无法确认时，不要把开关位置当成网关已上线或局域网已关闭的证明。退出码 `75` 表示请求已受理、结果待确认，请先刷新，不要立刻重复操作。
- 日志页可按字面关键词和级别筛选。复制、导出的是**当前已加载的整段**，不是仅匹配的行；默认隐藏常见凭据，手动分享前仍应检查内容。
- 启动结果无法核实、旧进程是否停写不明或备份无法验证时，模块会保留现场。已通过健康检查的内核不会自动用旧快照覆盖当前数据库。管理页手动恢复数据库需要单独确认，恢复后可能看不到备份之后新增的数据。请勿手动清理未完成事务的标记或快照。

## 本地验证与构建

完整回归请使用 Linux 或 WSL 2。需要可读的 `/proc`、`/bin/sh`、dash、BusyBox、GNU coreutils、sqlite3 CLI、Python 3.9+（命令 `python3`）和 Node.js 18+。跨语言回滚测试会在临时目录中调用 Python 和 POSIX shell。浏览器渲染测试可用 `CHROME_BIN` 指定本机 Chromium 浏览器。所有命令都在仓库根目录运行，无需手机或真实网关。

```sh
python3 -m unittest discover -v -s tests -p 'test_*.py'
# 第二轮让安装器、生命周期及诊断等测试使用 BusyBox ash
A2A_TEST_BUSYBOX="$(command -v busybox)" python3 -m unittest discover -v -s tests -p 'test_*.py'
node --test tests/*.mjs
node scripts/webui-smoke.mjs            # 没有 Chrome 时明确跳过；CI 使用 --required
python3 scripts/verify-module.py --tag v1.8.3-rc1 --build dist
python3 scripts/verify-module.py --tag v1.8.3-rc1 --verify-zip dist/agent2api-ksu-v1.8.3-rc1.zip
# 有已下载且经可信来源校验的上游发布包时，再核对内核与完整 UI 来源：
python3 scripts/verify-module.py --tag v1.8.3-rc1 --upstream-archive /path/to/agent2api-server-linux-arm64.tar.gz
```

构建器会核对内核树摘要，生成 ZIP 和配套 `.sha256`，然后重新打开 ZIP，复核文件清单、权限、压缩方法和每个文件的内容。`--upstream-archive` 会流式读取本地官方归档，核对压缩包摘要、服务端和完整 UI 清单，检查差异是否仅限已列明的三个文件。此过程不会将归档内容写入磁盘或执行其中的程序。

## 开源协议

内核遵循 `AGPL-3.0`，详见 `module/licenses/Agent2API-LICENSE-AGPL-3.0.txt`。
