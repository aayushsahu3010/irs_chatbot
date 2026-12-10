#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG on the GPU VM — the whole job in one command.
#
#      bash deploy/gpu-vm.sh all
#
#  setup -> scrape -> OCR (trial, pass 1, pass 2) -> metadata -> search index -> chat model + app
#
#    metadata  per document: rules from its own text (order no., date, subject,
#              office, years, units, links) + listing rows as a checked hint, then
#              the answer model fills titles / topics / summaries — every number,
#              date and name checked against the text (METADATA_LAYER_PLAN.md 1-3)
#    index     chunks with a context line, table rows under their column names,
#              a doc card per document (core/chunk_builder.py); ends with the
#              retrieval check on the real demo questions (scripts/eval_retrieval.py)
#    serve     answers use the question plan (year / type / topic ranking), the
#              document list for "which / latest documents" questions and table
#              counts for "how many" questions — each can be switched off:
#              QUERY_BOOSTS=0, TABLE_COUNT=0, CHUNKER=hybrid (the old chunker) in .env
#
#  It runs inside a tmux session called "rag" (started for you): detach with
#  Ctrl-b d, come back with `tmux attach -t rag`. Every phase is resumable — if
#  anything stops (reboot, network, a crash), run the SAME command again and it
#  carries on; finished phases are skipped. It stops by itself, with the reason,
#  when something needs you: the GPU is busy, a site is unreachable, or the OCR
#  trial looks wrong.
#
#  One phase at a time:   setup | scrape | ocr | metadata | index | serve
#  Other:                 status        what is done, what is running
#                         check         test every part of the running app (serve
#                                       ends with this): chat model, search + reranker
#                                       + answer per bot, streaming, thinking mode
#                         stop          stop the app and every model server
#                         serve-existing use a model already running on :8000;
#                                       later app restarts preserve that server
#                         sarvam-105    reuse Sarvam-105B on :8000, or load the
#                                       cached AWQ model in the sarvam105 venv,
#                                       then start the chatbot
#                         ocr-8b       load Qwen3-VL-8B on :8000 for chatbot
#                                       answers; unload a different running model
#                                       first, then start the chatbot
#                         ocr-32b      load Qwen3-VL-32B-Instruct-FP8 on :8000 for chatbot
#                                       answers; unload a different running model
#                                       first, then start the chatbot
#                         chat-model <key>  keep the model if already loaded, else
#                                       unload the current one and load the choice
#                                       (qwen | sarvam, deploy/chat-models.conf)
#                         redo <phase> [bot]  forget that a phase finished (for one
#                                       bot, or all), so it runs again
#                         skip <phase>  mark a phase done (e.g. scrape, data copied in)
#                         bot <name>    one bot ahead of the others, as soon as ITS OCR
#                                       is done: pass 2, import, metadata, index, serve
#                                       for that bot only (stop the OCR first; the other
#                                       bots' OCR waits — resume it with: ocr). A later
#                                       `all` skips what is done for it.
#
#  What `serve` runs on the one H100 (80 GB):
#      chat model  Qwen3-32B-FP8 :8000   0.75 of the GPU
#      app         3 bots: bge-m3 search + bge-reranker-v2-m3 on the GPU (~12 GB)
#  No OCR while the bots answer: OCR runs only in the `ocr` phase, with the app and
#  chat model stopped (the admin panel has no upload / re-OCR).
#
#  Optional settings (environment variables):
#      PIPELINES="chips fg fg2"        which bots
#      CHAT_MODEL=Qwen/Qwen3-32B-FP8   answer model, served on :8000. Default: the one
#                                      last chosen with chat-model (or on the chat page),
#                                      else Qwen. The choices and their vLLM flags are in
#                                      deploy/chat-models.conf — Sarvam-30B (Indian
#                                      languages, Hinglish) as RedHatAI's FP8 build with
#                                      --trust-remote-code (its config class; vLLM >= 0.18
#                                      has the model itself).
#      CHAT_GPU_UTIL=0.75              its share of the GPU (the app's search
#                                      models need ~12 GB next to it)
#      RERANK=1                        0 = answer without the reranker
#      QDRANT=server                   the search index as a Qdrant server (index +
#                                      serve start it; ms instead of ~20 s a question
#                                      at GAD's size); local = the embedded store
#      CHAT_MAX_LEN=32768
#      CHAT_VLLM_ARGS=""               extra vLLM flags for the chat model, e.g. the
#                                      ones the old Qwen server was started with
#      TRIAL_DOCS=20                   documents in the OCR trial
#      OCR_PRIMARY_MODEL=…             OCR model (default Qwen/Qwen3-VL-8B-Instruct;
#                                      Qwen/Qwen3-VL-8B-Instruct-FP8 = same model, faster)
#      OCR_MAX_NUM_SEQS=64             pages the OCR server works on at once (match
#                                      OCR_VLM_CONCURRENCY in .env, the client side)
#      OCR_MAX_PAGES=0                 >0: PDFs over N pages wait for a later pass
#      OCR_PIPELINES="fg2 fg"          which bots OCR pass 1 reads, in this order
#                                      (default: PIPELINES)
#      OCR_REREAD=1                    pass 1 also reads again what ANOTHER OCR model
#                                      read, after the unread documents — to move the
#                                      bots to a better model, e.g. together with
#                                      OCR_PRIMARY_MODEL=Qwen/Qwen3-VL-32B-Instruct-FP8
#      OCR_PRIMARY_GPU_UTIL=0.85       the OCR server's share of the GPU (it runs alone)
#      OCR_VLLM_EXTRA_ARGS=""          extra vLLM flags for the OCR server, e.g.
#                                      "--kv-cache-dtype fp8" (more pages in flight, but it
#                                      changes the numbers the model computes: NOT used —
#                                      user rule, no speed-up that may cost accuracy);
#                                      "none" switches a remembered value off
#                                      (OCR_PRIMARY_MODEL, OCR_PIPELINES, OCR_REREAD and
#                                      these two are remembered: a later plain `ocr` /
#                                      `all` resumes with them)
#      FORCE=1                         go past a failed check (busy GPU, bad trial…)
# ============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

read -r -a PIPES <<< "${PIPELINES:-chips fg fg2}"
PIPES_CSV="$(IFS=,; echo "${PIPES[*]}")"
# Every bot there is. A phase is marked done as a whole only when it is done for
# all of them (each bot also has its own marker: `bot <name>` runs one bot ahead).
ALL_BOTS=(chips fg fg2)
CHAT_MODEL="${CHAT_MODEL:-}"            # empty: the one chosen with chat-model, else Qwen (below)
CHAT_GPU_UTIL="${CHAT_GPU_UTIL:-0.75}"
RERANK="${RERANK:-1}"
CHAT_MAX_LEN="${CHAT_MAX_LEN:-32768}"
CHAT_VLLM_ARGS="${CHAT_VLLM_ARGS:-}"
TRIAL_DOCS="${TRIAL_DOCS:-20}"
FORCE="${FORCE:-0}"
SESSION="rag"

STATE_DIR="$REPO_ROOT/.storage/state/gpu-vm"
LOG_DIR="$REPO_ROOT/logs/gpu-vm"
PY="$REPO_ROOT/.venv/bin/python"

# The answer model: CHAT_MODEL when given, else the one last chosen with chat-model
# (an admin's choice on the chat page), else Qwen3-32B. Its vLLM flags come with it
# from deploy/chat-models.conf unless CHAT_VLLM_ARGS is given.
CHAT_MODELS_CONF="$REPO_ROOT/deploy/chat-models.conf"
chat_model_line() {  # chat_model_line <key> -> "key|label|model|flags", trimmed; status 1 if unknown
  awk -F'|' -v k="$1" '!/^[[:space:]]*#/ && NF >= 3 {
      for (i = 1; i <= NF; i++) gsub(/^[[:space:]]+|[[:space:]]+$/, "", $i)
      if ($1 == k) { print $1 "|" $2 "|" $3 "|" $4; found = 1; exit } }
    END { exit !found }' "$CHAT_MODELS_CONF" 2>/dev/null
}
chat_model_keys() { awk -F'|' '!/^[[:space:]]*#/ && NF >= 3 { gsub(/[[:space:]]/, "", $1); printf "%s ", $1 }' "$CHAT_MODELS_CONF" 2>/dev/null; }
if [ -z "$CHAT_MODEL" ]; then
  if _line="$(chat_model_line "$(cat "$STATE_DIR/chat-choice" 2>/dev/null)")"; then
    IFS='|' read -r _ _ CHAT_MODEL _flags <<< "$_line"
    CHAT_VLLM_ARGS="${CHAT_VLLM_ARGS:-$_flags}"
  fi
  CHAT_MODEL="${CHAT_MODEL:-Qwen/Qwen3-32B-FP8}"
fi

# Pages-per-PDF and documents from the last full crawl (2026-09-04), to notice a
# crawl that came back short.
declare -A BASELINE_PDFS=([chips]=59 [fg]=13944 [fg2]=5045)

if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; O=$'\e[0m'; else B= G= Y= R= O=; fi
say()  { printf '%s\n' "$*"; }
head1(){ printf '\n%s━━ %s ━━%s\n' "$B" "$*" "$O"; }
ok()   { printf '%s✓%s %s\n' "$G" "$O" "$*"; }
warn() { printf '%s!%s %s\n' "$Y" "$O" "$*"; }
die()  { printf '%s✗ %s%s\n' "$R" "$*" "$O" >&2; exit 1; }

mkdir -p "$LOG_DIR"

# ── small helpers ────────────────────────────────────────────────────────────
phase_done() { [ -f "$STATE_DIR/$1.done" ]; }
mark_done()  { mkdir -p "$STATE_DIR"; date -u +%FT%TZ > "$STATE_DIR/$1.done"; }
bots_todo() {  # bots_todo <phase> -> the bots in PIPES without a <phase>-<bot> marker
  local p; for p in "${PIPES[@]}"; do phase_done "$1-$p" || printf '%s ' "$p"; done
}
mark_if_all_bots() {  # mark <phase> done once every bot has its <phase>-<bot> marker
  local p; for p in "${ALL_BOTS[@]}"; do phase_done "$1-$p" || return 0; done
  mark_done "$1"
}

run_logged() {  # run_logged <log-name> cmd...   (shown live, kept in logs/gpu-vm/)
  local log="$LOG_DIR/$1.log"; shift
  printf '\n$ %s\n' "$*" >> "$log"
  # 9>&-: children must not inherit the run lock (a daemon such as pm2 would hold
  # it forever and every later run would think another one is active).
  # PYTHONUNBUFFERED: into a pipe, Python holds its output back in 8 KB blocks —
  # the OCR screen then showed nothing for half an hour while it worked.
  PYTHONUNBUFFERED=1 "$@" 9>&- 2>&1 | tee -a "$log"
  return "${PIPESTATUS[0]}"
}

get_env() { [ -f .env ] && sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env | tail -1 | tr -d '\r"'; }
set_env() {  # set_env KEY VALUE — replace the active KEY= line, else append
  touch .env
  if grep -qE "^[[:space:]]*$1[[:space:]]*=" .env; then
    awk -v k="$1" -v v="$2" '$0 ~ "^[[:space:]]*" k "[[:space:]]*=" {print k "=" v; next} {print}' \
      .env > .env.tmp && mv .env.tmp .env
  else
    printf '%s=%s\n' "$1" "$2" >> .env
  fi
}
random_str() { tr -dc "$1" < /dev/urandom 2>/dev/null | head -c "$2"; }

py() { if [ -x "$PY" ]; then "$PY" "$@"; else uv run python "$@"; fi; }

enable_storage() {  # model weights, caches, vLLM venv inside the clone
  mkdir -p "$REPO_ROOT/.storage"
  # shellcheck source=deploy/storage-env.sh
  source "$REPO_ROOT/deploy/storage-env.sh"
  local line="source $REPO_ROOT/deploy/storage-env.sh"
  grep -qxF "$line" ~/.bashrc 2>/dev/null || echo "$line" >> ~/.bashrc
}

cuda_torch() { [ -x "$PY" ] && "$PY" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)" 2>/dev/null; }

gpu_used_gb() { nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null | head -1 | awk '{printf "%d", $1/1024}'; }
free_disk_gb() { df -Pk "$REPO_ROOT" | awk 'NR==2 {printf "%d", $4/1048576}'; }

# ── model servers (vLLM), started in the background with their own log ───────
port_up() { curl -sf -m 5 "http://127.0.0.1:$1/v1/models" >/dev/null 2>&1; }

start_server() {  # start_server <name> <port> <timeout-min> cmd...
  local name="$1" port="$2" tmo="$3"; shift 3
  if port_up "$port"; then ok "$name already up on :$port"; return 0; fi
  local log="$LOG_DIR/$name.log" pid waited=0
  say "starting $name on :$port  (log: logs/gpu-vm/$name.log)"
  mkdir -p "$STATE_DIR"
  setsid "$@" 9>&- >> "$log" 2>&1 < /dev/null &      # own process group; no run lock
  pid=$!
  echo "$pid" > "$STATE_DIR/$name.pid"
  until port_up "$port"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      warn "$name stopped while starting — last lines of its log:"; tail -25 "$log"; return 1
    fi
    sleep 10; waited=$((waited + 10))
    (( waited % 300 == 0 )) && say "   …$name still starting ($((waited / 60)) min — the first start downloads its weights)"
    if (( waited > tmo * 60 )); then warn "$name not up after $tmo min"; tail -25 "$log"; return 1; fi
  done
  ok "$name up on :$port"
}

stop_server() {  # stop_server <name> <port>
  local pidf="$STATE_DIR/$1.pid" pid i
  if [ -f "$pidf" ]; then
    pid="$(cat "$pidf")"
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    for i in $(seq 1 90); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -KILL -- "-$pid" 2>/dev/null || true
    rm -f "$pidf"
  fi
  pkill -f "vllm serve .*--port $2( |$)" 2>/dev/null || true
  for i in $(seq 1 60); do port_up "$2" || break; sleep 1; done
}

ocr_server() {  # ocr_server primary|fallback <gpu-share>
  local name="ocr-$1" port; [ "$1" = primary ] && port=8001 || port=8002
  # what the server runs with: a different share, model or batch size -> restart
  local want="$2"
  [ "$1" = primary ] && want="$(echo "$2 ${OCR_PRIMARY_MODEL:-} ${OCR_MAX_NUM_SEQS:-} ${OCR_VLLM_EXTRA_ARGS:-}" | xargs)"
  if port_up "$port" && [ "$(cat "$STATE_DIR/$name.util" 2>/dev/null)" != "$want" ]; then
    stop_server "$name" "$port"
  fi
  if [ "$1" = primary ]; then
    start_server "$name" "$port" 120 env OCR_PRIMARY_GPU_UTIL="$2" bash deploy/ocr-server.sh primary || return 1
  else
    start_server "$name" "$port" 120 env OCR_FALLBACK_GPU_UTIL="$2" bash deploy/ocr-server.sh fallback || return 1
  fi
  echo "$want" > "$STATE_DIR/$name.util"
}

stop_ocr_servers() { stop_server ocr-primary 8001; stop_server ocr-fallback 8002; }

# ── the search index: a Qdrant SERVER ────────────────────────────────────────
# Embedded ("local") Qdrant filters in Python over every chunk. Measured at GAD's
# size (85,000 chunks): 14 s to fetch an answer's neighbouring chunks, 1-2 s per
# exact-word term, ~20 s per question before the answer model even starts — and
# Finance is ~3x bigger. The server does the same work with indexes in milliseconds.
# One server holds every bot (collections are named per bot in server mode,
# core/qdrant_store.py); it needs no GPU. QDRANT=local keeps the embedded store.
QDRANT_VERSION="${QDRANT_VERSION:-v1.17.0}"       # match the pinned qdrant-client
qdrant_up() { curl -sf -m 5 "http://127.0.0.1:6333/healthz" >/dev/null 2>&1; }

search_store() {  # start the Qdrant server (once) and point .env at it
  if [ "${QDRANT:-server}" = local ]; then set_env QDRANT_MODE local; return 0; fi
  if ! qdrant_up; then
    local dir="$REPO_ROOT/.storage/qdrant" bin data i
    bin="$dir/bin/qdrant"
    if [ ! -x "$bin" ]; then
      say "downloading the Qdrant server $QDRANT_VERSION (the search index; one file, no GPU)…"
      mkdir -p "$dir/bin"
      curl -fsSL "https://github.com/qdrant/qdrant/releases/download/$QDRANT_VERSION/qdrant-x86_64-unknown-linux-musl.tar.gz" \
        | tar xz -C "$dir/bin" || die "could not download Qdrant $QDRANT_VERSION — check the network, or run with QDRANT=local"
      chmod +x "$bin"
    fi
    data="$(get_env RAG_DATA_ROOT)"; data="${data:-$REPO_ROOT/data}"; data="${data/#\~/$HOME}"
    mkdir -p "$data/qdrant" "$STATE_DIR"
    say "starting the Qdrant server on 127.0.0.1:6333  (storage: $data/qdrant, log: logs/gpu-vm/qdrant.log)"
    ( cd "$dir" && setsid env QDRANT__SERVICE__HOST=127.0.0.1 QDRANT__SERVICE__HTTP_PORT=6333 \
        QDRANT__SERVICE__GRPC_PORT=6334 QDRANT__STORAGE__STORAGE_PATH="$data/qdrant" \
        QDRANT__STORAGE__SNAPSHOTS_PATH="$data/qdrant-snapshots" QDRANT__TELEMETRY_DISABLED=true \
        QDRANT__SERVICE__MAX_REQUEST_SIZE_MB=256 \
        "$bin" 9>&- >> "$LOG_DIR/qdrant.log" 2>&1 < /dev/null &
      echo $! > "$STATE_DIR/qdrant.pid" )
    for i in $(seq 1 90); do qdrant_up && break; sleep 2; done
    qdrant_up || { tail -20 "$LOG_DIR/qdrant.log"; die "the Qdrant server did not start — see logs/gpu-vm/qdrant.log (or run with QDRANT=local)"; }
    ok "Qdrant server up on :6333"
  fi
  set_env QDRANT_MODE remote
  set_env QDRANT_HOST 127.0.0.1
  set_env QDRANT_PORT 6333
}

stop_qdrant() {
  local pidf="$STATE_DIR/qdrant.pid" pid i
  [ -f "$pidf" ] || return 0
  pid="$(cat "$pidf")"
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  for i in $(seq 1 30); do qdrant_up || break; sleep 1; done
  rm -f "$pidf"
}

require_free_gpu() {  # nothing else may hold the GPU when a phase needs it
  local used; used="$(gpu_used_gb)"
  [ -n "$used" ] || die "nvidia-smi is not answering — is the NVIDIA driver installed?"
  if (( used > 6 )); then
    warn "the GPU already has ${used} GB in use (the old chat model?):"
    nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>/dev/null | sed 's/^/     /'
    [ "$FORCE" = 1 ] || die "stop it first, then run this again (or FORCE=1 to try anyway)"
  fi
}

# ── tmux / single run ────────────────────────────────────────────────────────
in_tmux() {  # long phases run inside the "rag" tmux session (re-exec once)
  if [ -z "${TMUX:-}" ] && [ -z "${GPU_VM_NO_TMUX:-}" ] && command -v tmux >/dev/null; then
    if tmux has-session -t "$SESSION" 2>/dev/null; then
      mkdir -p "$STATE_DIR"
      if ( flock -n 9 ) 9> "$STATE_DIR/run.lock"; then
        tmux kill-session -t "$SESSION"     # an earlier run that already finished
      else
        say "A run is already active — attaching to it."; sleep 1
        exec tmux attach -t "$SESSION"
      fi
    fi
    say "Running inside tmux session '$SESSION' — detach: Ctrl-b d   back: tmux attach -t $SESSION"
    sleep 2
    # Settings given on the command line (PIPELINES=… FORCE=1 …) are passed on
    # explicitly: a session started by an already-running tmux server gets the
    # SERVER's environment, not this shell's, and would silently drop them.
    local v pass=""
    for v in PIPELINES CHAT_MODEL CHAT_GPU_UTIL CHAT_MAX_LEN CHAT_VLLM_ARGS RERANK QDRANT TRIAL_DOCS FORCE \
             OCR_MAX_PAGES OCR_PRIMARY_MODEL OCR_PRIMARY_GPU_UTIL OCR_MAX_NUM_SEQS OCR_VLLM_EXTRA_ARGS \
             OCR_PIPELINES OCR_REREAD OCR_FALLBACK_MODEL; do
      [ -n "${!v:-}" ] && pass+=" $v=$(printf '%q' "${!v}")"
    done
    exec tmux new-session -s "$SESSION" \
      "env$pass bash '$REPO_ROOT/deploy/gpu-vm.sh' $*; echo; echo '[finished — press Enter to close]'; read -r"
  fi
}

lock_run() {
  mkdir -p "$STATE_DIR"
  if ! ( : >> "$STATE_DIR/run.lock" ) 2>/dev/null; then
    die "cannot write $STATE_DIR/run.lock — it may be owned by root from an earlier sudo run; fix with: sudo chown $(id -un):$(id -gn) '$STATE_DIR/run.lock'"
  fi
  exec 9> "$STATE_DIR/run.lock"
  flock -n 9 || die "another run is active — check with: tmux attach -t $SESSION (or deploy/gpu-vm.sh status)"
}

# ══ phases ═══════════════════════════════════════════════════════════════════
phase_setup() {
  head1 "SETUP"
  # system tools (sudo asks for your password once if needed)
  local missing=() t node_ok=0 major
  for t in git curl tmux; do command -v "$t" >/dev/null || missing+=("$t"); done
  if command -v node >/dev/null; then
    major="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
    (( major >= 18 )) && node_ok=1
  fi
  if (( ${#missing[@]} )) || (( ! node_ok )); then
    say "installing: ${missing[*]} $( (( node_ok )) || echo nodejs-20 )   (sudo)"
    if command -v dnf >/dev/null; then
      (( ${#missing[@]} )) && { sudo dnf install -y "${missing[@]}" || die "dnf install failed"; }
      (( node_ok )) || { curl -fsSL https://rpm.nodesource.com/setup_20.x | sudo bash - && sudo dnf install -y nodejs; } \
        || die "Node.js install failed"
    elif command -v apt-get >/dev/null; then
      sudo apt-get update -y
      (( ${#missing[@]} )) && { sudo apt-get install -y "${missing[@]}" || die "apt-get install failed"; }
      (( node_ok )) || { curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash - && sudo apt-get install -y nodejs; } \
        || die "Node.js install failed"
    else
      die "install git, curl, tmux and Node.js 20 yourself, then run this again"
    fi
  fi
  if ! command -v uv >/dev/null; then
    say "installing uv"
    curl -LsSf https://astral.sh/uv/install.sh | sh || die "uv install failed"
    export PATH="$HOME/.local/bin:$PATH"
  fi
  command -v pm2 >/dev/null || npm install -g pm2 >/dev/null 2>&1 || sudo npm install -g pm2 \
    || die "could not install pm2"

  command -v nvidia-smi >/dev/null || die "nvidia-smi not found — install the NVIDIA driver first"
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | sed 's/^/GPU: /'
  local disk; disk="$(free_disk_gb)"
  say "free disk where the repo lives: ${disk} GB"
  (( disk >= 120 )) || { warn "about 120-150 GB is needed (models ~60 GB, data, venvs)"; [ "$FORCE" = 1 ] || die "free more space (or FORCE=1)"; }

  enable_storage
  ok "model weights, caches and venvs go to $RAG_STORAGE"

  # .env: data inside the clone, GPU OCR, secrets generated where still placeholders
  [ -f .env ] || cp .env.example .env
  sed -i 's|^[[:space:]]*RAG_DATA_ROOT=|# RAG_DATA_ROOT=|' .env
  set_env STAGE2_ENGINE vlm
  set_env OCR_VLM_URL http://127.0.0.1:8001/v1
  local v b new_pw=()
  v="$(get_env JWT_SECRET)"
  if [ -z "$v" ] || [[ "$v" == change-me* ]]; then set_env JWT_SECRET "$(random_str 'a-f0-9' 64)"; fi
  for b in CHIPS FG FG2; do
    v="$(get_env "${b}_ADMIN_PASSWORD")"
    if [ -z "$v" ] || [[ "$v" == change-me* ]]; then
      v="$(random_str 'A-Za-z0-9' 16)"; set_env "${b}_ADMIN_PASSWORD" "$v"; new_pw+=("$b admin password: $v")
    fi
  done
  ok ".env ready"
  (( ${#new_pw[@]} )) && { say "${B}Generated admin passwords (also saved in .env):${O}"; printf '   %s\n' "${new_pw[@]}"; }

  run_logged setup ./run.sh install || die "./run.sh install failed — see logs/gpu-vm/setup.log"
  if [ -x "$VLLM_VENV/bin/vllm" ]; then ok "vLLM already installed"
  else run_logged setup bash deploy/ocr-server.sh install || die "vLLM install failed — see logs/gpu-vm/setup.log"; fi
  mark_done setup
}

scrape_report() {  # verdict per pipeline: documents vs last crawl, failures, gaps
  BASES="chips=${BASELINE_PDFS[chips]} fg=${BASELINE_PDFS[fg]} fg2=${BASELINE_PDFS[fg2]}" \
  py - "${PIPES[@]}" <<'PY'
import json, os, sys, collections
base = dict(kv.split("=") for kv in os.environ["BASES"].split())
live = {"fetched_new", "fetched_changed", "not_modified"}
short = 0
for p in sys.argv[1:]:
    m = f"data/scrapped_data/{p}/manifest.jsonl"
    if not os.path.exists(m):
        print(f"  {p:6s} no corpus yet"); short += 1; continue
    latest = {}
    for line in open(m, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        latest[r.get("normalized_url") or r.get("url")] = r
    out = collections.Counter(r.get("outcome") for r in latest.values())
    pdfs = sum(1 for r in latest.values() if r.get("outcome") in live
               and str(r.get("raw_path", "")).lower().endswith(".pdf"))
    caps = sum(1 for r in latest.values() if r.get("outcome") == "skipped_pagination"
               and "cap reached" in (r.get("reason") or ""))
    b = int(base.get(p, 0))
    flag = "" if not b or pdfs >= 0.9 * b else f"   <-- fewer than last crawl ({b})"
    short += bool(flag) + bool(out.get("deferred")) + bool(caps)
    print(f"  {p:6s} PDFs {pdfs:6d}  pages/files stored {sum(out[o] for o in live):6d}  "
          f"failed {out.get('failed', 0):4d}  deferred {out.get('deferred', 0)}  "
          f"pager caps {caps}{flag}")
sys.exit(1 if short else 0)
PY
}

phase_scrape() {
  head1 "SCRAPE — every page and document of the three sites, no limits"
  local p code bad=0
  declare -A SITE=([chips]=https://www.chips.gov.in/en [fg]=https://finance.cg.gov.in/ [fg2]=https://gad.cg.gov.in/)
  for p in "${PIPES[@]}"; do
    code="$(curl -skL -o /dev/null -m 30 -w '%{http_code}' "${SITE[$p]}")"
    if [[ "$code" =~ ^[23] ]]; then ok "$p reachable (${SITE[$p]})"
    else warn "$p NOT reachable from this VM (${SITE[$p]} -> HTTP $code)"; bad=1; fi
  done
  if (( bad )) && [ "$FORCE" != 1 ]; then
    die "this VM cannot reach every site. Fix its network access, or scrape on a machine that can,
   copy data/scrapped_data/ into this folder, then run:
     bash deploy/gpu-vm.sh skip scrape && bash deploy/gpu-vm.sh all"
  fi
  run_logged scrape bash deploy/ingest-all.sh scrape --yes --no-restart --resume --pipelines "$PIPES_CSV" \
    || die "scrape stopped — run the same command again to continue (log: logs/gpu-vm/scrape.log)"
  say ""; say "${B}Scrape check${O}"
  if scrape_report; then ok "every site fully crawled"
  else
    warn "see above; details: cd Scraper && CG_CORPUS=../data/scrapped_data/<bot> uv run python inspect_corpus.py gaps"
    [ "$FORCE" = 1 ] || die "check the flagged sites (or FORCE=1 to continue with what was scraped)"
  fi
  mark_done scrape
}

trial_verdict() {  # 0 = trial looks healthy
  TRIAL_LOG="$LOG_DIR/ocr-trial.log" py - "${PIPES[@]}" <<'PY'
import json, os, re, sys, random
rep = "data/fg2/ocr_quality.jsonl"
rows = [json.loads(l) for l in open(rep, encoding="utf-8")] if os.path.exists(rep) else []
if not rows:
    print("  no documents were OCR'd in the trial"); sys.exit(1)
docs = len(rows)
failed = sum(r["status"] == "failed" for r in rows)
pages = sum(r.get("pages", 0) for r in rows)
rej = sum(r.get("rejected", 0) for r in rows)
log = open(os.environ["TRIAL_LOG"], encoding="utf-8", errors="replace").read()
m = re.findall(r"\(([\d.]+) pages/s\)", log)
pps = float(m[-1]) if m else 0.0
# rough total pages: sample PDF page counts per corpus
total = 0
try:
    import fitz
    for p in sys.argv[1:]:
        pdfs = [os.path.join(d, f) for d, _, fs in os.walk(f"data/scrapped_data/{p}/raw")
                for f in fs if f.lower().endswith(".pdf")]
        sample = random.sample(pdfs, min(300, len(pdfs)))
        counts = []
        for f in sample:
            try:
                with fitz.open(f) as d:
                    counts.append(d.page_count)
            except Exception:
                pass
        if counts:
            total += sum(counts) / len(counts) * len(pdfs)
except Exception:
    pass
print(f"  trial: {docs} documents, {pages} pages, {failed} failed, {rej} pages dropped "
      f"({rej / max(pages, 1):.0%}), speed {pps:.2f} pages/s")
if total and pps:
    h = total / pps / 3600
    eta = f"~{h:.0f} h" if h >= 1 else f"~{h * 60:.0f} min"
    print(f"  estimate for everything: ~{int(total):,} pages -> {eta} for pass 1")
bad = failed / docs > 0.30 or rej / max(pages, 1) > 0.25 or (0 < pps < 0.2)
sys.exit(1 if bad else 0)
PY
}

count_flagged() {  # documents pass 2 has work for: partial/failed, or a dropped/doubtful page
  py - "${PIPES[@]}" <<'PY'
import glob, json, os, sys
n = 0
for p in sys.argv[1:]:
    latest = {}
    f = f"data/{p}/ocr_quality.jsonl"
    if os.path.exists(f):
        for line in open(f, encoding="utf-8"):
            try:
                r = json.loads(line); latest[r["uhash"]] = r["status"]
            except Exception:
                continue
    flagged = {h for h, s in latest.items() if s in ("partial", "failed")}
    # a page cut short by a loop was "ok" before 2026-10-10, and a page read from a
    # turned image (turning was removed 2026-10-11) is read again: the sidecar tells
    for side in glob.glob(f"data/{p}/stage2/*/*.pdf_confidence.json"):
        try:
            d = json.load(open(side, encoding="utf-8"))
        except Exception:
            continue
        if d.get("engine") == "vlm" and any(pg.get("status") in ("reject", "suspect")
                                            or any(a.get("rotation") for a in pg.get("attempts") or [])
                                            for pg in d.get("pages", [])):
            flagged.add(os.path.basename(os.path.dirname(side)))
    n += len(flagged)
print(n)
PY
}

remember_ocr_settings() {
  # OCR settings given once are remembered: a plain `bash deploy/gpu-vm.sh ocr` / `all`
  # (after a reboot, a crash, a Ctrl-C) resumes with the same model, bot order and
  # re-read choice instead of silently going back to the defaults.
  local f="$STATE_DIR/ocr-settings" v used=""
  mkdir -p "$STATE_DIR"
  for v in OCR_PRIMARY_MODEL OCR_PIPELINES OCR_REREAD OCR_VLLM_EXTRA_ARGS OCR_PRIMARY_GPU_UTIL; do
    if [ -n "${!v:-}" ]; then
      { grep -v "^$v=" "$f" 2>/dev/null; printf '%s=%q\n' "$v" "${!v}"; } > "$f.tmp" && mv "$f.tmp" "$f"
    elif [ -f "$f" ] && grep -q "^$v=" "$f"; then
      eval "export $(grep "^$v=" "$f" | tail -1)"
      used+=" $v=${!v}"
    fi
  done
  [ -n "$used" ] && say "OCR settings from the last run:$used  (give them again to change)"
  # An empty value never reaches the tmux session, so "none" is how a remembered
  # flag is switched off: OCR_VLLM_EXTRA_ARGS=none
  [ "${OCR_VLLM_EXTRA_ARGS:-}" = none ] && export OCR_VLLM_EXTRA_ARGS=""
  return 0
}

phase_ocr() {
  head1 "OCR on the GPU"
  # This workflow uses the page-image VLM client, including the import preflight.
  export STAGE2_ENGINE=vlm
  remember_ocr_settings
  port_up 8000 && { say "stopping the chat model (OCR needs the GPU)"; stop_server chat 8000; }
  # The app's search models hold ~12 GB of the GPU (e.g. after testing a bot with
  # `bot <name>`): stop it BEFORE checking that the GPU is free.
  if ./run.sh status 2>/dev/null | grep -qi "online"; then say "stopping the app (OCR needs the GPU)"; fi
  ./run.sh stop >/dev/null 2>&1 && sleep 3 || true
  port_up 8001 || port_up 8002 || require_free_gpu
  ./run.sh stop >/dev/null 2>&1 || true

  if ! phase_done ocr-trial; then
    say "${B}Trial: $TRIAL_DOCS GAD documents${O}"
    ocr_server primary "${OCR_PRIMARY_GPU_UTIL:-0.85}" || die "OCR server did not start — see logs/gpu-vm/ocr-primary.log"
    run_logged ocr-trial env PIPELINE=fg2 uv run python core/01_preprocessing/ocr_scanned.py --engine vlm \
      --corpus data/scrapped_data/fg2 --limit "$TRIAL_DOCS" || die "trial OCR failed — see logs/gpu-vm/ocr-trial.log"
    run_logged ocr-trial uv run python scripts/calibrate_text_gate.py --pipelines fg2 \
      --dump logs/gpu-vm/trial_pages.md > /dev/null || true
    if trial_verdict; then ok "trial looks healthy"
    else
      warn "the trial does not look right. Look at: logs/gpu-vm/trial_pages.md,"
      warn "data/fg2/ocr_quality.jsonl and a few data/fg2/stage2/<hash>/structured.md"
      [ "$FORCE" = 1 ] || die "stopped before the long run. Continue anyway: FORCE=1 bash deploy/gpu-vm.sh all"
    fi
    mark_done ocr-trial
  fi

  if ! phase_done ocr-pass1; then
    local p reread=""
    read -r -a ocr_pipes <<< "${OCR_PIPELINES:-${PIPES[*]}}"
    [ "${OCR_REREAD:-0}" = 1 ] && reread="--reread-other-model"
    say "${B}Pass 1: every scanned PDF — ${ocr_pipes[*]}, with ${OCR_PRIMARY_MODEL:-Qwen/Qwen3-VL-8B-Instruct}${reread:+, re-reading what another model read}${O}"
    ocr_server primary "${OCR_PRIMARY_GPU_UTIL:-0.85}" || die "OCR server did not start — see logs/gpu-vm/ocr-primary.log"
    # OCR_MAX_PAGES=N leaves PDFs over N pages for later (listed in
    # data/<bot>/skipped_large_pdfs.jsonl); OCR them with OCR_MAX_PAGES=0 and
    # `redo ocr-pass1`, then `redo metadata` + `redo index`. Default: everything now.
    # Resumable: a document with text is skipped (with OCR_REREAD=1: unless another
    # model read it — those come after the unread ones).
    for p in "${ocr_pipes[@]}"; do
      [ -f "data/scrapped_data/$p/manifest.jsonl" ] || { warn "$p: no corpus — skipped"; continue; }
      run_logged ocr-pass1 env PIPELINE="$p" uv run python core/01_preprocessing/ocr_scanned.py --engine vlm \
        --corpus "data/scrapped_data/$p" --max-pages "${OCR_MAX_PAGES:-0}" $reread \
        || die "pass 1 stopped on $p — run the same command again to continue (log: logs/gpu-vm/ocr-pass1.log)"
    done
    run_logged ocr-pass1 bash deploy/ingest-all.sh import --yes --no-restart --pipelines "$PIPES_CSV" \
      || die "import failed — see logs/gpu-vm/ocr-pass1.log"
    mark_done ocr-pass1
  fi

  phase_done ocr-pass2 || ocr_pass2
  stop_ocr_servers
  ok "OCR finished; quality reports: data/<bot>/ocr_quality.jsonl"
  mark_done ocr
}

ocr_pass2() {  # pass 2 for the bots in PIPES that have not had it (ocr-pass2-<bot> markers)
  export STAGE2_ENGINE=vlm
  local -a todo; read -r -a todo <<< "$(bots_todo ocr-pass2)"
  if [ ${#todo[@]} = 0 ]; then mark_if_all_bots ocr-pass2; return 0; fi
  local -a PIPES=("${todo[@]}")                       # count_flagged reads PIPES
  local PIPES_CSV; PIPES_CSV="$(IFS=,; echo "${todo[*]}")"
  local n p fb="" big="${OCR_FALLBACK_MODEL:-Qwen/Qwen3-VL-32B-Instruct-FP8}"; n="$(count_flagged)"
  if [ "${n:-0}" = 0 ]; then
    ok "pass 2 not needed for ${todo[*]} — no dropped or doubtful pages"
  elif [ "${OCR_PRIMARY_MODEL:-}" = "$big" ]; then
    # The OCR model already IS the bigger model: no second server (it would not
    # fit next to itself); the second look is the same model at 300 dpi.
    say "${B}Pass 2 (${todo[*]}): $n documents with dropped/doubtful pages, a second look by $big at 300 dpi${O}"
    ocr_server primary "${OCR_PRIMARY_GPU_UTIL:-0.85}" || die "OCR primary did not start"
  else
    say "${B}Pass 2 (${todo[*]}): $n documents with dropped/doubtful pages, re-read with the bigger model${O}"
    stop_server ocr-primary 8001
    ocr_server primary 0.35 || die "OCR primary did not start"
    ocr_server fallback 0.55 || die "OCR fallback did not start — see logs/gpu-vm/ocr-fallback.log"
    fb="OCR_VLM_FALLBACK_URL=http://127.0.0.1:8002/v1"
  fi
  for p in "${todo[@]}"; do
    if [ "${n:-0}" != 0 ]; then
      # shellcheck disable=SC2086
      run_logged ocr-pass2 env $fb PIPELINE="$p" \
        uv run python core/01_preprocessing/ocr_scanned.py --engine vlm --corpus "data/scrapped_data/$p" --retry-flagged \
        || die "pass 2 stopped on $p — run the same command again to continue"
    fi
    run_logged ocr-pass2 bash deploy/ingest-all.sh import --yes --no-restart --pipelines "$p" \
      || die "import of $p failed — see logs/gpu-vm/ocr-pass2.log"
    mark_done "ocr-pass2-$p"
  done
  mark_if_all_bots ocr-pass2
}

phase_metadata() {
  head1 "DOCUMENT METADATA (rules, then the model)"
  local -a todo; read -r -a todo <<< "$(bots_todo metadata)"
  if [ ${#todo[@]} = 0 ]; then ok "metadata already done for: ${PIPES[*]}"; mark_if_all_bots metadata; return 0; fi
  # 1. What each listing page says about its documents (order no., date, subject):
  #    listing pages only, with their pagers — no document is downloaded. A crawl
  #    made with this code records the rows itself; this also fills them in for a
  #    crawl made before it did, and refreshes them.
  local p cp
  for p in "${todo[@]}"; do
    cp="$REPO_ROOT/data/scrapped_data/$p"
    [ -f "$cp/manifest.jsonl" ] || { warn "$p: no scraped corpus at $cp — skipped"; continue; }
    run_logged metadata env -u UV_NO_SYNC CG_CORPUS="$cp" bash -c \
      "cd '$REPO_ROOT/Scraper' && uv run python run.py --listing-rows --source '$(src_id "$p")'" \
      || warn "$p: listing rows not refreshed — metadata uses the saved listing pages instead"
  done
  # 2. One record per document from its own text (order no., dates, subject, office,
  #    central/state, years, units, links), the listing row kept as a checked hint.
  for p in "${todo[@]}"; do
    run_logged metadata env PIPELINE="$p" "$PY" core/01_preprocessing/doc_metadata.py --report \
      || die "metadata for $p stopped — see logs/gpu-vm/metadata.log"
  done
  # 3. The model pass (core/02_optimization/doc_model_meta.py) on the answer model: clean Hindi +
  #    English titles where the rules found none, topics, a short summary, people —
  #    every number, date and name checked against the document's text. Resumable:
  #    a re-run only reads new or changed documents.
  stop_ocr_servers
  ./run.sh stop >/dev/null 2>&1 || true
  start_chat || die "chat model did not start — see logs/gpu-vm/chat.log"
  for p in "${todo[@]}"; do
    run_logged metadata env PIPELINE="$p" LLM_PROVIDER=gpu LLM_BASE_URL=http://127.0.0.1:8000/v1 \
      "$PY" core/02_optimization/doc_model_meta.py \
      || die "model metadata for $p stopped — run the same command again to continue (log: logs/gpu-vm/metadata.log)"
    run_logged metadata env PIPELINE="$p" "$PY" core/01_preprocessing/doc_metadata.py --report >/dev/null \
      || warn "$p: metadata report not refreshed"
    mark_done "metadata-$p"
  done
  ok "metadata (${todo[*]}): data/<bot>/doc_metadata.json — coverage + a review sample in data/<bot>/doc_metadata_report.md"
  mark_if_all_bots metadata
}

src_id() { case "$1" in chips) echo chips ;; fg) echo finance_cg ;; fg2) echo gad ;; esac; }

# A bot whose OCR the bigger model re-did (OCR_REREAD=1, in OCR_PIPELINES — GAD,
# Finance) is indexed from THAT model's text only: whatever another model read (the
# 8B before the re-read, a re-read that kept its earlier text) stays out of search.
# Written to .env as INDEX_OCR_MODEL_<BOT>, which the bulk indexer AND the admin
# panel's verify path read (core/ocr_source.py). Never removed: a later OCR run on
# another bot does not reopen this one to the 8B.
set_index_ocr_models() {
  remember_ocr_settings >/dev/null
  local b
  for b in "${ALL_BOTS[@]}"; do
    if [ "${OCR_REREAD:-0}" = 1 ] && [ -n "${OCR_PRIMARY_MODEL:-}" ] && [[ " ${OCR_PIPELINES:-} " == *" $b "* ]]; then
      set_env "INDEX_OCR_MODEL_${b^^}" "$OCR_PRIMARY_MODEL"
    fi
  done
}

phase_index() {
  head1 "SEARCH INDEX (bge-m3 on the GPU)"
  local -a todo; read -r -a todo <<< "$(bots_todo index)"
  if [ ${#todo[@]} = 0 ]; then ok "index already built for: ${PIPES[*]}"; mark_if_all_bots index; return 0; fi
  stop_ocr_servers
  port_up 8000 && stop_server chat 8000
  ./run.sh stop >/dev/null 2>&1 || true          # the app holds the index lock
  if ! cuda_torch; then
    run_logged index ./scripts/install-cuda-torch.sh || die "CUDA torch install failed — see logs/gpu-vm/index.log"
  fi
  cuda_torch || die "torch still cannot see the GPU — see logs/gpu-vm/index.log"
  # Run with the venv's python directly: a `uv run` would re-sync the lockfile's
  # CPU torch over the CUDA build. (UV_NO_SYNC is NOT used for this — set globally
  # it also stops the Scraper's own uv project from installing its packages.)
  set_index_ocr_models          # the indexer reads INDEX_OCR_MODEL_<BOT> from .env
  search_store                  # the Qdrant server the index is built in
  local p
  for p in "${todo[@]}"; do
    # Web pages' text from their stored HTML with the current extraction (tables as
    # rows); cheap, and a no-op when nothing changed.
    run_logged index "$PY" scripts/refresh_web_text.py --bot "$p" \
      || warn "$p: web pages not re-extracted — see logs/gpu-vm/index.log"
    run_logged index "$PY" scripts/ingest_corpus.py --bot "$p" \
      || die "indexing $p stopped — run the same command again to continue (log: logs/gpu-vm/index.log)"
    mark_done "index-$p"
  done
  mark_if_all_bots index
  # Does the evidence for the real demo questions reach the answer model? Search
  # only (no chat model), on the full index with the reranker; it must run here,
  # while the app is stopped — the index opens in one process at a time.
  local checked=0
  for p in "${todo[@]}"; do
    grep -q "\"pipeline\": \"$p\"" tests/eval/retrieval_questions.json || continue
    run_logged index env PIPELINE="$p" RERANK_ENABLED=1 "$PY" scripts/eval_retrieval.py --live \
      || warn "$p: retrieval check did not run — see logs/gpu-vm/index.log"
    checked=$((checked + 1))
  done
  (( checked )) && grep -h "answers reach the model" "$LOG_DIR/index.log" 2>/dev/null | tail -n "$checked" | sed 's/^/  /'
  return 0
}

chat_spec() { echo "$CHAT_MODEL $CHAT_GPU_UTIL $CHAT_MAX_LEN $CHAT_VLLM_ARGS"; }

chat_model_running() {  # expected model -> its served id; 1 = different, 2 = cannot identify
  LLM_API_KEY="${LLM_API_KEY:-$(get_env LLM_API_KEY)}" py - "$1" <<'PY'
import json, os, sys, urllib.request
headers = {}
if os.getenv("LLM_API_KEY"):
    headers["Authorization"] = "Bearer " + os.environ["LLM_API_KEY"]
try:
    req = urllib.request.Request("http://127.0.0.1:8000/v1/models", headers=headers)
    with urllib.request.urlopen(req, timeout=15) as response:
        models = json.load(response).get("data") or []
    if len(models) != 1 or not isinstance(models[0].get("id"), str) or not models[0]["id"]:
        raise ValueError("Expected one served model")
except Exception:
    raise SystemExit(2)
expected = sys.argv[1].rstrip("/")
cache_name = "models--" + expected.replace("/", "--")
for value in (models[0]["id"], models[0].get("root")):
    if not isinstance(value, str):
        continue
    # vLLM may serve an alias while root names the HF repo or cached snapshot.
    if value.rstrip("/") == expected or ("/" + cache_name + "/snapshots/") in value:
        print(models[0]["id"])
        raise SystemExit(0)
raise SystemExit(1)
PY
}

use_running_chat() {
  # The server may use an alias (sarvam-105b), an AWQ snapshot path, and launch
  # flags unknown to this script. Discover it without replacing that process.
  if ! port_up 8000; then
    die "Cannot use existing model server on :8000 — nothing is listening on port 8000. Start it first, or run: bash deploy/gpu-vm.sh chat-model qwen"
  fi
  local facts model window
  facts="$(LLM_API_KEY="${LLM_API_KEY:-$(get_env LLM_API_KEY)}" py - <<'PY'
import json, os, urllib.request
headers = {}
if os.getenv("LLM_API_KEY"):
    headers["Authorization"] = "Bearer " + os.environ["LLM_API_KEY"]
req = urllib.request.Request("http://127.0.0.1:8000/v1/models", headers=headers)
with urllib.request.urlopen(req, timeout=15) as response:
    models = json.load(response).get("data") or []
if len(models) != 1 or not models[0].get("id"):
    raise SystemExit("Expected one model on :8000; check curl http://127.0.0.1:8000/v1/models")
model = models[0]["id"]
if any(c.isspace() for c in model) or any(c in model for c in '\\"\x27'):
    raise SystemExit("Unsupported characters in the served model id")
print(model, int(models[0].get("max_model_len") or 0))
PY
)" || die "Cannot use the existing model server on :8000. Start it first; its process was not changed."
  read -r model window <<< "$facts"
  if [ -n "${1:-}" ] && [ "$model" != "$1" ]; then
    die "Expected $1 on :8000, but $model is running. Stop that model server before loading $1."
  fi
  CHAT_MODEL="$model"
  set_env LLM_MODEL "$model"
  set_env LLM_MANAGE_SERVER 0
  ok "Using existing model: $model (context: ${window:-unknown} tokens); keeping its server running"
  if [ "${window:-0}" -gt 0 ] && [ "$window" -lt 8192 ]; then
    warn "Only $window context tokens: evidence and answers must be short. For document QA, restart your model server with --max-model-len 8192 or higher if GPU memory permits."
  fi
}

phase_sarvam105() {
  head1 "SARVAM-105B — model + chatbot"
  if ! port_up 8000; then
    local storage="${RAG_STORAGE:-$REPO_ROOT/.storage}" venv cache snapshots model_dir revision
    venv="$storage/venvs/sarvam105"
    cache="${HF_HUB_CACHE:-${HF_HOME:-$storage/huggingface}/hub}/models--QuantTrio--sarvam-105b-AWQ"
    snapshots="$cache/snapshots"
    [ -x "$venv/bin/python" ] && [ -x "$venv/bin/vllm" ] \
      || die "Sarvam-105B environment missing: $venv (expected bin/python and bin/vllm)."
    [ -d "$snapshots" ] || die "Downloaded Sarvam-105B AWQ snapshots not found: $snapshots"

    # Prefer the cached main revision when several downloaded snapshots exist.
    model_dir=""
    if [ -f "$cache/refs/main" ]; then
      revision="$(tr -d '\r\n' < "$cache/refs/main")"
      case "$revision" in
        ''|*[!a-zA-Z0-9_-]*) ;;
        *) [ -d "$snapshots/$revision" ] && model_dir="$snapshots/$revision" ;;
      esac
    fi
    if [ -z "$model_dir" ]; then
      model_dir="$(find "$snapshots" -mindepth 1 -maxdepth 1 -type d -print -quit)"
    fi
    [ -n "$model_dir" ] || die "No downloaded snapshot found in $snapshots"
    [ -s "$model_dir/model-00001-of-00016.safetensors" ] \
      || die "Model weights missing or unreadable: $model_dir/model-00001-of-00016.safetensors"
    [ -f "$model_dir/hotpatch_vllm.py" ] || die "Required hotpatch missing: $model_dir/hotpatch_vllm.py"

    say "Model directory: $model_dir"
    ls -lhL "$model_dir/model-00001-of-00016.safetensors"
    free -h || true
    # Release the app's search models before vLLM measures available GPU memory.
    ./run.sh stop >/dev/null 2>&1 || true
    stop_ocr_servers
    env VIRTUAL_ENV="$venv" PATH="$venv/bin:$PATH" \
      "$venv/bin/python" "$model_dir/hotpatch_vllm.py" \
      || die "Sarvam-105B hotpatch failed; model was not started."
    start_server chat 8000 120 env OMP_NUM_THREADS=4 VIRTUAL_ENV="$venv" PATH="$venv/bin:$PATH" \
      "$venv/bin/vllm" serve "$model_dir" \
      --served-model-name sarvam-105b \
      --tensor-parallel-size 1 \
      --gpu-memory-utilization 0.90 \
      --cpu-offload-gb 16 \
      --max-model-len 32024 \
      --max-num-seqs 1 \
      --enforce-eager \
      --trust-remote-code \
      --host 127.0.0.1 \
      --port 8000 || die "Sarvam-105B did not start — see logs/gpu-vm/chat.log"
  fi
  use_running_chat sarvam-105b
  phase_serve
}

phase_ocr8b() {
  local model="${OCR_8B_MODEL:-Qwen/Qwen3-VL-8B-Instruct}"
  local venv="${VLLM_VENV:-$HOME/.venvs/vllm}"
  local gpu_util="${OCR_8B_GPU_UTIL:-0.75}"
  local max_len="${OCR_8B_MAX_MODEL_LEN:-16384}"
  local max_seqs="${OCR_8B_MAX_NUM_SEQS:-1}"
  local enable_tools="${OCR_8B_ENABLE_TOOL_CHOICE:-1}"
  local tool_parser="${OCR_8B_TOOL_PARSER:-hermes}"
  local tool_flags=""
  if [ "$enable_tools" = 1 ]; then
    tool_flags="--enable-auto-tool-choice --tool-call-parser $tool_parser"
  fi
  local running match_status
  local spec="ocr-8b $model $gpu_util $max_len $max_seqs $tool_flags ${OCR_8B_EXTRA_ARGS:-}"
  head1 "QWEN3-VL-8B — model + chatbot (tool calling enabled)"
  [ -x "$venv/bin/vllm" ] || die "vLLM missing from $venv — run: bash deploy/ocr-server.sh install"

  # OCR and the app's search models cannot share the GPU with this model load.
  ./run.sh stop >/dev/null 2>&1 || true
  stop_ocr_servers

  if port_up 8000; then
    if [ "${FORCE_RESTART:-0}" = 1 ] || [ "$(cat "$STATE_DIR/ocr8b.spec" 2>/dev/null)" != "$spec" ]; then
      say "restarting server on :8000 to apply updated configuration ($tool_flags)"
      stop_server chat 8000
    elif running="$(chat_model_running "$model")"; then
      ok "Qwen3-VL-8B is already loaded on :8000; keeping its server running"
    else
      match_status=$?
      if [ "$match_status" != 1 ]; then
        die "Cannot identify the model on :8000; its server was not changed. Check /v1/models before retrying."
      fi
      say "unloading the current model on :8000"
      stop_server chat 8000
      port_up 8000 && die "The current server on :8000 did not stop; Qwen3-VL-8B was not started."
    fi
  fi

  if ! port_up 8000; then
    say "starting Qwen3-VL-8B on :8000 (tool calling: ${tool_parser}) (log: logs/gpu-vm/chat.log)"
    start_server chat 8000 120 env VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}" \
      PATH="$venv/bin:$PATH" "$venv/bin/vllm" serve "$model" \
      --host 127.0.0.1 --port 8000 --served-model-name ocr-8b \
      --gpu-memory-utilization "$gpu_util" --max-model-len "$max_len" \
      --max-num-seqs "$max_seqs" --limit-mm-per-prompt.video 0 \
      $tool_flags ${OCR_8B_EXTRA_ARGS:-} \
      || die "Qwen3-VL-8B did not start — see logs/gpu-vm/chat.log"
    echo "$spec" > "$STATE_DIR/ocr8b.spec"
  fi
  use_running_chat ocr-8b
  set_env LLM_MANAGE_SERVER 0
  phase_serve
}

phase_ocr32b() {
  local model="${OCR_32B_MODEL:-Qwen/Qwen3-VL-32B-Instruct-FP8}"
  local venv="${VLLM_VENV:-$HOME/.venvs/vllm}"
  local gpu_util="${OCR_32B_GPU_UTIL:-0.75}"
  local max_len="${OCR_32B_MAX_MODEL_LEN:-65536}"
  local max_seqs="${OCR_32B_MAX_NUM_SEQS:-1}"
  local enable_tools="${OCR_32B_ENABLE_TOOL_CHOICE:-1}"
  local tool_parser="${OCR_32B_TOOL_PARSER:-hermes}"
  local tool_flags=""
  if [ "$enable_tools" = 1 ]; then
    tool_flags="--enable-auto-tool-choice --tool-call-parser $tool_parser"
  fi
  local running match_status
  local spec="ocr-32b $model $gpu_util $max_len $max_seqs $tool_flags ${OCR_32B_EXTRA_ARGS:-}"
  head1 "QWEN3-VL-32B-FP8 — model + chatbot (tool calling enabled)"
  [ -x "$venv/bin/vllm" ] || die "vLLM missing from $venv — run: bash deploy/ocr-server.sh install"

  # OCR and the app's search models cannot share the GPU with this model load.
  ./run.sh stop >/dev/null 2>&1 || true
  stop_ocr_servers

  if port_up 8000; then
    if [ "${FORCE_RESTART:-0}" = 1 ] || [ "$(cat "$STATE_DIR/ocr32b.spec" 2>/dev/null)" != "$spec" ]; then
      say "restarting server on :8000 to apply updated configuration ($tool_flags)"
      stop_server chat 8000
    elif running="$(chat_model_running "$model")" || running="$(chat_model_running ocr-32b)"; then
      ok "Qwen3-VL-32B-Instruct-FP8 is already loaded on :8000; keeping its server running"
    else
      match_status=$?
      if [ "$match_status" != 1 ]; then
        die "Cannot identify the model on :8000; its server was not changed. Check /v1/models before retrying."
      fi
      say "unloading the current model on :8000"
      stop_server chat 8000
      port_up 8000 && die "The current server on :8000 did not stop; Qwen3-VL-32B-Instruct-FP8 was not started."
    fi
  fi

  if ! port_up 8000; then
    say "starting Qwen3-VL-32B-Instruct-FP8 on :8000 (tool calling: ${tool_parser}) (log: logs/gpu-vm/chat.log)"
    start_server chat 8000 180 env VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}" \
      PATH="$venv/bin:$PATH" "$venv/bin/vllm" serve "$model" \
      --host 127.0.0.1 --port 8000 --served-model-name ocr-32b \
      --gpu-memory-utilization "$gpu_util" --max-model-len "$max_len" \
      --max-num-seqs "$max_seqs" --limit-mm-per-prompt.video 0 \
      $tool_flags ${OCR_32B_EXTRA_ARGS:-} \
      || die "Qwen3-VL-32B-Instruct-FP8 did not start — see logs/gpu-vm/chat.log"
    echo "$spec" > "$STATE_DIR/ocr32b.spec"
  fi
  use_running_chat ocr-32b
  set_env LLM_MANAGE_SERVER 0
  phase_serve
}

start_chat() {  # the answer model on :8000 (restarted when its settings changed)
  [ -x "$VLLM_VENV/bin/vllm" ] || die "vLLM missing — run: bash deploy/gpu-vm.sh setup"
  if port_up 8000 && [ "$(cat "$STATE_DIR/chat.spec" 2>/dev/null)" != "$(chat_spec)" ]; then
    stop_server chat 8000
  fi
  # VLLM_USE_FLASHINFER_SAMPLER=0: see deploy/ocr-server.sh (no JIT compile on this VM)
  # shellcheck disable=SC2086
  start_server chat 8000 120 env VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}" \
    PATH="$VLLM_VENV/bin:$PATH" "$VLLM_VENV/bin/vllm" serve "$CHAT_MODEL" --host 127.0.0.1 --port 8000 \
    --gpu-memory-utilization "$CHAT_GPU_UTIL" --max-model-len "$CHAT_MAX_LEN" $CHAT_VLLM_ARGS || return 1
  chat_spec > "$STATE_DIR/chat.spec"
}

phase_serve() {
  head1 "SERVE — chat model + app"
  if [ "$(get_env LLM_MANAGE_SERVER)" = 0 ]; then
    if port_up 8000; then
      use_running_chat
    else
      warn "LLM_MANAGE_SERVER=0 was configured, but port 8000 is down. Resetting to managed server."
      set_env LLM_MANAGE_SERVER 1
    fi
  fi
  if [ "$(get_env LLM_MANAGE_SERVER)" != 0 ]; then
    [ -x "$VLLM_VENV/bin/vllm" ] || die "vLLM missing — run: bash deploy/gpu-vm.sh setup"
  fi

  # Clear the card first, so the chat model measures its memory on a quiet GPU: the
  # app (its search models) and the OCR servers go. No OCR runs while bots answer.
  ./run.sh stop >/dev/null 2>&1 || true
  stop_ocr_servers
  if [ "$(get_env LLM_MANAGE_SERVER)" != 0 ]; then
    start_chat || die "chat model did not start — see logs/gpu-vm/chat.log"
  fi
  set_env LLM_PROVIDER gpu
  set_env LLM_BASE_URL http://127.0.0.1:8000/v1

  # Any `uv run` since the index phase (an OCR re-run, a check) re-syncs the
  # lockfile's CPU torch; the app's search models want the GPU — re-heal.
  if ! cuda_torch; then
    run_logged serve ./scripts/install-cuda-torch.sh || warn "CUDA torch install failed — the app will search on CPU"
  fi
  # Served over plain HTTP — on :3000 directly, or through another VM's nginx
  # (deploy/apply-nginx.sh --upstream <this-vm-ip>). A Secure cookie set over HTTP
  # is dropped by the browser: nobody could stay signed in. PUBLIC_HTTPS=1 when the
  # public side has a TLS certificate.
  if [ "${PUBLIC_HTTPS:-0}" = 1 ]; then set_env COOKIE_INSECURE 0; else set_env COOKIE_INSECURE 1; fi
  set_index_ocr_models          # the admin panel's "Verify" obeys it too
  search_store                  # the bots search the Qdrant server
  if [ "$RERANK" = 1 ] && cuda_torch; then
    set_env RERANK_ENABLED 1
  else
    set_env RERANK_ENABLED 0
    [ "$RERANK" = 1 ] && warn "reranker left OFF: torch cannot see the GPU (on the CPU it costs ~1 min per question)"
  fi

  run_logged serve ./run.sh start --prod || die "app did not start — see logs/gpu-vm/serve.log"
  local i port up
  for port in 3000 3001 3002 3003; do
    up=0
    for i in $(seq 1 60); do
      curl -s -o /dev/null -m 5 "http://127.0.0.1:$port/" && { up=1; break; }
      sleep 5
    done
    (( up )) && ok "app port $port up" || warn "port $port not answering yet — check: pm2 logs"
  done

  if command -v firewall-cmd >/dev/null && sudo firewall-cmd --state >/dev/null 2>&1; then
    if ! sudo firewall-cmd --query-port=3000-3003/tcp >/dev/null 2>&1; then
      sudo firewall-cmd --permanent --add-port=3000-3003/tcp >/dev/null && sudo firewall-cmd --reload >/dev/null \
        && ok "firewall: ports 3000-3003 opened"
    fi
  fi
  mark_done serve
  phase_check
  local ip; ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  head1 "READY"
  say "Open:   http://${ip:-<this-vm-ip>}:3000   (pick a bot, sign in as admin)"
  say "Public through another VM: on that VM run  sudo bash deploy/apply-nginx.sh --upstream ${ip:-<this-vm-ip>}"
  say "Admin passwords are in .env: CHIPS_ADMIN_PASSWORD / FG_ADMIN_PASSWORD / FG2_ADMIN_PASSWORD"
  say "Watch answers: tail -F core/05_webui/flask-fg2.log   (expect: Reranked … / [llm] … prompt N tok)"
  say "Test everything again any time:  bash deploy/gpu-vm.sh check"
  say "If users cannot reach port 3000, open it in the cloud/network firewall as well."
}

# ── check: is every part of the running app actually working? ───────────────
declare -A FLASK_PORT=([chips]=5001 [fg]=5002 [fg2]=5003)
declare -A CHECK_QUESTION=(
  [chips]="CHiPS क्या है और इसके मुख्य कार्य क्या हैं?"
  [fg]="2025-26 के बजट में पूंजीगत व्यय कितना है?"
  [fg2]="शासकीय सेवकों के अवकाश नियम क्या हैं?"
)

check_line() {  # check_line <ok 0|1> <what> [detail]
  if [ "$1" = 0 ]; then ok "$2${3:+  — $3}"; else warn "$2${3:+  — $3}"; CHECK_FAILED=$((CHECK_FAILED + 1)); fi
}

query_bot() {  # query_bot <port> <json-body> <timeout-s>  -> prints "ok|<detail>" or "fail|<detail>"
  py - "$1" "$2" "$3" <<'PY'
import json, sys, time, urllib.request
port, body, tmo = sys.argv[1], sys.argv[2], float(sys.argv[3])
t0 = time.time()
try:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/query", data=body.encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=tmo) as r:
        d = json.load(r)
except Exception as e:                      # noqa: BLE001
    print(f"fail|{type(e).__name__}: {str(e)[:160]}"); sys.exit()
ans = (d.get("answer") or "").strip()
bad = (not d.get("success")) or not ans or ans.startswith("Error") or "prompt too long" in ans
print(("fail|" if bad else "ok|") + f"{time.time() - t0:.0f}s, {len(ans)} chars"
      + (f": {(d.get('error') or ans)[:160]}" if bad else ""))
PY
}

stream_bot() {  # stream_bot <port> <question>  -> "ok|<detail>" or "fail|<detail>"
  py - "$1" "$2" <<'PY'
import json, sys, time, urllib.request
port, q = sys.argv[1], sys.argv[2]
t0, tokens, done, err = time.time(), 0, False, ""
try:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/query/stream",
                                 data=json.dumps({"query": q}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            tokens += ev.get("type") == "token"
            if ev.get("type") == "error":
                err = ev.get("error", "")[:160]
            if ev.get("type") == "done":
                done = True
                break
except Exception as e:                      # noqa: BLE001
    err = f"{type(e).__name__}: {str(e)[:160]}"
ok = done and tokens > 0 and not err
print(("ok|" if ok else "fail|") + f"{tokens} pieces streamed in {time.time() - t0:.0f}s" + (f": {err}" if err else ""))
PY
}

phase_check() {
  head1 "CHECK — every part of the app"
  CHECK_FAILED=0
  local r out p port log before after q

  # 1. chat model answers (thinking off, as for normal answers)
  r="$(curl -s -m 120 http://127.0.0.1:8000/v1/chat/completions -H 'Content-Type: application/json' \
        -d "{\"model\":\"$CHAT_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the word OK.\"}],\"max_tokens\":8,\"chat_template_kwargs\":{\"enable_thinking\":false}}" 2>/dev/null)"
  [[ "$r" == *'"content"'* ]]; check_line $? "chat model on :8000 answers"
  # 2. per bot: search + reranker + answer, then streaming
  for p in "${PIPES[@]}"; do
    port="${FLASK_PORT[$p]}"; log="core/05_webui/flask-$p.log"; q="${CHECK_QUESTION[$p]}"
    out="$(curl -s -m 10 "http://127.0.0.1:$port/api/health" 2>/dev/null)"
    [[ "$out" =~ \"status\":\ ?\"ok\" ]]; check_line $? "$p: backend up on :$port"
    before="$(grep -c 'Reranked' "$log" 2>/dev/null)"; before="${before:-0}"
    say "  $p: asking a test question (the first one also loads the search models)…"
    out="$(query_bot "$port" "$(printf '{"query": "%s", "num_results": 8}' "$q")" 600)"
    [ "${out%%|*}" = ok ]; check_line $? "$p: search + answer" "${out#*|}"
    if [ "$(get_env RERANK_ENABLED)" = 1 ]; then
      after="$(grep -c 'Reranked' "$log" 2>/dev/null)"; after="${after:-0}"
      [ "$after" -gt "$before" ]; check_line $? "$p: reranker ran" "$(grep 'Reranked' "$log" 2>/dev/null | tail -1 | sed 's/^[[:space:]]*//')"
    fi
    out="$(stream_bot "$port" "$q")"
    [ "${out%%|*}" = ok ]; check_line $? "$p: streaming answer" "${out#*|}"
  done
  # 3. thinking mode (plan -> search -> assess -> answer) on one bot
  p="${PIPES[${#PIPES[@]}-1]}"; port="${FLASK_PORT[$p]}"
  say "  $p: thinking-mode test question (several model calls, up to a few minutes)…"
  out="$(query_bot "$port" "$(printf '{"query": "%s", "thinking": true}' "${CHECK_QUESTION[$p]}")" 900)"
  [ "${out%%|*}" = ok ]; check_line $? "$p: thinking mode" "${out#*|}"

  if (( CHECK_FAILED )); then
    warn "$CHECK_FAILED check(s) failed — the lines above say which; logs: core/05_webui/flask-<bot>.log, logs/gpu-vm/"
  else
    ok "all checks passed"
  fi
}

ocr_left() {  # ocr_left <bot> -> PDFs of the bot not yet read (with OCR_REREAD=1: not by this model)
  py - "$1" "${OCR_PRIMARY_MODEL:-}" "${OCR_REREAD:-0}" <<'PY'
import json, os, sys
bot, want, reread = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
latest = {}
try:
    for ln in open(f"data/scrapped_data/{bot}/manifest.jsonl", encoding="utf-8"):
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if r.get("outcome") in ("fetched_new", "fetched_changed", "not_modified") \
                and str(r.get("raw_path") or "").lower().endswith(".pdf"):
            latest[r.get("normalized_url") or r.get("url")] = r["raw_path"]
except OSError:
    print(-1); sys.exit()
# A re-read by this model that brought back nothing usable keeps the earlier text
# (its sidecar still names the old model): tried, nothing more to wait for.
kept_earlier = set()
try:
    for ln in open(f"data/{bot}/ocr_quality.jsonl", encoding="utf-8"):
        try:
            q = json.loads(ln)
        except Exception:
            continue
        if "earlier text kept" in str(q.get("summary") or ""):
            kept_earlier.add(q.get("uhash"))
        else:
            kept_earlier.discard(q.get("uhash"))
except OSError:
    pass
left = 0
for rp in latest.values():
    if not os.path.exists(f"data/scrapped_data/{bot}/{rp}"):
        continue
    h = os.path.splitext(os.path.basename(rp))[0]
    d = f"data/{bot}/stage2/{h}"
    if os.path.exists(f"{d}/OCR_FAILED") and not os.path.exists(f"{d}/structured.md"):
        continue                       # tried; failed or blank — nothing more to wait for
    if not os.path.exists(f"{d}/structured.md"):
        left += 1
    elif reread and want and h not in kept_earlier:
        try:
            side = json.load(open(f"{d}/{h}.pdf_confidence.json", encoding="utf-8"))
            root = ((side.get("models") or {}).get("primary") or {}).get("root") or ""
        except Exception:
            root = ""
        left += root != want
print(left)
PY
}

phase_bot() {  # bot <name>: everything after OCR for ONE bot, while the other bots' OCR waits
  local b="$1"
  [[ " ${ALL_BOTS[*]} " == *" $b "* ]] || die "unknown bot '$b' — one of: ${ALL_BOTS[*]}"
  head1 "ONE BOT AHEAD: $b — OCR second look, import, metadata, index, serve"
  remember_ocr_settings
  local left; left="$(ocr_left "$b")"
  if [ "${left:-1}" != 0 ]; then
    [ "$FORCE" = 1 ] || die "$b: ${left} PDF(s) not read yet${OCR_REREAD:+ by ${OCR_PRIMARY_MODEL:-the OCR model}} — let its OCR finish (bash deploy/gpu-vm.sh ocr), or go ahead anyway: FORCE=1 bash deploy/gpu-vm.sh bot $b"
    warn "$b: ${left} PDF(s) not read yet — going ahead (FORCE=1); they join at a later index run"
  fi
  # One bot only, for every step below (bash: called functions see these locals).
  local -a PIPES=("$b")
  local PIPES_CSV="$b"
  port_up 8000 && stop_server chat 8000
  ./run.sh stop >/dev/null 2>&1 || true
  ocr_pass2                                    # its dropped/doubtful pages, then import
  stop_ocr_servers
  phase_metadata
  phase_index
  phase_serve                                  # the app + answer model; checks this bot
  say ""
  say "${B}$b is ready to test.${O} When you are done with it, the other bots' OCR carries on with:"
  say "    bash deploy/gpu-vm.sh ocr"
}

phase_status() {
  head1 "STATUS"
  local ph b line
  for ph in setup scrape ocr-trial ocr-pass1 ocr-pass2 ocr metadata index serve; do
    if phase_done "$ph"; then ok "$ph  ($(cat "$STATE_DIR/$ph.done"))"; else say "  $ph  —"; fi
  done
  for b in "${ALL_BOTS[@]}"; do                 # what `bot <name>` has done ahead
    line=""
    for ph in ocr-pass2 metadata index; do phase_done "$ph-$b" && line+=" $ph ✓"; done
    [ -n "$line" ] && say "  $b:$line"
  done
  say ""
  for spec in "chat:8000" "ocr-primary:8001" "ocr-fallback:8002"; do
    port_up "${spec#*:}" && ok "${spec%%:*} serving on :${spec#*:}" || say "  ${spec%%:*} not running"
  done
  qdrant_up && ok "search index (Qdrant server) on :6333" || say "  search index server not running"
  command -v nvidia-smi >/dev/null && say "  GPU memory in use: $(gpu_used_gb) GB"
  say "  free disk: $(free_disk_gb) GB"
  py - "${PIPES[@]}" <<'PY' 2>/dev/null
import glob, json, os, sys
for p in sys.argv[1:]:
    raw = len(glob.glob(f"data/scrapped_data/{p}/raw/**/*.pdf", recursive=True))
    md = len(glob.glob(f"data/{p}/stage2/*/structured.md"))
    bad = len(glob.glob(f"data/{p}/stage2/*/OCR_FAILED"))
    print(f"  {p:6s} PDFs scraped {raw:6d}   OCR done {md:6d}   OCR failed {bad:5d}")
PY
}

# ── the answer model, switched in place (an admin's "Answer model" on the chat page)
switch_status() {  # switch_status <state> <key> <message> -> $STATE_DIR/chat-switch.json (the page polls it)
  mkdir -p "$STATE_DIR"
  local msg="${3//\\/\\\\}"; msg="${msg//\"/\\\"}"; msg="$(printf '%s' "$msg" | tr '\n\t\r' '   ')"
  printf '{"state": "%s", "key": "%s", "message": "%s", "at": "%s", "pid": %s}\n' \
    "$1" "$2" "$msg" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" > "$STATE_DIR/chat-switch.json.tmp" \
    && mv "$STATE_DIR/chat-switch.json.tmp" "$STATE_DIR/chat-switch.json"
}

lock_holders() {  # the other processes that have the run lock open: "pid elapsed command", one per line
  local want p fd
  want="$(readlink -f "$STATE_DIR/run.lock" 2>/dev/null)" || return 0
  for p in /proc/[0-9]*; do
    [ "${p#/proc/}" = "$$" ] && continue
    for fd in "$p"/fd/*; do
      if [ "$(readlink -f "$fd" 2>/dev/null)" = "$want" ]; then
        ps -o pid=,etime=,args= -p "${p#/proc/}" 2>/dev/null | cut -c1-140; break
      fi
    done
  done | head -3
}

phase_chat_model() {  # phase_chat_model <key>: stop the answer model, start another (the app keeps running)
  local key="${1:-}" line label model flags prev holder running match_status
  line="$(chat_model_line "$key")" || die "unknown answer model '$key' — one of: $(chat_model_keys)(deploy/chat-models.conf)"
  IFS='|' read -r _ label model flags <<< "$line"
  head1 "ANSWER MODEL → $label"
  mkdir -p "$STATE_DIR"
  exec 9> "$STATE_DIR/run.lock"
  if ! flock -n 9; then
    holder="$(lock_holders | sed 's/^ *//' | paste -sd ';' -)"
    if printf '%s' "$holder" | grep -qE "gpu-vm\.sh'? (serve|check)"; then
      # A serve (./run.sh restart runs one) is finishing its check questions: the
      # switch waits for it rather than refusing.
      switch_status switching "$key" "Waiting for the app start (serve) to finish its check, then loading $label."
      say "waiting for: $holder"
      if ! flock -w 900 9; then
        switch_status failed "$key" "The running serve did not finish within 15 min ($holder) — try again later."
        die "serve still running after 15 min: $holder"
      fi
    else
      switch_status failed "$key" "Another run holds the GPU VM (${holder:-a process that could not be identified}) — switch when it has finished."
      die "another run is active: ${holder:-unknown} — see: tmux attach -t $SESSION"
    fi
  fi
  if port_up 8001 || port_up 8002; then          # no answer model beside the OCR (it holds the GPU)
    switch_status failed "$key" "The OCR server holds the GPU — stop the OCR first."
    die "the OCR server is running — stop the OCR first"
  fi
  if port_up 8000; then
    if running="$(chat_model_running "$model")"; then
      set_env LLM_MODEL "$running"
      echo "$key" > "$STATE_DIR/chat-choice"
      switch_status ready "$key" "$label is already loaded on :8000."
      ok "$label is already loaded on :8000; keeping its server running"
      return 0
    else
      match_status=$?
      if [ "$match_status" != 1 ]; then
        switch_status failed "$key" "Cannot identify the model on :8000; its server was not changed."
        die "Cannot identify the model on :8000; check /v1/models and LLM_API_KEY. Its server was not changed."
      fi
    fi
  fi
  if [ ! -x "${VLLM_VENV:-}/bin/vllm" ]; then
    switch_status failed "$key" "vLLM is not installed on this machine."
    die "vLLM missing — run: bash deploy/gpu-vm.sh setup"
  fi
  prev="$(cat "$STATE_DIR/chat.spec" 2>/dev/null)"
  if port_up 8000; then
    # A manually loaded model can differ from chat.spec. Never restore stale
    # settings and describe them as the previous model after a failed switch.
    if [ -n "$prev" ]; then
      chat_model_running "${prev%% *}" >/dev/null || prev=""
    fi
    switch_status switching "$key" "Unloading the current answer model before loading $label."
    say "unloading the current answer model on :8000"
    stop_server chat 8000
    if port_up 8000; then
      switch_status failed "$key" "The current server did not stop; $label was not started."
      die "The current server on :8000 did not stop; $label was not started."
    fi
  fi
  switch_status switching "$key" "Loading $label — the bots answer again in a minute or two."
  CHAT_MODEL="$model"; CHAT_VLLM_ARGS="$flags"
  if start_chat; then
    set_env LLM_MODEL "$model"
    set_env LLM_MANAGE_SERVER 1
    echo "$key" > "$STATE_DIR/chat-choice"
    switch_status ready "$key" "$label is answering."
    ok "$label is answering on :8000 (all bots)"
    return 0
  fi
  # The new model did not come up: the previous one goes back, so the bots answer.
  if [ -n "$prev" ]; then
    read -r CHAT_MODEL CHAT_GPU_UTIL CHAT_MAX_LEN CHAT_VLLM_ARGS <<< "$prev"
    stop_server chat 8000
    if start_chat; then
      switch_status failed "$key" "$label did not start (logs/gpu-vm/chat.log) — back on $CHAT_MODEL."
      die "$label did not start — back on $CHAT_MODEL (see logs/gpu-vm/chat.log)"
    fi
  fi
  switch_status failed "$key" "$label did not start, and no answer model is running — see logs/gpu-vm/chat.log."
  die "$label did not start — see logs/gpu-vm/chat.log"
}

phase_stop() {
  ./run.sh stop >/dev/null 2>&1 || true
  stop_server chat 8000
  stop_ocr_servers
  stop_qdrant
  ok "app, model servers and the search index server stopped"
}

# ══ main ═════════════════════════════════════════════════════════════════════
# GPU_VM_LIB=1 source deploy/gpu-vm.sh  -> load the functions only (tests)
[ "${GPU_VM_LIB:-}" = 1 ] && return 0 2>/dev/null
[ -d "$REPO_ROOT/.storage" ] && source "$REPO_ROOT/deploy/storage-env.sh"
if [ -z "${VLLM_VENV:-}" ]; then
  _vllm_home="$HOME"
  # `sudo bash deploy/gpu-vm.sh ...` changes HOME to /root. Resolve the
  # repository owner's home for the legacy non-.storage venv layout instead.
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    _sudo_home="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
    [ -n "$_sudo_home" ] && _vllm_home="$_sudo_home"
  fi
  VLLM_VENV="$_vllm_home/.venvs/vllm"
  export VLLM_VENV
  unset _vllm_home _sudo_home
fi
export PATH="$HOME/.local/bin:$PATH"
# A UV_NO_SYNC left in the shell (an earlier manual step) stops uv from installing
# packages into a NEW environment — that is what broke the Scraper's first run.
unset UV_NO_SYNC

cmd="${1:-help}"
case "$cmd" in
  all)
    phase_done setup || phase_setup     # may ask for sudo — before tmux
    in_tmux all
    lock_run
    phase_done scrape || phase_scrape
    phase_done ocr    || phase_ocr
    phase_done metadata || phase_metadata
    phase_done index  || phase_index
    phase_serve
    ;;
  setup)          phase_setup ;;
  scrape|ocr|metadata|index)
    in_tmux "$cmd"; lock_run; "phase_$cmd" ;;
  serve)          lock_run; phase_serve ;;
  serve-existing) lock_run; use_running_chat; phase_serve ;;
  sarvam-105)     lock_run; phase_sarvam105 ;;
  ocr-8b)         lock_run; phase_ocr8b ;;
  ocr-32b)        lock_run; phase_ocr32b ;;
  bot)            [ -n "${2:-}" ] || die "usage: bash deploy/gpu-vm.sh bot <$(IFS='|'; echo "${ALL_BOTS[*]}")>"
                  mkdir -p "$STATE_DIR"
                  if [ -z "${TMUX:-}" ] && ! ( flock -n 9 ) 9> "$STATE_DIR/run.lock"; then
                    die "another run (the OCR?) is active in tmux session '$SESSION'. Stop it first: tmux kill-session -t $SESSION — then run this again"
                  fi
                  in_tmux bot "$2"; lock_run; phase_bot "$2" ;;
  chat-model)     phase_chat_model "${2:-}" ;;
  check)          phase_check ;;
  status)         phase_status ;;
  stop)           phase_stop ;;
  redo)
    [ -n "${2:-}" ] || die "usage: bash deploy/gpu-vm.sh redo <setup|scrape|ocr|ocr-trial|ocr-pass1|ocr-pass2|metadata|index|serve> [bot]"
    if [ -n "${3:-}" ]; then                        # one bot: redo metadata fg2
      rm -f "$STATE_DIR/$2.done" "$STATE_DIR/$2-$3.done"
      ok "'$2' will run again for $3 next time"; exit 0
    fi
    rm -f "$STATE_DIR/$2.done"
    for b in "${ALL_BOTS[@]}"; do rm -f "$STATE_DIR/$2-$b.done"; done
    [ "$2" = ocr ] && rm -f "$STATE_DIR"/ocr-*.done
    # deploy/ingest-all.sh keeps its own --resume markers (.ingest_state/<stage>.<bot>.done);
    # without clearing them a redo would skip every site and pick up nothing new.
    case "$2" in
      scrape)         rm -f "$REPO_ROOT"/.ingest_state/scrape.*.done ;;
      ocr|ocr-pass1)  rm -f "$REPO_ROOT"/.ingest_state/ocr.*.done ;;
    esac
    ok "'$2' will run again next time" ;;
  skip)
    [ -n "${2:-}" ] || die "usage: bash deploy/gpu-vm.sh skip <phase>   (e.g. scrape, after copying data in)"
    mark_done "$2"; ok "'$2' marked as done" ;;
  -h|--help|help) sed -n '2,/^set -uo pipefail/p' "$0" | sed '$d' ;;
  *) die "unknown command '$cmd' — try: bash deploy/gpu-vm.sh help" ;;
esac
