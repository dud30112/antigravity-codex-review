# antigravity-codex-review

> 专为 **Google Antigravity 2.0（`agy`）** 打造的原生 MCP App 插件：调用本机 **OpenAI Codex** 对代码、数学推导与技术文档进行只读复核、隔离委派与零 Token 实时监控。

[English](./README.md)

## 核心特性

- **Antigravity 原生深度特化**：
  - 支持侧边栏（`aux_pane`，自动隐藏遮挡底栏的悬浮输入框）与全局全屏视图（`global`）自适应布局；
  - 点击变更文件或 Diff 标题栏，直接调用 `com.google.antigravity/toggle-aux-pane` 在 Antigravity 中打开对应文件；
  - 每条 Codex 复核回复支持一键 **“回传给 Antigravity”** 与 **“附加到上下文”**；
  - 原生继承 Antigravity 宿主 CSS 变量，完美适配浅色 / 深色主题。
- **轻量化与极速首屏**：
  - 使用 **Preact + TypeScript + Vite 单文件构建**，替换重型 React + Highlight.js 运行时；
  - **0-RTT 首屏渲染**：`open_codex_review` 直接内嵌首屏 25 条会话、配置与缓存配额，省去二次往返；
  - 服务端 **HTML `mtime_ns` 内存缓存** + 自动失效的列表/模型目录缓存（实测首屏后端提速 **4.9x**，HTML 资源读取提速 **38x**）；
  - **52 周活动热力图（Overview）** 按需懒加载，不拖慢冷启动。
- **代码 + 数学公式 / 非代码内容全场景复核**：
  - 内置 **KaTeX** 行内与块级公式渲染（精简保留核心 10 套数学 `woff2` 字体 + `font-display: swap` 无阻塞渲染），支持复核论文推导、物理/数学公式与方案文档；
  - 自动高亮 **`P0 / P1 / P2`** 严重级别徽章、折叠思考摘要与命令输出、文件级折叠 Worktree Diff 审阅。
- **完整保留全部管理能力**：
  - 会话搜索、运行中/已归档筛选、分页加载、归档/恢复、永久删除、无效会话批量清理、项目管理、Worktree Diff 查看与清理、实时配额查看、模型/思考深度/路由策略设置及 Doctor 环境诊断。

## 快速安装

### Windows (PowerShell)
```powershell
git clone https://github.com/dud30112/antigravity-codex-review.git
cd antigravity-codex-review
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

### macOS / Linux
```bash
git clone https://github.com/dud30112/antigravity-codex-review.git
cd antigravity-codex-review
./scripts/install.sh
```

## 开源致谢与协议

基于 [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit)（MIT）重构优化，遵循 [MIT License](./LICENSE)。
