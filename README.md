# Agent2API KernelSU / APatch / Magisk Module

基于 [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API)（AGPL-3.0）打包的 Android arm64 Root 模块，提供独立 glibc 隔离运行环境、KernelSU WebUI 管理面板及在线热更新能力。

## 特性

- **系统无侵入**：不修改 `/system`、不挂载系统分区、不更改 SELinux 策略。
- **隔离运行环境**：利用 `unshare` / `chroot` / `nsenter` 挂载独立运行根并内置 glibc 运行库，支持 WASM 插件及 `bun` 运行时。
- **KernelSU WebUI**：对齐 `miuix v0.9.5-rc04`（HyperOS）设计规范，支持服务启停、局域网开关、端口/DNS/代理配置、内核版本检查/热更新/自动回滚及日志自检。
- **守护进程**：支持开机自启、崩溃自动拉起与健康检查、更新前自动备份数据库并在失败时回滚。

## 目录结构

- `module/`：模块主体文件（`agent2api-ctl`、`webroot/index.html`、`libexec/`、`defaults/`、`core/`、`runtime/`、`licenses/` 等）
- `.github/workflows/release.yml`：分支和 PR 会运行回归测试、构建 ZIP 并上传 Actions 构件；只有与 `module.prop` 完全一致的版本标签才会发布 Release。

## 运行状态与恢复

- WebUI 的“已保存配置”和“当前实际监听”分开显示。状态过期或监听无法确认时，不要把开关位置当成网关已上线或局域网已关闭的证明。退出码 `75` 表示请求已受理、结果待确认，请先刷新，不要立刻重复操作。
- 日志页可按字面关键词和级别筛选。复制、导出的是**当前已加载的整段**，不是仅匹配的行；默认隐藏常见凭据，手动分享前仍应检查内容。
- 模块无法证明旧进程已停止写库，或无法确认当前库与回滚目标兼容时，不会直接替换数据库。恢复数据库需要单独确认；备份之后新增的数据可能不再出现在恢复后的库中。请勿手动清理未完成事务的标记或快照。

## 本地验证与构建

在仓库根目录操作，需要 Python 3 和 Node.js，无需运行网关或连接手机：

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
node --test tests/*.mjs
node scripts/webui-smoke.mjs            # 没有 Chrome 时明确跳过；CI 使用 --required
python3 scripts/verify-module.py --build dist
```

`dist/` 中有模块 ZIP 和配套 `.sha256`。构建会对照原封印校验内核树，把封装完成的 ZIP 重新打开，核对文件清单、权限和各项内容。模块更新不等于替换上游服务端；本次变更仅在模块侧。

## 开源协议

内核遵循 `AGPL-3.0`，详见 `module/licenses/Agent2API-LICENSE-AGPL-3.0.txt`。
