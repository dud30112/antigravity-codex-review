#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_DIR="${TARGET_DIR:-$HOME/.gemini/config/plugins/antigravity-codex-review}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
REBUILD=0
for arg in "$@"; do
  if [ "$arg" = "--rebuild" ]; then REBUILD=1; fi
done

echo "Installing antigravity-codex-review -> $TARGET_DIR"

if [ "$REBUILD" -eq 1 ] || [ ! -f "$REPO_ROOT/dist/index.html" ]; then
  (
    cd "$REPO_ROOT/ui"
    if [ -f package-lock.json ]; then
      npm ci --no-audit --no-fund
    else
      npm install --no-audit --no-fund
    fi
    npm run typecheck
    npm run build
  )
fi

mkdir -p "$TARGET_DIR/server" "$TARGET_DIR/dist" "$TARGET_DIR/assets" "$TARGET_DIR/skills"
cp "$REPO_ROOT/plugin.json" "$REPO_ROOT/pyproject.toml" "$TARGET_DIR/"
cp "$REPO_ROOT/dist/index.html" "$TARGET_DIR/dist/index.html"
cp -R "$REPO_ROOT/assets/." "$TARGET_DIR/assets/"
cp "$REPO_ROOT/server/"*.py "$TARGET_DIR/server/"
cp -R "$REPO_ROOT/skills/." "$TARGET_DIR/skills/"

if [ ! -x "$TARGET_DIR/.venv/bin/python" ]; then
  "$PYTHON_BIN" -m venv "$TARGET_DIR/.venv"
fi
"$TARGET_DIR/.venv/bin/pip" install -q "mcp>=2.0,<3" "pydantic>=2.10.0"

cat > "$TARGET_DIR/mcp_config.json" <<EOF
{
  "mcpServers": {
    "codex_review": {
      "command": "$TARGET_DIR/.venv/bin/python",
      "args": ["-u", "\${PLUGIN_ROOT}/server/main.py", "--data-dir=\${PLUGIN_DATA}"],
      "env": {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "CODEX_REVIEW_APP_HTML": "\${PLUGIN_ROOT}/dist/index.html"
      }
    }
  }
}
EOF

"$TARGET_DIR/.venv/bin/python" -c "import sys; sys.path.insert(0, '$TARGET_DIR'); from server.main import create_server; s = create_server(warmup=False); print('Verified:', s.name)"
echo "Done! Refresh MCP Servers in Antigravity to activate Codex Review."
