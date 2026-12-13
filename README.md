# antigravity-codex-review

> Native **Google Antigravity 2.0 (`agy`) MCP App** plugin for local **OpenAI Codex** code, math derivation, and technical document review — rebuilt for speed, lightweight frontend delivery, and clean review ergonomics.

[中文文档](./README.zh-CN.md)

## Highlights

- **Built Specifically for Google Antigravity (`aux_pane` + `global`)**:
  - Click any changed file or Diff header to open it directly in Antigravity via `com.google.antigravity/toggle-aux-pane`.
  - One-click **Send to Antigravity** (`sendMessage`) and **Attach Context** (`updateModelContext`) on every Codex review response.
  - Native Antigravity host theme tokens (`--color-background-*`, `--color-text-*`, `--color-border-*`) with seamless light/dark switching.
- **Fast & Lightweight Architecture**:
  - **Preact + TypeScript + Vite single-file build** (replaces heavy React + Highlight.js stack).
  - **0-RTT First Paint**: `open_codex_review` embeds the initial 25 sessions, settings, and cached quota directly in `structuredContent`.
  - **In-memory `mtime_ns` HTML cache** + short-TTL invalidated session/catalog cache (**~4.9x faster backend first-paint**, **>30x faster repeated HTML resource serving**).
  - **Lazy-loaded 52-Week Overview Heatmap** tab (computed only on demand).
- **Code + Math/Research Review Ready**:
  - Automatic **`P0 / P1 / P2`** review severity badges, collapsible reasoning & command logs, and unified Worktree Diff viewer.
  - Built-in **KaTeX** inline & display math rendering with optimized core `woff2` fonts (`font-display: swap`) so Codex can audit equations, papers, and derivations alongside code.
- **Full Feature Parity**:
  - Session search, status/project filters, pagination, archive/restore, permanent delete, invalid-session cleanup, project management, isolated Git worktree diff & cleanup, live quota tracking, model/effort routing settings, and Doctor diagnostics.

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
npm install
npm run typecheck
npm run build
```

Run backend tests & benchmark:
```bash
pytest -q
python scripts/bench.py
```

## Attribution & License

MIT License — see [LICENSE](./LICENSE).  
Inspired by and refactored from [LIU423/agy-codex-orbit](https://github.com/LIU423/agy-codex-orbit) (MIT).
