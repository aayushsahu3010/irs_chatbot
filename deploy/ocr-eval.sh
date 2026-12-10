#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — how well does the OCR read HINDI? Measured on the corpus's own pages.
#
#      bash deploy/ocr-eval.sh          next to a running OCR pass: the running model
#                                       reads the pages exactly as the pipeline does
#                                       (page turning, loop re-read, second read at
#                                       300 dpi), plus what the pipeline already wrote
#      bash deploy/ocr-eval.sh compare  needs the whole GPU — stop the OCR run first
#                                       (tmux attach -t rag, Ctrl-C, Ctrl-b d). Reads
#                                       the pages with the OCR model as above, then
#                                       with the bigger Qwen3-VL-32B-Instruct-FP8
#                                       (~33 GB download the first time), and prints
#                                       the command that resumes OCR. ~40 minutes.
#      bash deploy/ocr-eval.sh quick <tag>   next to a running OCR pass: one read per
#                                       page by the running server, labelled <tag> —
#                                       to check a server setting (e.g. kvfp8) against
#                                       compare's run of the same model
#      bash deploy/ocr-eval.sh score    print the scores again
#
#  The pages: tests/eval/ocr_hindi_set.json — 52 Hindi pages (GAD letters and
#  orders, Finance text and budget tables, CHiPS) with reference text: the old
#  pipeline's Sarvam reading, or the PDF's own clean Unicode text.
#  scripts/ocr_hindi_eval.py explains every number in the report.
#  Output: logs/ocr_eval/report.txt — then `bash deploy/report.sh` sends it back.
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -d .storage ] && source deploy/storage-env.sh

STATE_DIR=.storage/state/gpu-vm
OUT=logs/ocr_eval
mkdir -p "$OUT" logs/gpu-vm
PY=.venv/bin/python
py() { if [ -x "$PY" ]; then "$PY" "$@"; else uv run python "$@"; fi; }
port_up() { curl -sf -m 5 "http://127.0.0.1:$1/v1/models" >/dev/null 2>&1; }
die() { echo "✗ $*" >&2; exit 1; }
EVAL=scripts/ocr_hindi_eval.py

# the OCR model the pipeline runs with (gpu-vm.sh records it when it starts the server)
PRIMARY="$(awk '{print $2}' "$STATE_DIR/ocr-primary.util" 2>/dev/null)"
PRIMARY="${PRIMARY:-${OCR_PRIMARY_MODEL:-Qwen/Qwen3-VL-8B-Instruct}}"
BIG="${OCR_FALLBACK_MODEL:-Qwen/Qwen3-VL-32B-Instruct-FP8}"

score() {
  py "$EVAL" stage2 --label pipeline || true
  py "$EVAL" score --pages --diffs 60 --json "$OUT/scores.json" | tee "$OUT/report.txt"
  echo
  echo "report: $OUT/report.txt — send it back with: bash deploy/report.sh"
}

pipeline_read() {  # the pipeline's own reading: 200 dpi, turning, loop re-read, 2nd read
  py "$EVAL" run --label "$(basename "$PRIMARY")-pipeline" --about "$PRIMARY" \
     --url "$1" --dpi 200 --max-side 2400 --full --concurrency 16
}

server_alone() {  # server_alone primary|fallback <model> <port>  (background; prints pid)
  local log="logs/gpu-vm/ocr-eval-$1.log"
  if [ "$1" = primary ]; then
    OCR_PRIMARY_MODEL="$2" OCR_PRIMARY_GPU_UTIL=0.85 setsid bash deploy/ocr-server.sh primary >> "$log" 2>&1 < /dev/null &
  else
    OCR_FALLBACK_MODEL="$2" OCR_FALLBACK_GPU_UTIL=0.85 setsid bash deploy/ocr-server.sh fallback >> "$log" 2>&1 < /dev/null &
  fi
  local pid=$! waited=0
  until port_up "$3"; do
    kill -0 "$pid" 2>/dev/null || { tail -25 "$log" >&2; die "$2 stopped while starting (log: $log)"; }
    sleep 10; waited=$((waited + 10))
    (( waited % 120 == 0 )) && echo "   …$2 still starting ($((waited / 60)) min; a first start downloads the weights)" >&2
    (( waited > 3600 )) && die "$2 not up after 60 min (log: $log)"
  done
  echo "$pid"
}

stop_pid() { kill -TERM -- "-$1" 2>/dev/null; sleep 8; kill -KILL -- "-$1" 2>/dev/null; sleep 2; }

case "${1:-}" in
  score) score ;;

  compare|32b)
    pgrep -f "core/01_preprocessing/ocr_scanned.py" >/dev/null \
      && die "an OCR pass is running. Stop it first (tmux attach -t rag, Ctrl-C, then Ctrl-b d), then run this again."
    port_up 8000 && die "the chat model is running (serve). Stop it first: bash deploy/gpu-vm.sh stop"
    echo "stopping the OCR servers"
    bash deploy/gpu-vm.sh stop >/dev/null 2>&1 || true

    echo "== $PRIMARY: the pipeline's reading, with page turning and the loop re-read"
    pid="$(server_alone primary "$PRIMARY" 8001)" || exit 1
    pipeline_read http://127.0.0.1:8001/v1 || { stop_pid "$pid"; die "reading the pages failed"; }
    stop_pid "$pid"

    echo "== $BIG: the bigger model, as a reader on its own (200 and 300 dpi)"
    pid="$(server_alone fallback "$BIG" 8002)" || exit 1
    for res in "200 2400" "300 3200"; do
      set -- $res
      py "$EVAL" run --label "$(basename "$BIG")-$1" --about "$BIG" --url http://127.0.0.1:8002/v1 \
         --dpi "$1" --max-side "$2" --concurrency 16 || { stop_pid "$pid"; die "reading the pages failed"; }
    done
    stop_pid "$pid"
    score
    echo
    echo "Resume the OCR run (it picks up where it stopped):"
    echo "    OCR_PRIMARY_MODEL=$PRIMARY bash deploy/gpu-vm.sh ocr"
    ;;

  "")
    port_up 8001 || die "the OCR server is not running on :8001. It runs during the OCR phase \
(bash deploy/gpu-vm.sh ocr). With the GPU free, use: bash deploy/ocr-eval.sh compare"
    pipeline_read http://127.0.0.1:8001/v1 || die "reading the pages failed"
    score
    ;;

  quick)  # quick <tag>: the RUNNING server, one read per page at 200 dpi — directly
          # comparable with compare's "<model>-200" run (e.g. after a server setting changed)
    [ -n "${2:-}" ] || die "usage: bash deploy/ocr-eval.sh quick <tag>   (e.g. kvfp8)"
    port_up 8001 || die "the OCR server is not running on :8001"
    py "$EVAL" run --label "$(basename "$PRIMARY")-200-$2" --about "$PRIMARY ($2)" \
       --url http://127.0.0.1:8001/v1 --dpi 200 --max-side 2400 --concurrency 16 || die "reading the pages failed"
    score
    ;;

  *) die "usage: bash deploy/ocr-eval.sh [compare|quick <tag>|score]" ;;
esac
