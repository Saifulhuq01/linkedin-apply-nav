#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────
# Apply-Nav — Start script (Linux / macOS)
# First run installs everything; later runs start in seconds.
# ─────────────────────────────────────────────────────────
set -euo pipefail
cd "$(dirname "$0")"

echo "Apply-Nav — LinkedIn Job Application Dashboard"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

if ! command -v uv >/dev/null 2>&1; then
    echo ""
    echo "✗ 'uv' is not installed. It sets up Python and all packages for you."
    echo "  Fedora:        sudo dnf install uv"
    echo "  Ubuntu/macOS:  curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "Then run ./run_dashboard.sh again."
    exit 1
fi

if [ ! -f config.local.yaml ]; then
    cp config.yaml config.local.yaml
    echo "✓ Created config.local.yaml (your private settings — never committed)"
fi
mkdir -p data/resumes

# Python 3.13 + packages (uv downloads them only the first time)
export UV_PYTHON_DOWNLOADS=automatic
echo "Checking Python packages..."
uv sync --quiet

# Browser used for LinkedIn (downloaded once, ~150 MB)
if [ ! -f data/.browser-installed ]; then
    echo "Downloading the automation browser (one time only)..."
    uv run --quiet python -m patchright install chromium
    touch data/.browser-installed
fi

PORT=$(uv run --quiet python -c "import yaml;c={};[c.update(yaml.safe_load(open(f)) or {}) for f in ('config.yaml','config.local.yaml')];print((c.get('app') or {}).get('port',8000))" 2>/dev/null || echo 8000)
URL="http://localhost:${PORT}"

( sleep 3
  if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1
  elif command -v open >/dev/null 2>&1; then open "$URL"; fi ) &

echo "Starting dashboard at $URL  (press Ctrl+C to stop)"
exec uv run --quiet python job_applier_dashboard.py
