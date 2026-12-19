# Codex Review 0.3.4

在 Antigravity 的侧栏或全屏面板中进行代码、公式和文档复核，也可以直接委派任务、追问和管理本机 Codex 会话。

## 0.3.4 更新

- 列表、详情、追问和增量刷新优先使用 Codex 本地数据库中与会话 ID 匹配的记录。索引缺失时优先选择活动目录中最新的记录。切换记录会重置时间线，不拼接重复历史。
- 详情默认显示最近 12 轮，点击顶部按钮加载更早的内容。展开“读取诊断”可查看来源、文件数、路径和同步时间。上下文压缩记录有单独标记。
- 面板可见时，选中会话约每 1.3 至 5 秒同步，列表约每 5 至 15 秒同步。切回窗口会触发刷新。
- 追问沿用原会话 ID。Review 在提交和启动前检查会话变化，并串行预留追问。遇到冲突请核对最新消息后重发。Desktop 不受 Review 本地锁约束，避免在两个窗口同时发送。

## 0.3.3 更新

设置页支持展开全部模型、搜索和输入自定义 ID。默认与升级模型可分别设置思考深度，切换时仅显示支持的档位。点击「刷新本地模型」重新读取 Codex 的 models_cache.json，保留未保存的编辑。

## 0.3.2 更新

- 指定目录打开时只显示该工作区。兼容模式遇到重复项目、找不到会话或写入校验失败时停止绑定。
- 列表和详情分别刷新。面板可见时，有任务运行每 5 秒更新列表，空闲每 30 秒更新。任务结束触发额度刷新，手动刷新跳过缓存。自动查询只复用同一账户、订阅和工作区 10 秒内的结果。失败后按 5、15、30、60 秒重试，历史额度标出采样时间。
- 搜索覆盖全部历史会话的标题、目录、模型、分支和 ID 等摘要字段。首次全量索引耗时取决于历史文件大小。置顶项单独加载，刷新保留已加载页数。清理先全量预览，仅对勾选项分批执行，每批最多 25 条。

## 日常使用

1. 打开 **Codex Review**，选择项目或使用“当前目录”，点击新建会话。核对工作目录后选择执行模式。
2. 只读复核选 `read-only`，同目录串行修改选 `workspace-write`，需要 Git 隔离时选 `worktree`。追问沿用原会话和执行模式。共享工作区的 Diff 可能包含其他任务的修改。
3. 在列表中按项目折叠，或按时间、状态排序。支持置顶、委派与本地来源筛选、异常筛选、搜索、分页、归档和恢复。置顶与折叠保存在当前面板的浏览器存储内。排序作用于已加载的会话。
4. 查看任务阶段、最后活动时间和最新结果，复制回复或回传给 Antigravity。审查结果支持 KaTeX、P0/P1/P2 统计、命令折叠和按文件浏览 Diff。

## 项目与额度

- 分发按工作路径绑定桌面项目，不自动创建、移动侧边分组。可在设置关闭桌面同步或 SQLite 兼容写入。已有分组保持原样。
- “归属诊断”查看单条会话，“会话整理”扫描 Review 的委派记录。勾选操作后先预览，再确认。预览有效期 5 分钟，执行前重新核验。可撤销的操作按记录恢复，原组内顺序可能变化。
- 面板可见时，有运行任务每 15 秒查询额度，空闲每 60 秒查询。点击额度查看详情并刷新。Plus 和 Pro 按实际窗口时长展示，默认 5 小时预警 20%，周预警 15%，周额度降级需单独开启。
- 首屏包含 25 条会话、设置和可用的额度数据。实时账户身份确认前暂不展示旧额度。运行中列表跳过短期缓存，概览按需加载。
- Windows 命令文本优先 UTF-8，必要时尝试本机代码页。Codex JSON 继续使用 UTF-8。预览按完整字符截断。

## 从 Orbit 迁移

插件 ID 为 `antigravity-codex-review`，MCP 服务键为 `cr`，面板入口为 `open_codex_review`。插件独立读取本机 Codex 会话，设置和委派元数据使用自己的 `PLUGIN_DATA`。安装不覆盖 Orbit，不自动搬迁旧任务、配置或工作树。旧任务请在原插件完成，避免两个面板同时操作同一会话。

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

## 自行维护

使用 Python 3.11+ 和支持 TypeScript 类型擦除的 Node.js。后端位于 `server/`，面板位于 `ui/src/`。以下命令在 Review 仓库根目录运行，建议使用独立虚拟环境。

```bash
python -m pip install -e ".[dev]"
npm --prefix ui ci
npm --prefix ui run typecheck
npm --prefix ui run build
python -m pytest -q tests
node --experimental-strip-types --test ui/quotaPoller.test.mjs ui/sessionView.test.mjs
node tests/test_markdown.mjs
python scripts/bench.py
```

构建会更新 `dist/index.html`。发布时同步插件清单、Python 包、前端包和锁文件、MCP 服务端与客户端、桌面 RPC 客户端的版本。重新运行安装脚本即可更新本地文件。已加载的旧进程会在下次加载插件时切换版本。

## 开源致谢与协议

基于 [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit)（MIT）重构优化，遵循 [MIT License](./LICENSE)。
