# Codex Review 0.3.6

[简体中文使用与维护说明](./README.zh-CN.md)

Review code, math and documents in Antigravity, delegate implementation tasks and manage local Codex sessions from the same Preact panel.

## Changes in 0.3.6

- Project changes close mismatched conversations. Native follow-ups display their execution directory and use the latest recognized sandbox. Unknown and unrestricted policies fall back to read-only. Switching to workspace write requires confirmation. Automatic sync leaves sidebar sections unchanged.
- Waiting and uncertain threads stay protected. Cancellation checks process identity and exit, with a retry on failure. Session deletion keeps worktrees and outputs by default. Batch deletion keeps them too. Retained logs and outputs remain subject to normal retention limits. Preview and select only clean, merged, verified worktrees.
- Plus/Pro plan mismatches and empty quota windows trigger a fresh check. Invalid samples cannot drive downgrades. Route preview and execution share model selection and preserve supported manual effort choices.
- New drafts belong to their project. Follow-up drafts retain the revision and turn count used for composing. Resolve conflicts across panels, check new turns before sending and use request receipts after timeouts. Local drafts are plain text.
- Mixed-format turns are parsed individually. Versioned caches invalidate on parser changes. Cancellable searches reuse file summaries and in-memory hit locations. Jump to an older matching turn and navigate loaded hits. Cold histories may require an initial scan.
- Overlapping Review writers are blocked. Mixed reads and writes show a warning. Opt into an availability reminder and retry manually. Desktop does not share this lock. Git status and file metadata distinguish concurrent changes and prior edits from event-confirmed changes, without identifying other writers.
- Follow completion notices and use reading diagnostics to copy the last prompt, prepare a new task, open the workspace or retry project sync. Compatibility updates check rollout identity, completion and file revision. Settings have grouped navigation.

## Changes in 0.3.5

- Failed detail loads retry from a full snapshot. Use diagnostics to open the record directory or rebuild a thread index. Follow-ups check revisions and incomplete writes. Restore a failed send alongside a newer draft. Verify delivery before resending. Drafts and pending messages use plain-text panel storage until cleared, with an in-memory fallback.
- A single scan supplies the filtered list, archive count and global activity. Stable native conversations use a disposable SQLite index of summaries and byte positions after the first open. Changed, active and merged histories use the parser. The panel loads up to 12 recent turns, targeting 512 KiB of text. Expand long answers and command logs on demand. Jump within loaded turns, collapse logs, show Q&A or return to the latest update.
- Combine source, status, project and date filters. Try `project:"my project" model:example after:2026-01-01 status:completed`, `file:main.py` or `in:body keyword`. Dates use the update day with an inclusive lower and exclusive upper bound. Optional body search reads prompts and final replies without persisting a full-text copy. Mixed origin is inferred. Select a project to edit its local alias. Recent projects and aliases are keyed by path.
- Follow-ups reuse a recognized previous model and compatible effort, with automatic fallback. New tasks support light, standard and complex tiers. Preview uses recent quota. Dispatch checks applicable guardrails again for automatic and inherited choices. Explicit model selection takes priority.
- Separate warning and downgrade thresholds accept 5–90% inclusive. Defaults are 20% and 15%. Existing weekly thresholds migrate to both fields. Global completion triggers an immediate quota check and one follow-up after about five seconds.

## Changes in 0.3.4

- Prefer the matching Desktop SQLite rollout for lists, details and follow-ups. Fall back to the newest active file and reset the timeline on file changes.
- Read the latest 12 turns and load earlier pages on demand. Expand diagnostics for the source, file count, path and last sync. Context compaction events are labeled.
- While visible, the panel polls the selected session every 1.3–5 seconds and the list every 5–15 seconds. Switching back triggers a refresh.
- Follow-ups resume the same thread. Review serializes reservations and checks for changes before launch. Desktop does not share the reservation lock. Check the latest messages before retrying a conflict.

## Changes in 0.3.3

Search the full local model list or enter a custom ID. Set reasoning effort separately for default and escalation models. Refresh rereads the local Codex models_cache.json file without discarding unsaved edits.

## Changes in 0.3.2

- Opening a workspace scopes the list to that folder. Compatibility binding checks for duplicate roots, missing threads and unsuccessful writes.
- List polling runs independently of details every 5 seconds during activity or 30 seconds when idle. Completion and manual refresh request live quota. Automatic reads reuse verified account, plan and workspace samples for 10 seconds. Failed reads show the sample time when available and retry after 5, 15, 30 and 60 seconds.
- Search covers summary fields across the entire history. The initial scan depends on rollout sizes. Pins load independently of pagination. Refresh keeps loaded pages. Cleanup previews all candidates and processes selected items in batches of up to 25.

## Workflow

- Select a project and verify the workspace. Choose read-only review, sequential workspace edits or an isolated Git worktree. Follow up in the same session and inspect progress, command output, changes and results. Shared workspace diffs may include unrelated edits.
- Pin sessions, fold projects, filter by origin, project or activity, and preview manual assignment fixes. Automatic sync binds desktop projects by path and leaves sidebar sections alone.
- View KaTeX formulas, P0/P1/P2 findings, collapsible commands and file diffs. Send replies back to Antigravity or attach context.
- Visible panels refresh quota every 15 seconds during activity and every 60 seconds when idle. Plus and Pro windows follow reported durations. Weekly fallback is opt-in.
- The first payload embeds up to 25 sessions and settings. The server caches HTML and model metadata. Running lists bypass the short session cache. The overview loads on demand.

Review uses its own plugin data and MCP entrypoint. Both plugins can read local Codex history. Orbit-specific settings and delegation records stay in Orbit. Finish ongoing jobs in their original plugin.

## Installation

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

## Development

```bash
cd ui
npm ci
npm run typecheck
npm run build
npm run check:dist
cd ..
```

Run backend tests & benchmark:
```bash
python -m pytest -q tests
node --experimental-strip-types --test ui/*.test.mjs
node tests/test_markdown.mjs
python scripts/bench.py
```

## Attribution & License

MIT License — see [LICENSE](./LICENSE).  
Inspired by and refactored from [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit) (MIT).

Optional browser regression with Chrome and playwright-core available to Node. The mock host sends no Codex tasks.

    node tests/review_browser.cjs
    node tests/review_browser36.cjs
