# Codex Review 使用与维护指南

[中文首页与安装](./README.md) · [English](./README.en.md) · [更新日志](./CHANGELOG.md)

## 选择任务的执行范围

在「新建复核」中选择项目或当前目录，发送前看一眼输入框上方的执行路径。打开已有会话时，尤其要核对它是否在另一个工作树中。

| 模式 | 适合的任务 | 注意事项 |
| --- | --- | --- |
| 只读复核 `read-only` | 检查改动、验证推导、评审文档 | Gemini 派单审核默认使用此模式。 |
| 工作区写入 `workspace-write` | 在当前目录修改代码并运行测试 | 同一目录或父子目录内的写入要依次进行。共享工作区的 Diff 可能包含别人的修改。 |
| Worktree 隔离 `worktree` | 在 Git 仓库中独立试验方案 | 核对分支和目录，合并后再预览并清理工作树。 |

项目按完整路径区分。自动同步按路径绑定 Codex 桌面项目，保留原有侧栏分组。需要调整时，从单条会话的「归属诊断」或列表的「会话整理」进入，先预览再确认。可在设置中关闭桌面同步或 SQLite 兼容写入。

## 选择模型与推理强度

- **让 Gemini 派单**时，保存「设置 → 模型与路由」中的默认模型、默认思考深度和路由策略。每轮派单都读取当前配置。任务复杂度和额度护栏可能影响自动选择，明确指定的参数优先。
- **从面板追问**时，输入框上方显示预计使用的模型和深度。可沿用能识别的上一轮设置，或为本轮手动选择。未识别的模型会提示使用自动路由。
- **桌面队列复审**沿用 Codex 桌面原会话的设置和权限。面板中的差异表保留派单时的数值，之后修改默认值不会改变历史记录。执行期间若设置发生变化，请查看该轮实际参数和警告。

额度窗口按账户实际返回的数据展示。点击额度可以手动刷新。短期和周额度分别设置预警与降级阈值，周额度自动降级需单独开启。

## 原会话被占用怎么办

阅读面板时可以继续让 Gemini 派单。Codex 桌面端切换标签后，后台仍可能持有原会话的写入锁。插件先用 `codex exec resume` 续接，只有明确在启动前遇到写入冲突，才会检查以下两种处理方式。

1. 如果持锁方是 Windows 商店版 Codex，且同目录已有成功的只读委派，插件会核对原会话、权限、最新轮次、队列和模型设置。满足条件的只读文本复审可通过 Codex App Server 的实验性 `thread/queue/add` 提交一次。原会话必须空闲、队列为空。需要移除消息或停止这类任务时，请在 Codex 桌面原会话操作。
2. 其他持锁进程、写入任务、工作树或联网搜索使用普通等待，默认最多 60 秒。等待期间如果会话已更新，插件会停止重试。请先阅读最新消息，再决定是否继续。

| 面板或派单结果 | 接下来怎么做 |
| --- | --- |
| 等待确认 · 未入队 | 比较请求和桌面设置。统一后重新派单，或明确授权本轮沿用桌面设置。可恢复原会话草稿，需手动发送。 |
| 等待会话释放 | 插件正在等待，暂时无需操作。若最终返回 `thread_writer_busy`，等持锁方释放会话，核对最后一轮再发。 |
| 会话已变化 / `thread_changed` | 检查新消息、草稿及排队内容，避免重复发送。 |
| 无法核实 / `desktop_unverified` | 本轮未入队。核对桌面原会话的目录、只读权限和模型设置。 |
| 桌面复审待核对 / `desktop_pending` | 消息可能已被接收。先在原会话核对队列和最新轮次。插件阻止重复派单，匹配到结束事件后可自动恢复。 |

入队回执只能证明消息已被接收。等待启动超时时，插件只尝试撤回仍在队列中且内容未变的本轮消息。仅当你已在桌面端手动移除消息、确认它没有执行，且状态仍待核对时，才用 `python server/delegate_cli.py --ack-desktop-removed <run_id>` 核对记录。该命令不会重新派单。

## 查找记录与恢复草稿

列表支持置顶、按项目折叠、归档和恢复。默认先展示最近 12 轮，可加载更早的内容，或用「只看问答」折叠执行细节。

| 搜索示例 | 用途 |
| --- | --- |
| `project:"my project" status:completed` | 在指定项目里找已完成的会话 |
| `file:shipping.ts` | 查找涉及该文件的会话 |
| `in:body 免运费` | 在问题和最终答复中查找关键词 |
| `after:2026-01-01 before:2026-02-01` | 按更新时间查找 1 月的记录，含起始日，不含截止日 |

「读取诊断」可以检查历史来源和同步时间，必要时重建索引。插件用 `session_index.sqlite` 缓存摘要和位置，正文搜索按需读取原文件。首次打开大型会话可能较慢。

新建草稿按项目保存，追问草稿跟随会话。草稿和待核对消息以明文保存在本机，宿主限制存储时只在当前面板保留。发送超时先核对回执，避免重发。永久删除会话也会移除本机 Codex 历史，想暂时隐藏时可以先归档。

## CLI 与自动化

在安装目录中使用插件虚拟环境的 Python。默认安装位置为 `~/.gemini/config/plugins/antigravity-codex-review`。以下命令用于诊断和预览，不会提交审核。

```bash
python server/delegate_cli.py --doctor
python server/delegate_cli.py --get-settings
python server/delegate_cli.py --plan-route --mode read-only
```

Windows 的运行信息位于 `%LOCALAPPDATA%\antigravity-codex-review`，macOS 和 Linux 位于 `~/.antigravity-codex-review`。Antigravity 桌面端使用 `runtime.json`，正常派单可省略 `--data-dir`。Antigravity CLI 使用 `runtime-cli.json`，调用时将其中的 `data_dir` 传给 `--data-dir`。排查目录不一致时也要检查 `CODEX_REVIEW_DATA_DIR`。

续审保留原来的 `--session-id` 和工作区。用 `--no-desktop-queue` 只保留普通等待，或用 `--writer-wait 0` 同时关闭自动等待和桌面队列。完整的参数和派单约定见 [Gemini 派单说明](./skills/codex-review/SKILL.md)。

**集成方应读取 JSON 的 `status` 字段。** 只有 `completed` 表示本轮审核完成。模型或推理强度不一致时，预检正常结束，CLI 以退出码 `0` 返回单行 JSON。以下为关键字段示例。

```json
{"status":"awaiting_confirmation","status_label":"等待确认","requires_confirmation":true,"queued":false,"error_code":"desktop_profile_mismatch","requested_model":"gpt-6.2-astra","requested_reasoning_effort":"high","desktop_model":"gpt-6.3-astra","desktop_reasoning_effort":"medium"}
```

优先展示 `status_label` 和 `message`。旧调用方仍可读取 `error_code` 和 `error`。MCP 回执的 `started: true` 表示已记录请求 ID，需继续检查 `status` 和 `queued`。升级模型前的 `needs_confirmation` 和提交后待核对的 `desktop_pending` 仍是独立状态。

## 从 Orbit 迁移

插件 ID 为 `antigravity-codex-review`，MCP 服务键为 `cr`，面板入口为 `open_codex_review`。两个插件都可读取本机 Codex 历史，设置和委派记录各自保存。安装不会迁移旧任务、配置或工作树。请在原插件中完成进行中的任务，避免两个面板同时写入同一会话。

## 本地开发与验证

后端位于 [server](./server)，面板位于 [ui/src](./ui/src)。使用 Python 3.11 或更高版本和支持 TypeScript 类型擦除的 Node.js，在仓库根目录激活独立的 Python 虚拟环境后，按以下顺序验证。

```bash
python -m pip install -e ".[dev]"
npm --prefix ui ci
npm --prefix ui run typecheck
node --experimental-strip-types --test ui/*.test.mjs
node tests/test_markdown.mjs
npm --prefix ui run build
npm --prefix ui run check:dist
python -m pytest -q tests
python scripts/bench.py
```

构建会更新 `dist/index.html`。可选浏览器测试需要 Chrome 和 Node.js 可解析的 `playwright-core`，使用模拟宿主，不提交真实任务。

```bash
node tests/review_browser.cjs
node tests/review_browser36.cjs
```

发布时同步插件清单、Python 包、前端包和锁文件、MCP 服务端与客户端及桌面 RPC 客户端的版本。重新运行安装脚本后刷新 MCP 服务或重启 Antigravity。
