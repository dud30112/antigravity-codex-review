# Changelog

[简体中文](./CHANGELOG.md) · [English README](./README.en.md)

## [0.3.7](https://github.com/dud30112/antigravity-codex-review/releases/tag/v0.3.7) · 2026-12-29

### Dispatch and follow-up reviews

- Separated Antigravity Desktop and CLI runtime pointers to prevent one host from displacing the other's settings. Diagnostics flag a mismatch between the active pointer and panel data directory.
- Gemini reads the panel's saved model, effort and routing policy on every dispatch, including follow-ups. Explicit user choices still take priority.
- A confirmed writer conflict before startup can wait up to 60 seconds using the same thread, request and prompt. Cancellation, changes to the thread or evidence of acceptance stop retries.
- Added support for read-only text follow-ups in threads held by the Windows Store version of Codex Desktop. Standard dispatch still uses Codex CLI. The experimental App Server queue requires a verified owner and workspace, a previous successful read-only review, a compatible idle thread and an empty queue. Writes, worktrees and web searches stay on the CLI path.
- Match desktop responses by client message ID and turn ID across both supported input formats. A start timeout can withdraw only this request's unchanged queued message. Uncertain submissions enter `desktop_pending` to block duplicates until reconciled.

### Panel and CLI status

- The panel distinguishes waiting for a writer, sending, queued, running and uncertain delivery. Merged histories place unsent attempts in sequence with native turns.
- Model or effort differences now show **Awaiting confirmation** and **Not queued** in the panel and Gemini. The panel compares both selections at dispatch time. Restoring the draft or changing defaults does not send it.
- A verified preflight mismatch returns `status=awaiting_confirmation`, `requires_confirmation=true`, `queued=false` and exit code `0`. The CLI retains the original error code and message. Older records are interpreted on read. Upgrade prompts, execution failures and uncertain delivery keep their separate states.
- **Integration note** Check `status` for `completed` to detect a finished review. MCP receipt lookups and duplicate requests reuse the original request ID. See [CLI integration](./README.en.md#cli-integration).

### Windows process handling and tests

- Reduced slow CLI shutdown by passing `-c analytics.enabled=false` to each Windows `exec` and `exec resume` invocation, leaving global settings intact. Review drains buffered output and preserves the CLI exit code even when another process inherits the pipe. The 15-second default cleanup deadline still applies to a lingering CLI.
- Added regression coverage for host settings, writer waits and cancellation, desktop queues, profile differences, request receipts and Windows pipe handling.
- Rewrote the Chinese and English introductions with sample panel screenshots and moved version history into dedicated changelogs.

## 0.3.6

- Project changes close mismatched conversations. Native follow-ups display their execution directory and use the latest recognized sandbox. Unknown and unrestricted policies fall back to read-only. Switching to workspace write requires confirmation. Automatic sync leaves sidebar sections unchanged.
- Waiting and uncertain threads stay protected. Cancellation checks process identity and exit, with a retry on failure. Session deletion keeps worktrees and outputs by default. Batch deletion keeps them too. Retained logs and outputs remain subject to normal retention limits. Preview and select only clean, merged, verified worktrees.
- Plus/Pro plan mismatches and empty quota windows trigger a fresh check. Invalid samples cannot drive downgrades. Route preview and execution share model selection and preserve supported manual effort choices.
- New drafts belong to their project. Follow-up drafts retain the revision and turn count used for composing. Resolve conflicts across panels, check new turns before sending and use request receipts after timeouts. Local drafts are plain text.
- Mixed-format turns are parsed individually. Versioned caches invalidate on parser changes. Cancellable searches reuse file summaries and in-memory hit locations. Jump to an older matching turn and navigate loaded hits. Cold histories may require an initial scan.
- Overlapping Review writers are blocked. Mixed reads and writes show a warning. Opt into an availability reminder and retry manually. Desktop does not share this lock. Git status and file metadata distinguish concurrent changes and prior edits from event-confirmed changes, without identifying other writers.
- Follow completion notices and use reading diagnostics to copy the last prompt, prepare a new task, open the workspace or retry project sync. Compatibility updates check rollout identity, completion and file revision. Settings have grouped navigation.

## 0.3.5

- Failed detail loads retry from a full snapshot. Use diagnostics to open the record directory or rebuild a thread index. Follow-ups check revisions and incomplete writes. Restore a failed send alongside a newer draft. Verify delivery before resending. Drafts and pending messages use plain-text panel storage until cleared, with an in-memory fallback.
- A single scan supplies the filtered list, archive count and global activity. Stable native conversations use a disposable SQLite index of summaries and byte positions after the first open. Changed, active and merged histories use the parser. The panel loads up to 12 recent turns, targeting 512 KiB of text. Expand long answers and command logs on demand. Jump within loaded turns, collapse logs, show Q&A or return to the latest update.
- Combine source, status, project and date filters. Try `project:"my project" model:example after:2026-01-01 status:completed`, `file:main.py` or `in:body keyword`. Dates use the update day with an inclusive lower and exclusive upper bound. Optional body search reads prompts and final replies without persisting a full-text copy. Mixed origin is inferred. Select a project to edit its local alias. Recent projects and aliases are keyed by path.
- Follow-ups reuse a recognized previous model and compatible effort, with automatic fallback. New tasks support light, standard and complex tiers. Preview uses recent quota. Dispatch checks applicable guardrails again for automatic and inherited choices. Explicit model selection takes priority.
- Separate warning and downgrade thresholds accept 5–90% inclusive. Defaults are 20% and 15%. Existing weekly thresholds migrate to both fields. Global completion triggers an immediate quota check and one follow-up after about five seconds.

## 0.3.4

- Prefer the matching Desktop SQLite rollout for lists, details and follow-ups. Fall back to the newest active file and reset the timeline on file changes.
- Read the latest 12 turns and load earlier pages on demand. Expand diagnostics for the source, file count, path and last sync. Context compaction events are labeled.
- While visible, the panel polls the selected session every 1.3–5 seconds and the list every 5–15 seconds. Switching back triggers a refresh.
- Follow-ups resume the same thread. Review serializes reservations and checks for changes before launch. Desktop does not share the reservation lock. Check the latest messages before retrying a conflict.

## 0.3.3

Search the full local model list or enter a custom ID. Set reasoning effort separately for default and escalation models. Refresh rereads the local Codex models_cache.json file without discarding unsaved edits.

## 0.3.2

- Opening a workspace scopes the list to that folder. Compatibility binding checks for duplicate roots, missing threads and unsuccessful writes.
- List polling runs independently of details every 5 seconds during activity or 30 seconds when idle. Completion and manual refresh request live quota. Automatic reads reuse verified account, plan and workspace samples for 10 seconds. Failed reads show the sample time when available and retry after 5, 15, 30 and 60 seconds.
- Search covers summary fields across the entire history. The initial scan depends on rollout sizes. Pins load independently of pagination. Refresh keeps loaded pages. Cleanup previews all candidates and processes selected items in batches of up to 25.

## 0.3.0

Integrated Orbit delegation and session management, including task creation, follow-ups, file diffs and isolated worktrees.

## 0.2.0

Introduced the Antigravity panel for code and math reviews, local history and quota monitoring.
