#!/usr/bin/env bash
# ============================================================================
#  Re-OCR every document that previously FAILED or was deferred, with NO limits,
#  then import + verify. Recovers docs stuck in "processing" after a run where
#  the Sarvam OCR endpoint reset the connection or PDFs exceeded the page cap.
#
#  RUN IT IN tmux — hundreds of OCR calls + embedding takes hours:
#      tmux new -s ocr
#      bash deploy/reingest-failed.sh
#      (detach: Ctrl-b d   reattach: tmux attach -t ocr)
#
#  One pipeline only:   PIPELINES="fg" bash deploy/reingest-failed.sh
#
#  Safe to re-run: it only touches docs that still have no text. If some docs
#  fail again on a transient reset, just run it again — it retries the stragglers.
#  (The stack must be RUNNING for the verify step, which drives the panel's API.)
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PIPELINES="${PIPELINES:-chips fg fg2}"

echo "== reingest-failed: pipelines = [$PIPELINES] =="

# 1) Clear OCR_FAILED skip-markers so previously-failed docs are retried.
#    Docs that already have text (structured.md) are left untouched.
for P in $PIPELINES; do
  n=$(find "data/$P" -name OCR_FAILED 2>/dev/null | wc -l | tr -d ' ')
  find "data/$P" -name OCR_FAILED -delete 2>/dev/null || true
  echo "  [$P] cleared ${n:-0} OCR_FAILED marker(s)"
done

# 2) OCR every not-yet-done PDF — no --head, no --limit, no page cap.
for P in $PIPELINES; do
  echo ""
  echo "== OCR $P  (whole corpus, --max-pages 0) =="
  PIPELINE="$P" uv run python core/01_preprocessing/ocr_scanned.py \
      --corpus "data/scrapped_data/$P" --max-pages 0
done

# 3) Register newly-OCR'd docs -> they flip to 'processed'.
echo ""
echo "== import =="
bash deploy/ingest-all.sh import --keep-data --keep-stack --yes

# 4) Verify + embed everything processed (needs the stack running).
echo ""
echo "== verify + index =="
bash deploy/verify-all.sh $PIPELINES

echo ""
echo "== DONE. If any docs failed again on a transient reset, just re-run this script. =="
