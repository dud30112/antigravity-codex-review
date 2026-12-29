# Codex Review

简体中文 · [English](./README.en.md) · [下载最新版](https://github.com/dud30112/antigravity-codex-review/releases/latest) · [安装](#安装) · [使用与维护](./README.zh-CN.md) · [更新日志](./CHANGELOG.md)

**在 Antigravity 里让 Gemini 派单给 Codex，改完代码后回到同一个会话复审。**

Codex Review 把本机 Codex 接入 Antigravity 的侧栏和全屏面板。你可以一边和 Gemini 讨论修改方案，一边查看 Codex 找到了什么、执行了哪些命令、哪些问题还没解决。下一轮复审沿用原会话，省去来回复制背景和审核意见。

## 从发现问题到验证修复

假设你在做一个商城，规则是「实付满 100 元免运费」。你可以把规则和审核范围一起交给 Gemini。

> 让 Codex 只读审核当前改动，重点检查免运费的金额边界，给出文件位置和能复现问题的订单金额。打开 Codex Review 给我看结果。

在这个例子里，Codex 发现代码会把 99.50 元四舍五入成 100 元，导致订单提前免运费。点击「回传给 Antigravity」，让 Gemini 按审核意见修改代码并补测试。改完后，让 Codex 验证同一条规则。

> 请在刚才的 Codex 原会话里复审，确认 99.99、100.00 和 100.01 元三种情况都符合规则。

![Codex Review 面板示例，第一轮定位金额取整问题，第二轮核对修复和三个边界用例](./docs/screenshots/review-zh-CN.png)

*图中使用演示项目和模拟审核记录。也可以直接点击「新建复核」，在面板中发起任务。*

## 面板能做什么

| 场景 | 你可以做什么 |
| --- | --- |
| 审核代码 | 按 P0 / P1 / P2 查看问题，展开命令输出，逐个文件对照 Diff。 |
| 复核公式和文档 | 用 KaTeX 阅读公式，逐轮追问推导依据，把选中的答复附加到 Gemini 的下一条消息。 |
| 委派修改 | 选择只读复核、直接修改工作区，或在独立的 Git worktree 中实现方案。发送前核对执行目录和权限。 |
| 找回历史 | 在同一个列表查看 Gemini 派单和本机 Codex 会话，按项目、文件或正文查找，跳到命中的轮次。 |
| 管理模型和额度 | 设置默认模型、推理强度和升级策略，查看剩余额度，分别配置短期和每周预警。 |

## 安装

安装前需要准备 Antigravity、Git 和 Python（3.11 或更高版本），并确认本机 Codex CLI 已登录、能正常使用。安装包包含构建好的面板，无需 Node.js。

可以从 [GitHub Releases](https://github.com/dud30112/antigravity-codex-review/releases/latest) 下载安装包，解压后在包含 `scripts` 的目录中执行对应平台代码块的最后一行。使用 Git 安装时执行整个代码块。

### Windows (PowerShell)

```powershell
git clone https://github.com/dud30112/antigravity-codex-review.git
Set-Location antigravity-codex-review
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

### macOS / Linux

```bash
git clone https://github.com/dud30112/antigravity-codex-review.git
cd antigravity-codex-review
bash scripts/install.sh
```

安装完成后，在 Antigravity 中刷新 MCP 服务或重启应用，告诉 Gemini「打开 Codex Review」。如果面板找不到 Codex，点击右上角的「诊断」检查环境。更新时解压新版安装包，或在 Git 仓库目录运行 `git pull --ff-only`，再执行对应平台的安装脚本。

## 怎样在原会话继续复审

在 **设置 → 模型与路由** 保存「默认模型」和「默认思考深度」。Gemini 每轮派单都会重新读取设置，明确指定的参数优先。直接在面板里追问时，还可以选择沿用上一轮的模型和深度。

**看结果时可以一直开着面板。** 通常由 Codex CLI 续接原会话。如果 Windows 商店版 Codex 桌面端仍占用它，插件会检查能否把只读复审交给原会话的队列。只有同一工作区已有成功的只读审核、会话空闲、队列为空且权限和设置可核实时，才会尝试这条路径。

**如果看到「等待确认」**，说明本轮请求的模型或推理强度与桌面原会话不同，消息还没入队。你可以统一两边的设置，或明确告诉 Gemini 本轮使用桌面原会话的设置，再让它派单。恢复草稿和修改默认值都不会自动发送。

![等待确认示例，面板对照本轮请求与桌面原会话的模型、推理强度并标出差异](./docs/screenshots/confirmation-zh-CN.png)

更多细节见[使用与维护指南](./README.zh-CN.md)，包括会话占用、队列待核对、CLI 返回状态和本地开发。

## 致谢与许可

本项目在 [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit) 的基础上重构，采用 [MIT 许可证](./LICENSE)。
