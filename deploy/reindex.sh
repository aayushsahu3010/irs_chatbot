#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — (re)build the Qdrant collections for pipelines whose documents are
#  verified but not embedded (so the chat "send" button stays disabled because
#  /api/init reports "collection does not exist").
#
#  Stops the stack (the local Qdrant store is single-writer), re-embeds every
#  VERIFIED doc via the production path, then restarts. Safe to re-run.
#
#     bash deploy/reindex.sh              # default: chips fg  (already-reviewed docs)
#     bash deploy/reindex.sh chips        # one pipeline
#     bash deploy/reindex.sh chips fg fg2 # include fg2 (only its verified docs)
#
#  NOTE: first run downloads the bge-m3 embedding model (~4.6 GB) if not cached.
#  fg2's scraped docs are intentionally NOT bulk-indexed here — verify them in the
#  panel so they get human review first.
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PIPELINES=("$@")
[[ ${#PIPELINES[@]} -eq 0 ]] && PIPELINES=(chips fg)
PM2="pm2"   # globally-installed process manager (npm install -g pm2)

echo "==> Stopping the stack to release the Qdrant lock..."
$PM2 stop chips-rag >/dev/null 2>&1 || true
sleep 3

rc=0
for p in "${PIPELINES[@]}"; do
    echo ""
    echo "========== reindexing: $p =========="
    if ! PIPELINE="$p" uv run python core/reindex_pipeline.py; then
        echo "!! reindex for $p reported errors (continuing)"
        rc=1
    fi
done

echo ""
echo "==> Restarting the stack..."
$PM2 start chips-rag >/dev/null 2>&1 || $PM2 start ecosystem.config.js >/dev/null 2>&1 || true

echo ""
echo "------------------------------------------------------------"
echo "Done. Give the pipelines ~30s to boot, then the chips/fg chat"
echo "'send' button should enable (the collection now exists)."
echo "Verify with:  bash deploy/report.sh"
echo "------------------------------------------------------------"
exit $rc
