# Codex Review

[简体中文](./README.md) · English · [Latest release](https://github.com/dud30112/antigravity-codex-review/releases/latest) · [Installation](#installation) · [Changelog](./CHANGELOG.en.md)

**Ask Gemini to send a review to Codex from Antigravity, then verify the fix in the same Codex conversation.**

Codex Review connects your local Codex CLI to an Antigravity side panel or full-screen view. Keep talking to Gemini while you inspect findings, commands and file changes. Follow-ups retain the original conversation so you can check a fix without pasting the review history into a new chat.

## From finding a bug to verifying the fix

Imagine a store that offers free shipping on orders of \$100 or more. Ask Gemini to check the threshold.

> Ask Codex for a read-only review of the current changes. Focus on the free shipping threshold. Give me a file location and an order amount that reproduces any issue. Open Codex Review to show the results.

Codex spots a rounding bug that makes a \$99.50 order eligible. Send the finding back to Antigravity from the panel. Once Gemini has fixed the calculation and added tests, ask for a second review.

> Have Codex review the fix in the same thread. Verify the expected behavior at \$99.99, \$100.00 and \$100.01.

![The panel shows a rounding bug in the first review and three passing boundary tests in the second](./docs/screenshots/review-en.png)

*The screenshot uses a demo project and simulated review data. You can also start a task directly with **New Review**.*

## What you can do in the panel

| Task | Panel features |
| --- | --- |
| Review code | Inspect P0, P1 and P2 findings, expand command output and read file diffs. |
| Check documents and derivations | Read KaTeX formulas, ask follow-up questions and attach an answer to your next message to Gemini. |
| Delegate changes | Choose read-only review, edits in the current workspace or an isolated Git worktree. Check the execution directory and permissions before sending. |
| Find previous work | Search delegated and local sessions by project, file or message text. Jump to a matching turn. |
| Manage models and quota | Set default and escalation models, adjust reasoning effort and configure separate short-term and weekly alerts. |

## Installation

Install Antigravity, Git and Python 3.11 or later. Make sure your local Codex CLI is signed in and working. The repository includes the compiled panel, so a standard installation does not require Node.js.

Download and extract the [release ZIP](https://github.com/dud30112/antigravity-codex-review/releases/latest), then run the last command for your platform from the directory containing `scripts`. For a Git installation, run the entire block.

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

Refresh MCP servers in Antigravity or restart the app, then ask Gemini to open Codex Review. Use the diagnostics button in the toolbar if the panel cannot find Codex. To update, extract a new release ZIP or run `git pull --ff-only` in your Git checkout, then rerun the installer.

## Follow up in the same session

Set a default model and reasoning effort in the panel. Gemini reads the saved routing settings at each dispatch. Explicit choices take priority. The panel composer can also reuse the previous turn's model and effort.

Keep the panel open while you read. New and unlocked turns use Codex CLI. If the Windows Store version of Codex Desktop holds the thread, Review can submit a read-only text follow-up through the experimental App Server queue. The same workspace must have a completed read-only delegation, an idle thread, an empty queue and verifiable permissions and settings. Manage queued messages and stop desktop tasks in that original conversation.

**Awaiting confirmation** means the requested model or effort differs from the Desktop thread. Nothing was queued. Compare the two selections, align them or explicitly approve the Desktop settings for this turn, then ask Gemini to resend. Restoring a draft or changing the defaults leaves it unsent.

## CLI integration

- Desktop uses `runtime.json`. Antigravity CLI uses `runtime-cli.json` and passes its `data_dir` via `--data-dir`. Run `python server/delegate_cli.py --plan-route --mode read-only` with the plugin's Python to preview desktop routing. See the [dispatch instructions](./skills/codex-review/SKILL.md).
- Check the JSON `status` field. Only `completed` means the review finished. A desktop settings mismatch exits with code `0` and returns `awaiting_confirmation`, `requires_confirmation=true` and `queued=false`. Display `status_label` and `message`. The legacy `error_code=desktop_profile_mismatch` and `error` fields remain available. The upgrade prompt still uses `needs_confirmation`.
- Other writers, edits, worktrees and live web searches use bounded retries for up to 60 seconds after an explicit pre-start conflict. Use `--no-desktop-queue` to keep retries only or `--writer-wait 0` to disable both.
- For `desktop_pending`, check the original conversation before taking any action. Review blocks duplicate submissions and can reconcile a late completion. Only after manually removing the message in Desktop and verifying that it never ran, use `python server/delegate_cli.py --ack-desktop-removed <run_id>` to reconcile the pending entry.

Drafts are stored locally in plain text. Review and Orbit share access to local Codex history but keep separate settings and delegation records. Finish active jobs in the plugin that started them.

## Development

Use a Python virtual environment and a version of Node.js with TypeScript type stripping. Run these commands from the repository root.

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

The build updates `dist/index.html`. The optional browser regressions require Chrome and a resolvable `playwright-core`. They run against a mock host and send no Codex tasks.

```bash
node tests/review_browser.cjs
node tests/review_browser36.cjs
```

## Attribution and license

Based on [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit). Distributed under the [MIT License](./LICENSE).
