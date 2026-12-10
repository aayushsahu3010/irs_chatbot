#!/usr/bin/env bash
# ============================================================================
#  Local OCR model servers for STAGE2_ENGINE=vlm — vLLM, OpenAI-compatible API.
#  No cloud OCR: every page is read by a model on this machine's GPU.
#
#      bash deploy/ocr-server.sh install           # one-time: vLLM in its OWN venv
#      bash deploy/ocr-server.sh                   # primary  model on :8001 (foreground)
#      bash deploy/ocr-server.sh fallback          # fallback model on :8002 (foreground)
#      bash deploy/ocr-server.sh status            # which servers answer
#      bash deploy/ocr-server.sh smoke <pdf> [page] # OCR one page: verdict, tables, text
#
#  Run each server in its own tmux window and leave it up for the whole OCR run:
#      tmux new -s ocr      ->  bash deploy/ocr-server.sh
#      Ctrl-b c             ->  bash deploy/ocr-server.sh fallback
#  The first start downloads the weights from Hugging Face (8B ~17 GB, 32B-FP8
#  ~33 GB); later starts load from the cache in a minute or two.
#
#  RECOMMENDED FOR THE BULK RUN — two passes. Speed is set by how many pages the
#  primary can hold at once, i.e. by its KV-cache memory:
#    pass 1  primary ALONE with most of the card (~40-50 pages in flight):
#              OCR_PRIMARY_GPU_UTIL=0.85 bash deploy/ocr-server.sh
#            .env: leave OCR_VLM_FALLBACK_URL unset (flagged pages get a second
#            look from the primary at higher resolution)
#    pass 2  stop it; start both servers with the defaults below; set
#            OCR_VLM_FALLBACK_URL; re-OCR only the partial/failed documents:
#              ... core/01_preprocessing/ocr_scanned.py --corpus <c> --retry-flagged
#  Running both servers for the whole corpus also works, ~3x slower.
#
#  GPU MEMORY (one 80 GB H100), both servers: primary 0.35 + fallback 0.55 = 0.90.
#  That is for the bulk OCR run, while the answering LLM is NOT loaded.
#    primary  8B bf16 ~18 GB weights -> ~8 GB KV cache (~55k tokens, ~8 pages at once)
#    fallback 32B FP8 ~35 GB weights -> ~7 GB KV cache (~25k tokens, 1-2 pages at once;
#             it only sees the pages the gate flags)
#  These are estimates: on day 1 read vLLM's startup line "# GPU blocks / maximum
#  concurrency" and adjust the two fractions (their sum must stay <= ~0.9). If the
#  fallback will not start for lack of KV cache, raise OCR_FALLBACK_GPU_UTIL, or
#  skip it (unset OCR_VLM_FALLBACK_URL: the primary then re-reads flagged pages).
#  When OCR is done, stop both (Ctrl-C) and start the LLM. OCR never runs next to
#  the answering model: new documents wait for the next OCR run.
#
#  Then in .env (the app side):
#      STAGE2_ENGINE=vlm
#      OCR_VLM_URL=http://127.0.0.1:8001/v1
#      OCR_VLM_FALLBACK_URL=http://127.0.0.1:8002/v1
#  (Without the fallback server, leave OCR_VLM_FALLBACK_URL unset: flagged pages
#   then get a second look from the primary model at higher resolution.)
#
#  Override any default below through the environment, e.g.
#      OCR_PRIMARY_MODEL=Qwen/Qwen3-VL-8B-Instruct-FP8 bash deploy/ocr-server.sh
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"
# With <repo>/.storage present, model weights (HF_HOME), the vLLM venv and all
# caches live inside the clone instead of the home directory.
source "$SCRIPT_DIR/storage-env.sh"

# vLLM pins its own torch/CUDA build. It lives in a separate venv so it can never
# change the app's environment (uv sync would fight it, and vice versa).
VLLM_VENV="${VLLM_VENV:-$HOME/.venvs/vllm}"
VLLM_VERSION="${VLLM_VERSION:->=0.11.0}"          # Qwen3-VL support starts at 0.11

OCR_PRIMARY_MODEL="${OCR_PRIMARY_MODEL:-Qwen/Qwen3-VL-8B-Instruct}"
OCR_PRIMARY_PORT="${OCR_PRIMARY_PORT:-8001}"
OCR_PRIMARY_GPU_UTIL="${OCR_PRIMARY_GPU_UTIL:-0.35}"

OCR_FALLBACK_MODEL="${OCR_FALLBACK_MODEL:-Qwen/Qwen3-VL-32B-Instruct-FP8}"
OCR_FALLBACK_PORT="${OCR_FALLBACK_PORT:-8002}"
OCR_FALLBACK_GPU_UTIL="${OCR_FALLBACK_GPU_UTIL:-0.55}"

# Page image (<= 3200 px long side at fallback resolution ~ 7k image tokens) +
# prompt + up to 8k output tokens (OCR_VLM_MAX_TOKENS) fits in 16k. vLLM refuses to
# start if its KV cache cannot hold ONE request of this length, so do not raise it
# without giving the server more memory.
OCR_MAX_MODEL_LEN="${OCR_MAX_MODEL_LEN:-16384}"
OCR_MAX_NUM_SEQS="${OCR_MAX_NUM_SEQS:-64}"
OCR_VLLM_EXTRA_ARGS="${OCR_VLLM_EXTRA_ARGS:-}"   # e.g. "--async-scheduling"

die() { echo "ERROR: $*" >&2; exit 1; }

vllm_bin() {
  local b="$VLLM_VENV/bin/vllm"
  [ -x "$b" ] || die "vLLM is not installed in $VLLM_VENV — run: bash deploy/ocr-server.sh install"
  echo "$b"
}

cmd_install() {
  command -v nvidia-smi >/dev/null || die "nvidia-smi not found — install the NVIDIA driver first"
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
  command -v uv >/dev/null || die "uv is not on PATH (https://docs.astral.sh/uv/)"
  echo "==> creating $VLLM_VENV (Python 3.12) and installing vllm$VLLM_VERSION"
  uv venv "$VLLM_VENV" --python 3.12
  uv pip install --python "$VLLM_VENV/bin/python" "vllm$VLLM_VERSION"
  "$VLLM_VENV/bin/python" -c "import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__, '| CUDA', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')"
  echo "==> done. Start the servers:  bash deploy/ocr-server.sh   and   bash deploy/ocr-server.sh fallback"
}

serve() {  # serve <model> <port> <gpu-util> <served-name>
  local bin; bin="$(vllm_bin)"
  echo "==> serving $1 as '$4' on 127.0.0.1:$2 (gpu-memory-utilization $3)"
  # vLLM samples with FlashInfer kernels it COMPILES on first use (JIT: needs `ninja`
  # and the CUDA toolkit). The GPU VM has neither — the engine died at start-up with
  # "No such file or directory: 'ninja'". PyTorch's own sampler gives the same tokens
  # without a compile step. (The venv's bin on PATH serves any other tool it looks for.)
  export VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}"
  export PATH="$VLLM_VENV/bin:$PATH"
  # 127.0.0.1 only: the OCR server is an internal service, never exposed.
  # Images only (video disabled saves the memory vLLM would reserve for it).
  # shellcheck disable=SC2086
  exec "$bin" serve "$1" \
    --host 127.0.0.1 --port "$2" \
    --served-model-name "$4" \
    --gpu-memory-utilization "$3" \
    --max-model-len "$OCR_MAX_MODEL_LEN" \
    --max-num-seqs "$OCR_MAX_NUM_SEQS" \
    --limit-mm-per-prompt.video 0 \
    $OCR_VLLM_EXTRA_ARGS
}

cmd_status() {
  local name port
  for spec in "primary:$OCR_PRIMARY_PORT" "fallback:$OCR_FALLBACK_PORT"; do
    name="${spec%%:*}"; port="${spec##*:}"
    if out="$(curl -fsS -m 5 "http://127.0.0.1:$port/v1/models" 2>/dev/null)"; then
      echo "$name  :$port  UP   $(printf '%s' "$out" | grep -o '"id":"[^"]*"' | head -1)"
    else
      echo "$name  :$port  down"
    fi
  done
}

cmd_smoke() {  # smoke <pdf> [page]
  local pdf="${1:-}" page="${2:-1}"
  [ -f "$pdf" ] || die "usage: bash deploy/ocr-server.sh smoke <pdf> [page]"
  PDF="$pdf" PAGE="$page" uv run python - <<'PY'
import json, os, sys, time
sys.path.insert(0, "core")
import pipeline_config  # noqa: F401  (loads .env: OCR_VLM_* settings)
from importlib import import_module
vlm_ocr = import_module("01_preprocessing.vlm_ocr")
from pathlib import Path
eng = vlm_ocr.VlmEngine.from_env()
print(eng.preflight())
pdf, page = Path(os.environ["PDF"]), int(os.environ["PAGE"])
t0 = time.monotonic()
out = eng.ocr_page(pdf, page - 1)
print(f"\npage {page}: {out.final.verdict.status} via {out.final.engine} "
      f"in {time.monotonic() - t0:.1f}s, ink {out.ink_ratio:.3f}")
for a in out.attempts:
    print("  attempt:", json.dumps(a.summary(), ensure_ascii=False))
for t in out.final.tables:
    print(f"\n  table {t['id']}: caption={t['caption']!r} unit={t['unit']} ({t['unit_confidence']}) "
          f"cols={t['columns']} rows={len(t['rows'])}")
print("\n" + "-" * 78 + "\n" + out.final.verdict.text[:3000])
PY
}

case "${1:-primary}" in
  install)  cmd_install ;;
  primary)  serve "$OCR_PRIMARY_MODEL" "$OCR_PRIMARY_PORT" "$OCR_PRIMARY_GPU_UTIL" "ocr-primary" ;;
  fallback) serve "$OCR_FALLBACK_MODEL" "$OCR_FALLBACK_PORT" "$OCR_FALLBACK_GPU_UTIL" "ocr-fallback" ;;
  status)   cmd_status ;;
  smoke)    shift; cmd_smoke "$@" ;;
  -h|--help) sed -n '2,32p' "$0" ;;
  *) die "unknown command '$1' (install | primary | fallback | status | smoke <pdf> [page])" ;;
esac
