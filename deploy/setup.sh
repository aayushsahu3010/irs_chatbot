#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — one-shot setup for a Rocky Linux server (24 cores / 64 GB).
#
#  Run from the repo root:   bash deploy/setup.sh
#
#  Idempotent: safe to re-run. Installs Python deps (uv), Node deps, creates
#  data directories under RAG_DATA_ROOT, and validates the .env.
# ============================================================================
set -euo pipefail

# Resolve repo root as the parent of this script's dir, regardless of CWD.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

echo "==> Repo root: $REPO_ROOT"

# ── 1. .env ─────────────────────────────────────────────────────────────────
if [[ ! -f .env ]]; then
    echo "==> No .env found — copying from .env.example. EDIT IT before starting."
    cp .env.example .env
fi

# Load RAG_DATA_ROOT from .env (default to <repo>/data if unset/commented).
RAG_DATA_ROOT="$(grep -E '^\s*RAG_DATA_ROOT\s*=' .env | tail -n1 | cut -d= -f2- | tr -d ' "' || true)"
RAG_DATA_ROOT="${RAG_DATA_ROOT:-$REPO_ROOT/data}"
echo "==> RAG_DATA_ROOT: $RAG_DATA_ROOT"

# ── 2. System tooling checks ────────────────────────────────────────────────
if ! command -v uv >/dev/null 2>&1; then
    echo "==> 'uv' not found. Install it with:"
    echo "      curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "    then re-run this script (or add ~/.local/bin to PATH)."
    exit 1
fi
if ! command -v node >/dev/null 2>&1; then
    echo "==> 'node' not found. Install Node.js 18+ (e.g. 'sudo dnf module install nodejs:20')."
    exit 1
fi
echo "==> uv:   $(uv --version)"
echo "==> node: $(node --version)"

# ── 2b. OS-level libraries (OpenCV runtime etc.) ─────────────────────────────
# pip/uv can't provide these; without libGL/glib `import cv2` fails and OCR
# ingest breaks. Non-fatal here — the import check in step 3 is the real gate.
echo "==> Installing OS-level libraries (OpenCV runtime, ...)"
bash "$SCRIPT_DIR/install-system-deps.sh" || echo "    !! system-deps step reported warnings — see the verification below."

# ── 3. Python environment ───────────────────────────────────────────────────
echo "==> Syncing Python deps into .venv (uv sync)..."
uv sync

# Prove the native-backed imports actually load. This is what catches the
# "installed everything but OCR doesn't work" case at SETUP time, not mid-ingest.
echo "==> Verifying native imports (cv2, fitz, numpy, easyocr)..."
if ! uv run python - <<'PY'
import importlib, sys
mods = ["numpy", "cv2", "fitz", "easyocr"]
bad = []
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as e:
        bad.append((m, e))
if bad:
    print("FAILED imports:")
    for m, e in bad:
        print(f"  - {m}: {e}")
    sys.exit(1)
print("    OK:", ", ".join(mods))
PY
then
    echo ""
    echo "!!  A native import failed. Most often this is OpenCV's system libs on Linux."
    echo "!!  Fix: bash deploy/install-system-deps.sh   (installs libGL, glib, ...)"
    echo "!!  then re-run: bash deploy/setup.sh"
    exit 1
fi

# ── 4. Node dependencies (fresh install — vendored node_modules are per-OS) ──
echo "==> Installing Node deps: selection/ ..."
( cd selection && rm -rf node_modules && npm install --omit=dev )
echo "==> Installing Node deps: core/05_webui/nodejs/ ..."
( cd core/05_webui/nodejs && rm -rf node_modules && npm install --omit=dev )

# pm2 is the process manager (not an app dependency). Install it globally once.
if command -v pm2 >/dev/null 2>&1; then
  echo "==> pm2 already installed ($(pm2 -v))"
else
  echo "==> Installing pm2 globally (npm install -g pm2) ..."
  npm install -g pm2 || echo "    !! could not install pm2 globally — install it manually: npm install -g pm2"
fi

# ── 5. Data directories (per pipeline) ──────────────────────────────────────
echo "==> Creating data directories under $RAG_DATA_ROOT ..."
mkdir -p "$RAG_DATA_ROOT"
RAG_DATA_ROOT="$RAG_DATA_ROOT" uv run python - <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path("core").resolve()))
import json
reg = json.loads(Path("pipelines.json").read_text(encoding="utf-8"))
for name in reg:
    os.environ["PIPELINE"] = name
    # Fresh import per pipeline so DATA_ROOT re-resolves.
    for m in list(sys.modules):
        if m == "pipeline_config":
            del sys.modules[m]
    import pipeline_config as pc
    pc.ensure_dirs()
    print(f"    {name:5s} -> {pc.DATA_ROOT}")
PY

# ── 6. Logs dir ─────────────────────────────────────────────────────────────
mkdir -p "$REPO_ROOT/logs"

echo ""
echo "============================================================"
echo "  Setup complete."
echo "  Next:"
echo "    1. Edit .env  (JWT_SECRET, Sarvam keys, RAG_DATA_ROOT, admin user)"
echo "    2. Copy your data into $RAG_DATA_ROOT/<pipeline>/"
echo "    3. Start:   pm2 start ecosystem.config.js --env production"
echo "============================================================"
