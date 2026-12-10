#!/usr/bin/env bash
# CHiPS-RAG runner for Linux/macOS. Wraps a globally-installed PM2 (install once
# with `npm install -g pm2`). Starts the selection gateway on :3000, which
# auto-launches all three pipelines (Flask 5001-5003 + Node UI 3001-3003).
#
#   ./run.sh install       # one-time: uv sync + npm install (both node dirs)
#   ./run.sh start         # start the stack (development mode)
#   ./run.sh start --prod  # start in production mode
#   ./run.sh restart      # on a managed GPU VM, ensure the chat model + app are up
#   ./run.sh restart --gpu # explicitly use the GPU VM startup workflow
#   ./run.sh status | logs | restart | stop
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# Model weights / package caches inside the clone when <repo>/.storage exists.
source "$ROOT/deploy/storage-env.sh"
PM2=(pm2)

require_pm2() {
  command -v pm2 >/dev/null || {
    echo "pm2 not found on PATH. Install it once with:  npm install -g pm2" >&2
    exit 1
  }
}

check_env() {
  if [ ! -f "$ROOT/.env" ]; then
    echo "WARNING: no .env at repo root. Copy .env.example to .env and set at least" >&2
    echo "         JWT_SECRET, the <BOT>_ADMIN_PASSWORD seeds, and SARVAM_API_KEY_*." >&2
  fi
}

env_value() {
  local key="$1"
  if [ -n "${!key:-}" ]; then printf '%s\n' "${!key}"; return; fi
  [ -f "$ROOT/.env" ] || return 0
  sed -n "s/^[[:space:]]*$key[[:space:]]*=[[:space:]]*//p" "$ROOT/.env" \
    | tail -1 | tr -d '\r\"\047' | sed 's/[[:space:]]*$//'
}

managed_gpu_chat() {
  # The SDC VM can point localhost:8000 at an SSH tunnel. Only a host that has
  # actually managed a local vLLM chat server should start one during restart.
  [ "$(env_value LLM_MANAGE_SERVER)" != 0 ] || return 1
  [ -f "$ROOT/.storage/state/gpu-vm/chat.spec" ] || return 1
  [ -x "${VLLM_VENV:-$HOME/.venvs/vllm}/bin/vllm" ] || return 1
  [ "$(env_value LLM_PROVIDER)" = gpu ] || return 1
  case "$(env_value LLM_BASE_URL)" in
    http://127.0.0.1:8000|http://127.0.0.1:8000/|http://127.0.0.1:8000/v1|http://127.0.0.1:8000/v1/|\
    http://localhost:8000|http://localhost:8000/|http://localhost:8000/v1|http://localhost:8000/v1/) return 0 ;;
    *) return 1 ;;
  esac
}

restart_gpu() {
  local spec="$ROOT/.storage/state/gpu-vm/chat.spec" model util max_len extra
  if [ -f "$spec" ]; then
    # Keep the model/settings previously served; explicit shell settings win.
    read -r model util max_len extra < "$spec"
    export CHAT_MODEL="${CHAT_MODEL:-$model}" CHAT_GPU_UTIL="${CHAT_GPU_UTIL:-$util}"
    export CHAT_MAX_LEN="${CHAT_MAX_LEN:-$max_len}" CHAT_VLLM_ARGS="${CHAT_VLLM_ARGS-$extra}"
  fi
  echo "==> GPU restart: ensuring the chat model is ready before starting the app"
  bash "$ROOT/deploy/gpu-vm.sh" serve
}

case "${1:-help}" in
  install)
    command -v uv   >/dev/null || { echo "install uv: https://docs.astral.sh/uv/"; exit 1; }
    command -v node >/dev/null || { echo "install Node.js 18+"; exit 1; }
    echo "==> OS-level libraries (OpenCV runtime, ...)"; bash deploy/install-system-deps.sh || echo "   (system-deps warnings — the import check below is the real gate)"
    echo "==> uv sync (Python env -> .venv)";            uv sync
    echo "==> npm install (selection gateway)";          ( cd selection && npm install )
    echo "==> npm install (pipeline UI + nodemailer)";   ( cd core/05_webui/nodejs && npm install )
    command -v pm2 >/dev/null || { echo "==> npm install -g pm2 (process manager)"; npm install -g pm2; }
    echo "==> Verifying native imports (cv2, fitz, numpy, easyocr)..."
    if ! uv run python -c "import numpy, cv2, fitz, easyocr; print('   OK')"; then
      echo "!! A native import failed (usually OpenCV's system libs on Linux)." >&2
      echo "!! Fix: bash deploy/install-system-deps.sh   then re-run ./run.sh install" >&2
      exit 1
    fi
    echo "Dependencies installed."
    ;;
  start)
    require_pm2; check_env
    if [ "${2:-}" = "--prod" ]; then "${PM2[@]}" start ecosystem.config.js --env production
    else                             "${PM2[@]}" start ecosystem.config.js; fi
    "${PM2[@]}" list
    echo
    echo "Open  http://localhost:3000   (public workspace selection — each bot logs in separately)"
    echo "Default bot admin: admin / changeme123  (set <BOT>_ADMIN_PASSWORD to change; BOT = CHIPS/FG/FG2)"
    ;;
  restart)
    require_pm2; check_env
    if [ "${2:-}" = --gpu ] || managed_gpu_chat; then
      restart_gpu
    else
      "${PM2[@]}" restart ecosystem.config.js --update-env
      "${PM2[@]}" list
    fi
    ;;
  status)  require_pm2; "${PM2[@]}" list ;;
  logs)    require_pm2; "${PM2[@]}" logs selection ;;
  stop)    require_pm2; "${PM2[@]}" delete all || true; "${PM2[@]}" kill || true; echo "Stack stopped." ;;
  *)
    echo "CHiPS-RAG runner (Linux/macOS)"
    echo "  ./run.sh install      install Python (uv) + Node deps (one-time)"
    echo "  ./run.sh start        start the stack (append --prod for production)"
    echo "  ./run.sh status       list processes"
    echo "  ./run.sh logs         tail the gateway log"
    echo "  ./run.sh restart      restart app; restore the chat server on a managed GPU VM"
    echo "  ./run.sh restart --gpu  explicitly start the GPU chat model and app"
    echo "  ./run.sh stop         stop everything"
    ;;
esac
