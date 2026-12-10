#!/usr/bin/env bash
# ============================================================================
#  Verify + index EVERY processed document, without opening each one.
#
#  Normally a human verifies each document before it is embedded — that gate is
#  what keeps bad OCR out of the RAG. At corpus scale that is not practical, so
#  this flips the default: index everything now, inspect later, and pull anything
#  wrong back out with Unverify (which deletes its vectors — see
#  doc_pipeline.remove_document_vectors).
#
#  USAGE
#      bash deploy/verify-all.sh              # all three pipelines
#      bash deploy/verify-all.sh fg fg2       # only these
#      bash deploy/verify-all.sh --status     # just report, change nothing
#
#  The stack must be RUNNING (this drives the same HTTP API the panel uses, so
#  indexing happens inside the app process that already holds the Qdrant lock).
#
#  Indexing is serialised on purpose — one background worker per pipeline, because
#  index_document takes a lock and parallel writers would only contend. Expect
#  roughly 30-60s per document on CPU; for a few thousand documents that is many
#  hours. Run it in tmux.
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

declare -A PORT=( [chips]=5001 [fg]=5002 [fg2]=5003 )
STATUS_ONLY=0
PIPES=()
for a in "$@"; do
  case "$a" in
    --status) STATUS_ONLY=1 ;;
    chips|fg|fg2) PIPES+=("$a") ;;
    *) echo "Unknown argument: $a (want chips|fg|fg2|--status)"; exit 2 ;;
  esac
done
[ ${#PIPES[@]} -eq 0 ] && PIPES=(chips fg fg2)

report() {
  local p="$1" port="${PORT[$p]}"
  PIPELINE="$p" uv run python - "$port" <<'PY' 2>/dev/null
import json, sys, urllib.request
sys.path.insert(0, "core")
import pipeline_config as pc
reg = pc.DATA_ROOT / "documents.json"
docs = json.loads(reg.read_text(encoding="utf-8")) if reg.is_file() else []
docs = docs if isinstance(docs, list) else docs.get("documents", [])
proc = [d for d in docs if d.get("status") == "processed"]
ver  = [d for d in docs if d.get("verified")]
idx  = [d for d in docs if d.get("indexed")]
pend = [d for d in proc if not d.get("verified")]
points = "?"
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/db-status", timeout=10) as r:
        points = json.load(r).get("points_count", "?")
except Exception:
    pass
print(f"  {len(docs):>6} registered | {len(proc):>6} processed | {len(ver):>6} verified "
      f"| {len(idx):>6} indexed | {len(pend):>6} awaiting | {points} vectors")
PY
}

for p in "${PIPES[@]}"; do
  port="${PORT[$p]}"
  echo ""
  echo "── $p (:$port) ─────────────────────────────────────────"
  if ! curl -sf -m 10 "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then
    echo "  NOT RUNNING — start the stack first (bash run.sh start)"
    continue
  fi
  report "$p"
  [ "$STATUS_ONLY" = "1" ] && continue

  echo "  verifying every processed document…"
  resp="$(curl -s -m 600 -X POST "http://127.0.0.1:$port/api/documents/verify-bulk" \
      -H 'Content-Type: application/json' \
      -d '{"all_pending": true, "reviewer": "bulk-verify"}')"
  echo "  -> $resp"
  echo "  indexing runs in the background; re-run with --status to watch it."
done

echo ""
echo "Watch progress:  bash deploy/verify-all.sh --status"
echo "Undo one doc:    open it in the panel and press Unverify (removes its vectors)"
