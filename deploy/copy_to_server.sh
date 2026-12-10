#!/usr/bin/env bash
# Copy this project to the Linux production server, excluding the heavy,
# machine-specific, regeneratable trees (.venv, node_modules). Everything else —
# code, data/, .env, the OCR'd web corpus — is transferred.
#
# Uses rsync over ssh: the exclude-capable, re-runnable equivalent of scp (only
# changed files move on a second run). If the server has no rsync, see the
# tar-over-ssh fallback at the bottom.
#
# Usage:
#   REMOTE=user@host REMOTE_DIR=/opt/rag2 bash deploy/copy_to_server.sh
# Optional:
#   PORT=22  KEY=~/.ssh/id_rsa  DELETE=1   (DELETE mirrors deletions — off by default)
set -euo pipefail

REMOTE="${REMOTE:?set REMOTE=user@host}"
REMOTE_DIR="${REMOTE_DIR:?set REMOTE_DIR=/path/on/server}"
PORT="${PORT:-22}"
KEY="${KEY:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCAL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"     # deploy/ -> repo root

SSH="ssh -p $PORT"
[ -n "$KEY" ] && SSH="$SSH -i $KEY"

# --delete is OFF by default: it would remove server files absent locally, which
# could wipe server-side data. Enable only when you intend an exact mirror.
DELETE_FLAG=""
[ "${DELETE:-0}" = "1" ] && DELETE_FLAG="--delete"

echo ">> Syncing $LOCAL_DIR/ -> $REMOTE:$REMOTE_DIR/ (excluding .venv, node_modules)"
rsync -az $DELETE_FLAG --info=progress2 -e "$SSH" \
  --exclude='.venv/' \
  --exclude='node_modules/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  "$LOCAL_DIR/" "$REMOTE:$REMOTE_DIR/"

echo ">> Done. On the server, next steps:"
echo "     cd $REMOTE_DIR"
echo "     python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt"
echo "     (cd core/05_webui/nodejs && npm ci)   # and selection/ if used"
echo "     python core/relocate_registry_paths.py   # fix documents.json paths for this host"

# ---------------------------------------------------------------------------
# tar-over-ssh fallback (no rsync on either side). Same excludes:
#   tar --exclude=.venv --exclude=node_modules --exclude=__pycache__ \
#       --exclude='*.pyc' -czf - -C "$LOCAL_DIR" . \
#     | ssh -p "$PORT" ${KEY:+-i "$KEY"} "$REMOTE" "mkdir -p '$REMOTE_DIR' && tar -xzf - -C '$REMOTE_DIR'"
# ---------------------------------------------------------------------------
