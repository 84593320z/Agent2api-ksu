# Agent2API KernelSU / APatch / Magisk Module

基于 [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API)（AGPL-3.0）打包的 Android arm64 Root 模块，提供独立 glibc 隔离运行环境、KernelSU WebUI 管理面板及在线热更新能力。

## 特性

- **系统无侵入**：不修改 `/system`、不挂载系统分区、不更改 SELinux 策略。
- **隔离运行环境**：利用 `unshare` / `chroot` / `nsenter` 挂载独立运行根并内置 glibc 运行库，支持 WASM 插件及 `bun` 运行时。
- **KernelSU WebUI**：对齐 `miuix v0.9.5-rc04`（HyperOS）设计规范，支持服务启停、局域网开关、端口/DNS/代理配置、内核版本检查/热更新/自动回滚及日志自检。
- **守护进程**：支持开机自启、崩溃自动拉起与健康检查、更新前自动备份数据库并在失败时回滚。

## 目录结构

- `module/`：模块主体文件（`agent2api-ctl`、`webroot/index.html`、`libexec/`、`defaults/`、`core/`、`runtime/`、`licenses/` 等）
- `.github/workflows/release.yml`：Tag 推送自动打包校验并发布 GitHub Release

## 本地构建

```sh
cd module && zip -r9 ../agent2api-ksu-v1.7.zip . -x '*.DS_Store'
```

## 开源协议

内核遵循 `AGPL-3.0`，详见 `module/licenses/Agent2API-LICENSE-AGPL-3.0.txt`。
