---
name: codex-review
description: >-
  Antigravity-native Codex cross-review and scoped delegation workflow. Use when the
  user explicitly asks to review code, math derivations, technical documents, or
  delegate scoped work to local OpenAI Codex and monitor progress in the Codex Review panel.
---

# Codex Review (`antigravity-codex-review`)

Use this skill when the user explicitly requests local OpenAI Codex review or scoped task delegation from Google Antigravity.

## Core Principles

1. **Read-Only Review by Default**: When auditing code, design plans, mathematical derivations, or technical documents, default to `--mode read-only` so Codex inspects the workspace without modifying files.
2. **Scoped Worktree for Edits**: When delegating implementation or refactoring tasks, prefer `--mode worktree` (isolated git worktree) or `--mode workspace-write` as requested by the user.
3. **Zero-Token Live Monitoring**: After launching a delegation, call `open_codex_review(focus_running=True, workspace_dir=...)` so the user can monitor live progress, math formulas, diffs, and quota in the side pane with zero model token overhead.
4. **Preserve `session_id`**: Always report the returned `session_id` to the user so they can continue follow-up reviews directly in the Codex Review side pane.

## CLI Invocation

Locate the runtime pointer at `%LOCALAPPDATA%\antigravity-codex-review\runtime.json` (Windows) or `~/.antigravity-codex-review/runtime.json` (macOS/Linux), or invoke `${PLUGIN_ROOT}/server/delegate_cli.py` directly using the plugin's `.venv` Python interpreter:

```bash
python server/delegate_cli.py \
  --cwd "<workspace_dir>" \
  --mode read-only \
  --title "<short review title>" \
  --prompt-file "<prompt_file>" \
  --delete-prompt-file
```

For follow-up reviews on an existing session, pass `--session-id <session_id>`.
