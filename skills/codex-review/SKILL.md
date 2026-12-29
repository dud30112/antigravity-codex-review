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
2. **Scoped Worktree for Edits**: When delegating implementation or refactoring tasks, use `--mode workspace-write` for sequential work in the selected directory. Use `--mode worktree` for isolated changes in a Git checkout when requested.
3. **Zero-Token Live Monitoring**: After launching a delegation, call `open_codex_review(focus_running=True, workspace_dir=...)` so the user can monitor live progress, math formulas, diffs, and quota in the side pane with zero model token overhead.
4. **Preserve `session_id`**: Always report the returned `session_id` to the user so they can continue follow-up reviews directly in the Codex Review side pane.

## CLI Invocation

Read the current host's runtime file in `%LOCALAPPDATA%\antigravity-codex-review` (Windows) or `~/.antigravity-codex-review` (macOS/Linux). Run its `delegate_cli` using its `python_bin`, or run the installed plugin's `server/delegate_cli.py` using its `.venv` Python.

- **Antigravity Desktop** uses `runtime.json`. Omit `--data-dir` for normal desktop reviews so the script can recover an outdated pointer. Never copy an `antigravity-cli` data path into a desktop command.
- **Antigravity CLI** uses `runtime-cli.json`. Pass its `data_dir` via `--data-dir` on every invocation, including previews and follow-ups.
- **Model and effort** come from the panel on each dispatch, including a resumed review. Omit `--model`, `--reasoning-effort`, `--previous-model` and `--routing-mode` unless the user explicitly requests an override or approves a proposed upgrade. Use `--get-settings` to check saved preferences and `--plan-route --mode read-only` to preview automatic routing. Report the actual `model` and `reasoning_effort` from the result.

Typical desktop review

```bash
python server/delegate_cli.py \
  --cwd "<workspace_dir>" \
  --mode read-only \
  --title "<short review title>" \
  --prompt-file "<prompt_file>" \
  --delete-prompt-file
```

For follow-up reviews, keep the original `--session-id <session_id>` and workspace. The Codex Review panel can stay open while the user reads the results.

## When a follow-up is busy

- Dispatch once for a review requested by the user. Use the same wrapper and session ID. On a pre-start writer conflict the wrapper can hand a read-only follow-up to the Windows Codex desktop queue. The original Desktop thread keeps its model, effort, permissions and approvals. Other writers use bounded retries for up to 60 seconds. Never directly manipulate Codex's queue, lock, database, credentials or approvals.
- For `status=awaiting_confirmation` or a legacy `error_code=desktop_profile_mismatch`, show **等待确认** (Awaiting confirmation) and **未入队** (not queued). Use `status_label` and `message` (older versions use `error`). Show the requested and desktop model/effort pairs and which fields differ. The CLI exits normally after this check. No review ran. Do not label it failed or completed, retry, or override settings. Ask the user to align settings or explicitly approve the desktop pair for this round, then wait.
- For `desktop_unverified`, preserve the unsent draft. Report any `warning` about the actual model, effort or permissions even if the review completed.
- A queue receipt alone is not a completed task. For `desktop_pending`, `desktop_result_unavailable` or an interrupted observer, check the original Desktop conversation. Never resubmit, create another session or acknowledge removal on the user's behalf. The user controls stopping and removing queued work in Desktop. Return only the requested review result, never unrelated history or credentials.
- For `thread_writer_busy`, retain the session ID and unsent prompt. Tell the user the previous writer is still active and that they can leave the Review panel open. The error does not identify the owner. After the active task finishes or the other client releases the session, check the latest turn before retrying the same session.
- For `thread_changed`, an active Review run, or an uncertain outcome, check the current conversation and dispatch receipt first. Never replay an accepted prompt. Only start a separate conversation if the user asks.

## Daily delegation and handoff

- Use UTF-8 prompt files created for this run only.
- Give Codex the exact absolute workspace, objective, permitted files, acceptance checks and expected report. Keep the title short and in the user's language. Respect existing edits.
- For a follow-up use the previous session ID and original workspace, omit the title and inherit isolation. Wait for an active round to finish before sending another. Keep one writer per directory.
- Desktop sync binds the project by path. Never create or move sidebar sections during delegation. Use assignment diagnostics for questions about existing sections.
- Read the final status, summary, changed files and test outcomes. Distinguish pending runs from completed work. A shared workspace diff can include edits made outside this delegation.
