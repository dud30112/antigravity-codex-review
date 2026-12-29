# 模型路由与中文简报规范 (`antigravity-codex-review`)

桌面端 Gemini 首次派单和后续复审均读取 Codex Review 面板当前保存的模型、推理强度和路由策略。下文的型号和档位仅表示出厂配置及自动推理示例。除非用户明确指定参数或同意升级，否则省略 `--model` 和 `--reasoning-effort`，由插件在启动时选取。可用 `delegate_cli.py --plan-route --mode read-only` 核对选择。

> **静态画像原则**：本模型画像分析**一次**并在所有显式委托中复用。日常调用**禁止**联网搜索刷新模型基准（不影响用户显式要求的 `--web-search` 外部技术调研）；仅当用户明确通知对方模型已更新（如“对方模型更新了” / “更新模型画像”）时，才刷新本文档。

- **画像版本**：`2026-12-12.1`
- **Antigravity 宿主模型**：Gemini（主导常规前后端开发、编排与交叉汇总）
- **本地 Codex 已验证模型清单**（`~/.codex/models_cache.json`）：
  - `gpt-6.3-astra`（支持推理强度：`low`, `medium`, `high`, `xhigh`, `max`, `ultra`, `persistent`）— **默认复杂升级模型（`escalation_model`，`ask` 模式下需用户确认并展示配额）**
  - `gpt-6.2-sol`（支持推理强度：`low`, `medium`, `high`, `xhigh`, `max`, `ultra`）— **默认高性价比主力模型（`default_model`）**
  - `gpt-6.2-astra`（上一代旗舰推理模型，可按需手动切换）
  - `gpt-6.1-terra`（视觉理解 / 桌面操作模型；常规审核与代码任务无需使用）
  - `inherit`（特殊配置项：设置为 `inherit` 时不传 `-m`，直接继承本地 `~/.codex/config.toml` 的默认模型）
- **参考资料**：
  - 本地 `~/.codex/models_cache.json` 实时模型目录（`2026-12-12` 验证）
  - [Prompting GPT-6.2 in Codex | ChatGPT Learn](https://learn.chatgpt.com/guides/prompting-gpt-6-2-astra?site_locale=en)

---

## 1. 显式触发与角色边界

> **强制覆盖规则**：**禁止**向 Codex 自动委派任何后端、测试或排查任务。日常开发默认全部由 Antigravity 自行完成，仅在用户明确要求调用 Codex 时才允许启动。用于方案审核或代码交叉审核时，默认强制使用 `--mode read-only`，并保留 `session_id` 供后续多轮验证与面板追问。

| 职责域 | 主导方 | 原因说明 |
| :--- | :--- | :--- |
| **常规开发与用户编排**（除非用户显式委托，否则前后端均由 Antigravity 自行完成） | **Gemini (Antigravity)** | 防止未经请求擅自发起子代理调用，确保控制权完全在用户手中。 |
| **独立方案审核 / 交叉代码审核 / 显式委托任务**（架构评审、方案质疑、只读 Diff 审查或用户显式派发的代码任务） | **Codex 中的 GPT-6.2 Sol / GPT-6.3 Astra** | 提供独立第二视角、对抗性边界/假设排查，并在 **Codex Review** 中长期留存上下文。 |
| **共享接口契约与评审标准** | **事前对齐、跨轮核验** | 确保多轮 `--session-id` 复核始终锚定显式约束与不变量。 |

---

## 2. 三种模型路由策略（持久化于 `${PLUGIN_DATA}/settings.json`）

用户可随时在 **Codex Review** 面板右上角设置或通过对话命令行修改默认模型、升级模型、低配额护栏（默认开启，5h 剩余 `< 15%` 触发）及三种路由策略（`delegate_cli.py --set-routing-mode <mode>`）：

| 策略 (`routing_mode`) | 显示名称 | 路由行为 |
| :--- | :--- | :--- |
| **`silent_low_cost`** | 节能 / Eco | 始终静默使用已配置的 **`default_model`**（默认 `gpt-6.2-sol`）及保守推理强度（`light`/`standard` 用 `low`/`medium`，`complex` 用 `high`）。绝不升级模型，也不打断询问。 |
| **`ask`** *(默认)* | 均衡 / Balanced | `light`/`standard` 任务静默使用 **`default_model`**（`medium`/`high`）。遇到 `complex` 任务时**绝不静默升级**——先通过 `--plan-route --task-tier complex` 查询 5h/7d 配额（60 秒本地缓存）与重置时间（低于阈值时附带低配额提醒），由用户决定用 `escalation_model` 还是 `default_model`。 |
| **`silent_best`** | 极致 / Max | 无需确认直接选用最优模型与强度：`light` → `default_model` (`medium`)，`standard` → `escalation_model` (`high`)，`complex` → `escalation_model` (`xhigh`)。若启用了低配额护栏且 5h 剩余 `< 阈值`，自动回落至 `default_model` 并保留目标推理强度。 |

### 模型特性说明

### `gpt-6.2-sol`（默认高性价比主力模型）
- **优势**：消耗额度约为 Astra 的 1/4，5h/7d 额度余量充裕；在常规代码生成与审查任务上接近 Astra；首字延迟低、输出简洁。
- **局限**：面对深层多服务级联排障或超大规模跨模块重构时，深度推演略逊于 Astra。
- **推理强度**：优先采用面板保存的档位。选用 `auto` 时，插件根据路由策略、任务等级和执行模式选择档位。

### `gpt-6.3-astra`（新一代旗舰深度推理模型）
- **优势**：`models_cache.json` 最高优先级旗舰模型，具备更强的深层架构评审、长链路多服务排障、复杂并发/安全审计能力，并新增 `persistent` 持久推理档位适合超长链路任务。
- **局限**：额度消耗显著高于 Sol，且 `xhigh` / `max` / `ultra` / `persistent` 档位等待时间明显更长。
- **升级规范（实际模型以配置项 `escalation_model` / `default_model` 为准，亦可在设置中设为 `inherit` 直接沿用 `~/.codex/config.toml`）**：
  - **`silent_low_cost` 下**：始终使用已配置的 `default_model`，不触发升级。
  - **`ask`（默认）下**：先执行 `delegate_cli.py --plan-route --task-tier complex`，获取 5h/7d 配额（60 秒本地缓存）及重置时间并向用户解释升级原因，经同意后再派单。
  - **`silent_best` 下**：直接以已配置的 `escalation_model`（默认 `gpt-6.3-astra`）派单（`standard` 用 `high`，`complex` 用 `xhigh`）；若开启低配额护栏且 5h 剩余低于阈值，自动回落至 `default_model` 并保留目标推理强度。

### 出厂模型和自动推理强度示例

| 任务等级 (`--task-tier`) | 适用示例 | `silent_low_cost` | `ask` *(默认)* | `silent_best` |
| :--- | :--- | :--- | :--- | :--- |
| **`light`** | 代码概览、快速查证、单文件辅助检查 | `sol` (`low`/`medium`) | `sol` (`medium`) | `sol` (`medium`) |
| **`standard`** | 多文件常规功能审查、测试审查、标准只读复核 | `sol` (`medium`) | `sol`（审查 `medium` / 写代码 `high`） | `astra` (`high`) |
| **`complex`** | 重大架构评审、复杂并发/竞态/协议缺陷、跨模块级联排障、高风险安全/迁移审查 | `sol` (`high`) | **询问用户并附带配额读数**（`astra` `high`/`xhigh` vs `sol` `xhigh`） | `astra` (`xhigh`) |

---

## 3. Codex 中文简报编写规范与完整输出落盘

1. **强制全程使用简体中文（严禁发送英文消息）**：
   - Antigravity 发给 Codex 的所有首轮简报、多轮追问（Follow-up）与 `--title` 标题，**必须全程使用简体中文编写，禁止使用英文撰写真实通信内容**（代码符号名、文件路径、CLI 参数、报错日志原文以及待核查的原文引述/测试输入/协议字面量保留原样）。
   - 必须在简报末尾明确要求 Codex：**“请全程使用简体中文回复并按严重程度分级列出发现的问题。”**
2. **结构化 5 段式中文简报**：
   - **目标**：明确交付物与只读审核 / 委托范围。
   - **上下文与契约**：关联文件、技术栈、不可破坏的接口契约与预期行为。
   - **边界（禁止改动）**：若为审核任务则明确“严格只读，禁止修改任何文件”；若为写代码任务则列明不得触碰的目录与文件。
   - **证据**：测试输出、报错堆栈、Schema 片段或复现步骤。
   - **完成标准与输出要求**：指定要核查或执行的测试/校验命令，并要求按 `Critical / Major / Minor` 分组、引用实际观测到的文件路径与行号、使用简体中文回复。
3. **聚焦约束与边界而非空洞修辞**：GPT-6.2 本身表达简洁，不要浪费字数写“请尽量简短”，把篇幅投入到不变量、边界条件与核验标准上。
4. **多模块并行子代理授权（仅适合可拆分的独立后端工作）**：当明确委托给 Codex 的任务包含 2 个以上互相独立的模块时，在中文简报中写明：
   > “如有需要，请启用子代理并行推进互相独立的审查或实现模块。”
5. **增量多轮追问（Follow-up）**：在复用 `--session-id` 进行第 N 轮追问时，仅用简体中文补充增量聚焦点（如遗漏边界、特定报错、二轮复核范围），不要重复重写整篇首轮简报。
6. **长审查报告完整落盘**：每轮非空回复都会完整保存到 `${PLUGIN_DATA}/outputs/<run_id>.md`，并在 JSON 摘要中返回 `full_output_path` 与 `summary_truncated`。若摘要被截断，直接读取 `full_output_path` 即可获取全文，无需重新跑一遍 Codex。

---

## 4. 手动刷新模型画像协议

仅当用户明确通知模型更新（如“对方模型更新了”、“Codex 出了新模型”、“更新模型画像”）时触发：
1. 检查本地 `%USERPROFILE%\.codex\models_cache.json` 中的最新模型 slug 与支持的 `reasoning_effort`。
2. 检索官方 OpenAI Codex 提示指南与独立编码/成本评测。
3. 更新本文档（`references/model_profile.md`）中的版本、优缺点与路由矩阵（保持简体中文）。
4. 运行 `scripts\install.cmd`（或 `scripts\dev-link.ps1`）使已安装插件生效。
