#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — full clean-slate ingest for the three department sites.
#
#      chips  <- https://www.chips.gov.in/en     (source id: chips)
#      fg     <- https://finance.cg.gov.in/      (source id: finance_cg)
#      fg2    <- https://gad.cg.gov.in/          (source id: gad)
#
#  Each site is crawled into its OWN corpus (data/scrapped_data/<pipeline>),
#  because core/scrape_import.py imports an entire corpus into $PIPELINE without
#  filtering by department — sharing one corpus would cross-contaminate them.
#
#  USAGE
#      bash deploy/ingest-all.sh all              # wipe -> scrape -> ocr -> import
#      bash deploy/ingest-all.sh all --yes        # no confirmation prompts
#      bash deploy/ingest-all.sh all --keep-data  # skip the wipe
#      bash deploy/ingest-all.sh all --resume     # continue a crashed run (never re-wipes)
#      bash deploy/ingest-all.sh all --per-pipeline 100 --keep-stack --yes
#                                                 # DEMO: download+register everything, then
#                                                 # OCR only the 100 most-recent PDFs of each site,
#                                                 # round-robin, with the app up so panels fill live
#      bash deploy/ingest-all.sh check            # paths + env only (safe, read-only)
#      bash deploy/ingest-all.sh verify           # are the three sites reachable?
#      bash deploy/ingest-all.sh scrape --max-pages 5   # cheap trial crawl
#      bash deploy/ingest-all.sh ocr
#      bash deploy/ingest-all.sh import
#      bash deploy/ingest-all.sh report           # what happened / what failed / deferred
#      bash deploy/ingest-all.sh reset-state      # forget resume markers (fresh start)
#
#      --pipelines chips,fg2      # limit any stage to some pipelines (comma list)
#      --resume                   # skip (stage,pipeline) steps already finished; no re-wipe
#      --max-ocr-pages N          # OCR skips PDFs bigger than N pages (default 0 = no limit);
#                                 #   <data>/skipped_large_pdfs.jsonl for a later pass (0 = no cap)
#      --per-pipeline 100         # OCR only the N most-recent PDFs of EACH site (crawl order),
#                                 #   interleaved one-per-site so all bots gain docs together.
#                                 #   Everything else stays 'downloaded, unprocessed' in the panel.
#                                 #   Omit to OCR every scraped PDF, one whole site at a time.
#      --allow-no-sarvam          # compatibility flag; GPU OCR needs no Sarvam key
#                                 #   (accepts weaker EasyOCR-only text — normally a hard error)
#      --keep-stack               # keep the app running during scrape/ocr/import so you can
#                                 #   watch docs land and verify them live (NOT for wipe)
#      --no-lock                  # skip the single-run lock (normally one ingest at a time)
#      --no-restart               # leave the stack stopped at the end
#
#  CRON: run `all --keep-data --keep-stack --yes` (NO --resume). A single-run flock
#  is built in, so overlapping fires are skipped automatically; wrap in your own
#  flock too if you like. Example:
#      0 2 * * * bash deploy/ingest-all.sh all --keep-data --keep-stack --yes >> logs/cron.log 2>&1
#
#  Stages are independent and resumable — if OCR dies overnight, re-run the whole
#  thing with `all --resume`: finished pipelines/stages are skipped, the wipe never
#  repeats, and OCR continues mid-corpus. Everything is logged to logs/ingest_<timestamp>/.
#
#  RUN IT IN tmux — a full crawl + OCR takes hours:
#      tmux new -s ingest
#      bash deploy/ingest-all.sh all
#      (detach: Ctrl-b d   reattach: tmux attach -t ingest)
# ============================================================================
# Not `-e`: one pipeline failing must not abort the others — failures are
# collected and reported at the end instead.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"
# Model weights / package caches inside the clone when <repo>/.storage exists.
source "$SCRIPT_DIR/storage-env.sh"

TS="$(date +%Y%m%d_%H%M%S)"
LOG_DIR="$REPO_ROOT/logs/ingest_$TS"
mkdir -p "$LOG_DIR"

# pipeline -> scraper source id
src_for() {
  case "$1" in
    chips) echo "chips" ;;
    fg)    echo "finance_cg" ;;
    fg2)   echo "gad" ;;
    *)     echo "" ;;
  esac
}
site_for() {
  case "$1" in
    chips) echo "https://www.chips.gov.in/en" ;;
    fg)    echo "https://finance.cg.gov.in/" ;;
    fg2)   echo "https://gad.cg.gov.in/" ;;
    *)     echo "?" ;;
  esac
}

PIPELINES=(chips fg fg2)
ASSUME_YES=0
KEEP_DATA=0
NO_RESTART=0
RESUME=0
ALLOW_NO_SARVAM=0
KEEP_STACK=0
NO_LOCK=0
MAX_PAGES=""
MAX_OCR_PAGES=0
PER_PIPELINE=""
STAGES=()

while [ $# -gt 0 ]; do
  case "$1" in
    all|check|wipe|verify|scrape|ocr|import|report|reset-state) STAGES+=("$1"); shift ;;
    -y|--yes)          ASSUME_YES=1; shift ;;
    --keep-data)       KEEP_DATA=1; shift ;;
    --no-restart)      NO_RESTART=1; shift ;;
    --resume)          RESUME=1; shift ;;
    --allow-no-sarvam) ALLOW_NO_SARVAM=1; shift ;;
    --keep-stack)      KEEP_STACK=1; shift ;;
    --no-lock)         NO_LOCK=1; shift ;;
    --max-pages)       MAX_PAGES="$2"; shift 2 ;;
    --max-ocr-pages)   MAX_OCR_PAGES="$2"; shift 2 ;;
    --per-pipeline)    PER_PIPELINE="$2"; shift 2 ;;
    --pipelines)       IFS=',' read -r -a PIPELINES <<< "$2"; shift 2 ;;
    -h|--help)         sed -n '2,40p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1  (try --help)"; exit 2 ;;
  esac
done
[ ${#STAGES[@]} -eq 0 ] && { sed -n '2,40p' "$0"; exit 0; }

# ── resume state ────────────────────────────────────────────────────────────
# Each (stage,pipeline) that finishes writes a marker here. This dir persists
# across runs (it is NOT the timestamped log dir). With --resume, a step whose
# marker exists is skipped; the wipe is skipped too, so a resumed run never
# destroys the data it is resuming. Without --resume, markers are ignored (every
# step re-runs) but still refreshed, so a later --resume knows what completed.
STATE_DIR="$REPO_ROOT/.ingest_state"
mkdir -p "$STATE_DIR"
step_key()  { printf '%s.%s' "$1" "$2"; }
step_done() { [ "$RESUME" = "1" ] && [ -f "$STATE_DIR/$(step_key "$1" "$2").done" ]; }
mark_done() { : > "$STATE_DIR/$(step_key "$1" "$2").done"; }

# Interactive = attached to a terminal. A cron/systemd run is NOT, which is how we
# know to harden behaviour (guard --resume, exit-0 on lock contention) for unattended use.
INTERACTIVE=1; [ -t 1 ] || INTERACTIVE=0

LOCK_FILE="$STATE_DIR/ingest-all.lock"

# ── output helpers ──────────────────────────────────────────────────────────
BOLD=$'\033[1m'; DIM=$'\033[2m'; RED=$'\033[31m'; GRN=$'\033[32m'; YEL=$'\033[33m'; OFF=$'\033[0m'
say()  { printf '%s\n' "$*" | tee -a "$LOG_DIR/main.log"; }
head1(){ say ""; say "${BOLD}══ $* ══${OFF}"; }
ok()   { say "${GRN}✓${OFF} $*"; }
warn() { say "${YEL}!${OFF} $*"; }
err()  { say "${RED}✗${OFF} $*"; }
FAILURES=()
fail() { err "$*"; FAILURES+=("$*"); }

confirm() {  # confirm <prompt> <required-word>
  [ "$ASSUME_YES" = "1" ] && return 0
  printf '%s\n' "$1"
  read -r -p "Type ${2} to continue: " reply
  [ "$reply" = "$2" ]
}

# Single-run lock so two ingests never overlap (essential for a cron — a scrape+OCR
# pass can outlast the interval). Holds an exclusive lock on fd 9 for the life of the
# script; the OS releases it automatically on exit. If another run holds it we exit 0
# (not an error) so cron doesn't email a failure every tick. `--no-lock` opts out.
acquire_lock() {
  [ "$NO_LOCK" = "1" ] && { warn "--no-lock: run-overlap protection disabled"; return 0; }
  command -v flock >/dev/null 2>&1 || { warn "flock not found — cannot prevent overlapping runs"; return 0; }
  exec 9>"$LOCK_FILE" || { warn "could not open lock file $LOCK_FILE — continuing unlocked"; return 0; }
  if ! flock -n 9; then
    say "${YEL}!${OFF} Another ingest-all is already running (lock: $LOCK_FILE). Exiting so runs don't overlap."
    exit 0
  fi
}

DATA_DIR="$REPO_ROOT/data"
CORPUS_BASE="$DATA_DIR/scrapped_data"
corpus_for() { echo "$CORPUS_BASE/$1"; }

stack() {  # stack stop|start — tolerate the runner being absent
  if [ -x "$REPO_ROOT/run.sh" ]; then bash "$REPO_ROOT/run.sh" "$1" >>"$LOG_DIR/main.log" 2>&1
  else pm2 "$([ "$1" = stop ] && echo delete || echo start)" \
       ecosystem.config.js >>"$LOG_DIR/main.log" 2>&1; fi
  return 0
}

has_stage() { for s in "${STAGES[@]}"; do [ "$s" = "$1" ] || [ "$s" = all ] && return 0; done; return 1; }

# ── check: prove the paths are what you think before touching anything ──────
stage_check() {
  head1 "CHECK — environment & paths"
  say "repo:      $REPO_ROOT"
  say "log dir:   $LOG_DIR"
  command -v uv   >/dev/null || fail "uv is not on PATH (https://docs.astral.sh/uv/)"
  command -v node >/dev/null || fail "node is not on PATH"
  [ -f "$REPO_ROOT/.env" ] || fail ".env is missing at the repo root (copy .env.example)"

  # Ask Python for the facts in KEY=VALUE form. Python resolves the paths itself,
  # so the "is data where I expect?" test is correct on any OS and immune to
  # separator/line-ending differences (parsing the human-readable output was not).
  for p in "${PIPELINES[@]}"; do
    [ -n "$(src_for "$p")" ] || { fail "unknown pipeline '$p' (want chips|fg|fg2)"; continue; }
    local out root key under
    out="$(EXPECT_BASE="$DATA_DIR" PIPELINE="$p" uv run python -c '
import os, sys
from pathlib import Path
sys.path.insert(0, "core")
import pipeline_config as pc
expect = Path(os.environ["EXPECT_BASE"]).resolve()
root = pc.DATA_ROOT
print("ROOT=%s" % root)
print("UNDER=%s" % ("yes" if str(root) == str(expect) or expect in root.parents else "no"))
print("KEY=%s" % ("set" if pc.SARVAM_API_KEY else "missing"))
engine = (os.getenv("STAGE2_ENGINE") or "vlm").strip().lower()
print("ENGINE=%s" % engine)
if engine == "vlm":
    from importlib import import_module
    vlm_ocr = import_module("01_preprocessing.vlm_ocr")
    try:
        print("VLM=ok %s" % vlm_ocr.VlmEngine.from_env().preflight())
    except Exception as e:
        print("VLM=down %s" % str(e).replace("\n", " "))
' 2>&1 | tr -d '\r')"
    root="$(printf '%s\n' "$out" | sed -n 's/^ROOT=//p')"
    under="$(printf '%s\n' "$out" | sed -n 's/^UNDER=//p')"
    key="$(printf '%s\n' "$out" | sed -n 's/^KEY=//p')"
    engine="$(printf '%s\n' "$out" | sed -n 's/^ENGINE=//p')"
    vlm="$(printf '%s\n' "$out" | sed -n 's/^VLM=//p')"
    say ""
    say "${BOLD}$p${OFF}  site=$(site_for "$p")  source=$(src_for "$p")"
    say "   DATA_ROOT  = ${root:-?}"
    say "   corpus     = $(corpus_for "$p")"
    say "   OCR engine = ${engine:-vlm}"
    say "   Sarvam key = ${key:-?}"
    if [ -z "$root" ]; then
      fail "$p: could not read pipeline_config — is uv sync done? Output: $(printf '%s' "$out" | head -3)"
    elif [ "$under" = "yes" ]; then
      ok "   data root is inside the repo data dir"
    else
      fail "$p DATA_ROOT is '$root', NOT under $DATA_DIR — fix RAG_DATA_ROOT in .env
       (comment it out to default to <repo>/data). Refusing to guess."
    fi
    # OCR uses the local GPU model server; Sarvam keys do not affect OCR.
    if [ "$engine" = "vlm" ]; then
      case "$vlm" in
        ok*) ok "   OCR server: ${vlm#ok }" ;;
        *)   if has_stage ocr || has_stage all; then
               fail "$p: STAGE2_ENGINE=vlm but the OCR server is not answering — ${vlm#down }
       Start it first:  bash deploy/ocr-server.sh   (and the fallback: bash deploy/ocr-server.sh fallback)"
             else
               warn "   OCR server not answering (${vlm#down }) — needed only for the ocr stage"
             fi ;;
      esac
      [ "$key" = "set" ] || warn "   no Sarvam key for $p — OCR does not need it; answers use the LLM configured in .env"
    elif has_stage ocr || has_stage all; then
      fail "Unsupported OCR engine '$engine': Docling OCR was removed. Set STAGE2_ENGINE=vlm."
    fi
  done
}

# ── wipe: clear generated state, keep the irreplaceable ─────────────────────
stage_wipe() {
  head1 "WIPE — clear data for a fresh slate"
  [ "$KEEP_DATA" = "1" ] && { warn "--keep-data given; skipping wipe."; return 0; }
  # Never wipe on a resume — the whole point is to keep what is already there.
  step_done wipe all && { warn "resume: data was already wiped this run — skipping wipe."; return 0; }

  say "About to DELETE for: ${PIPELINES[*]}"
  say "  db/ (vector store), documents.json (registry), manifest.json,"
  say "  stage1/ stage2/ chunks/ optimization/ scrape_raw/ used_files/ web/"
  say "  and the scraped corpora under $CORPUS_BASE"
  say "${DIM}Kept + backed up: input_pdfs/ (your originals) and fg2/auth/ (GAD logins).${OFF}"
  confirm "This cannot be undone." "WIPE" || { warn "Wipe skipped."; return 0; }

  local bk="$REPO_ROOT/../rag-backup-$TS"
  mkdir -p "$bk"
  for p in "${PIPELINES[@]}"; do
    [ -d "$DATA_DIR/$p/input_pdfs" ] && cp -a "$DATA_DIR/$p/input_pdfs" "$bk/${p}-input_pdfs" 2>/dev/null
    [ -d "$DATA_DIR/$p/auth" ]       && cp -a "$DATA_DIR/$p/auth"       "$bk/${p}-auth" 2>/dev/null
  done
  ok "backed up input_pdfs/ + auth/ to $bk"

  stack stop; ok "stack stopped (Qdrant holds a single-writer lock on db/)"

  for p in "${PIPELINES[@]}"; do
    rm -rf "$DATA_DIR/$p/db" "$DATA_DIR/$p/stage1" "$DATA_DIR/$p/stage2" \
           "$DATA_DIR/$p/chunks" "$DATA_DIR/$p/optimization" \
           "$DATA_DIR/$p/scrape_raw" "$DATA_DIR/$p/used_files" "$DATA_DIR/$p/web"
    rm -f  "$DATA_DIR/$p/documents.json" "$DATA_DIR/$p/manifest.json"
    rm -rf "$(corpus_for "$p")"
    PIPELINE="$p" uv run python -c \
      "import sys;sys.path.insert(0,'core');import pipeline_config as pc;pc.ensure_dirs()" \
      >>"$LOG_DIR/main.log" 2>&1
    ok "$p wiped and re-created empty"
  done
  # restore GAD accounts so nobody is locked out of fg2
  if [ -d "$bk/fg2-auth" ]; then
    mkdir -p "$DATA_DIR/fg2" && cp -a "$bk/fg2-auth" "$DATA_DIR/fg2/auth" && ok "restored fg2 GAD accounts"
  fi
  mark_done wipe all
}

# ── verify: are the sites reachable from this machine? ──────────────────────
stage_verify() {
  head1 "VERIFY — can this machine reach the three sites?"
  say "${DIM}CG sites refuse foreign/datacenter IPs — this must pass on the VM.${OFF}"
  for p in "${PIPELINES[@]}"; do
    ( cd "$REPO_ROOT/Scraper" && env -u UV_NO_SYNC uv run python run.py --verify --source "$(src_for "$p")" ) \
      2>&1 | tee -a "$LOG_DIR/verify.log" | tee -a "$LOG_DIR/main.log"
  done
}

# ── scrape: one site -> one corpus ──────────────────────────────────────────
stage_scrape() {
  head1 "SCRAPE — crawl each site into its own corpus"
  local extra=(); [ -n "$MAX_PAGES" ] && extra=(--max-pages "$MAX_PAGES")
  [ -n "$MAX_PAGES" ] && warn "trial mode: --max-pages $MAX_PAGES"
  for p in "${PIPELINES[@]}"; do
    step_done scrape "$p" && { ok "$p scrape already done (resume) — skipping"; continue; }
    local sid; sid="$(src_for "$p")"; local cp; cp="$(corpus_for "$p")"
    mkdir -p "$cp"
    say ""; say "${BOLD}$p${OFF}  <- $(site_for "$p")   corpus=$cp"
    if ( cd "$REPO_ROOT/Scraper" && CG_CORPUS="$cp" env -u UV_NO_SYNC uv run python run.py --source "$sid" "${extra[@]}" ) \
         2>&1 | tee -a "$LOG_DIR/scrape_$p.log" | tail -25 | tee -a "$LOG_DIR/main.log"; then
      ok "$p crawl finished  (log: $LOG_DIR/scrape_$p.log)"
      mark_done scrape "$p"
    else
      fail "$p crawl exited non-zero — see $LOG_DIR/scrape_$p.log"
    fi
  done
}

# ── ocr: scanned PDFs the crawler flagged (GAD especially) ──────────────────
stage_ocr() {
  head1 "OCR — produce the text for every scraped PDF"
  say "${DIM}The scraper stores PDFs raw and never reads them. This OCRs every one with the"
  say "engine: vlm (local GPU model server; Docling OCR was removed)."
  say "vlm: pages the garbage gate rejects are dropped and listed in <data>/ocr_quality.jsonl.${OFF}"
  say "${DIM}PDFs over --max-ocr-pages ($MAX_OCR_PAGES) are deferred to <data>/skipped_large_pdfs.jsonl${OFF}"
  for p in "${PIPELINES[@]}"; do
    step_done ocr "$p" && { ok "$p OCR already done (resume) — skipping"; continue; }
    local cp; cp="$(corpus_for "$p")"
    [ -f "$cp/manifest.jsonl" ] || { warn "$p: no corpus yet — run scrape first."; continue; }
    say ""; say "${BOLD}$p${OFF}  corpus=$cp"
    # OCR itself is idempotent (skips docs that already have structured.md), so a
    # resumed OCR picks up mid-corpus without redoing finished PDFs.
    if PIPELINE="$p" uv run python core/01_preprocessing/ocr_scanned.py --corpus "$cp" --max-pages "$MAX_OCR_PAGES" \
         2>&1 | tee -a "$LOG_DIR/ocr_$p.log" | tail -15 | tee -a "$LOG_DIR/main.log"; then
      ok "$p OCR finished  (log: $LOG_DIR/ocr_$p.log)"
      mark_done ocr "$p"
    else
      fail "$p OCR exited non-zero — see $LOG_DIR/ocr_$p.log"
    fi
  done
}

# ── ocr (round-robin): one PDF per site per cycle, capped at N most-recent ───
# For a demo we don't OCR whole corpora — we OCR the N most-recent PDFs of EACH
# site, interleaved, so all three bots gain documents together (if the run is cut
# short, every bot still has a comparable, showable set — not chips full and fg2
# empty). Everything else stays 'downloaded, unprocessed' (registered 'processing'
# by the earlier import, source openable in the panel).
#
# Mechanics: ocr_scanned.py --head N --limit 1 produces the next single undone PDF
# within each site's N-most-recent window and prints `RR produced=<k>`. We cycle the
# sites, doing one each, and re-import the site right after so its new doc flips
# 'processing' -> 'processed' live. A site that yields produced=0 is exhausted (its
# window is fully OCR'd, deferred, or failed); when all sites are exhausted, we stop.
stage_ocr_round_robin() {
  local cap="$PER_PIPELINE"
  head1 "OCR (round-robin) — up to $cap most-recent PDFs per site, interleaved"
  say "${DIM}One PDF per site per cycle; each flips to 'processed' in its panel as it lands."
  say "PDFs over --max-ocr-pages ($MAX_OCR_PAGES) are deferred; the rest stay 'downloaded,"
  say "unprocessed' (registered 'processing', source openable).${OFF}"
  # Round-robin OCRs ONE document per call. The vlm engine gets its speed from
  # keeping dozens of pages in flight across many documents; one 2-3 page document
  # at a time leaves the GPU mostly idle (several times slower overall).
  local eng="${STAGE2_ENGINE:-$(sed -n 's/^[[:space:]]*STAGE2_ENGINE[[:space:]]*=[[:space:]]*//p' "$REPO_ROOT/.env" 2>/dev/null | tail -1 | tr -d '\r"')}"
  if [ "$eng" = "vlm" ]; then
    warn "STAGE2_ENGINE=vlm with --per-pipeline: documents go to the GPU one at a time — much slower."
    warn "For the full corpus omit --per-pipeline (each site is OCR'd with all pages in parallel)."
  fi

  declare -A live; local active=0
  for p in "${PIPELINES[@]}"; do
    local cp; cp="$(corpus_for "$p")"
    if [ -f "$cp/manifest.jsonl" ]; then live[$p]=1; active=$((active+1))
    else warn "$p: no corpus yet — run scrape first."; live[$p]=0; fi
  done
  [ "$active" -eq 0 ] && { warn "no corpora to OCR."; return 0; }

  local cycle=0
  while [ "$active" -gt 0 ]; do
    cycle=$((cycle+1))
    for p in "${PIPELINES[@]}"; do
      [ "${live[$p]:-0}" = 1 ] || continue
      local cp; cp="$(corpus_for "$p")"
      local out k
      # capture full output, tee a short tail to the logs
      out="$(PIPELINE="$p" uv run python core/01_preprocessing/ocr_scanned.py --corpus "$cp" \
               --head "$cap" --limit 1 --max-pages "$MAX_OCR_PAGES" 2>&1)"
      printf '%s\n' "$out" >>"$LOG_DIR/ocr_$p.log"
      k="$(printf '%s\n' "$out" | sed -n 's/^RR produced=\([0-9]*\).*/\1/p' | tail -1)"
      k="${k:-0}"
      if [ "$k" -ge 1 ]; then
        printf '%s\n' "$out" | grep -E '^ +\[[0-9]' | tail -1 | tee -a "$LOG_DIR/main.log"
        import_pipeline "$p" quiet || fail "$p live re-import failed — see $LOG_DIR/import_$p.log"
      else
        # produced 0 -> nothing left in this site's window; retire it.
        live[$p]=0; active=$((active-1))
        ok "$p: OCR window complete (cap $cap) — $(printf '%s\n' "$out" | sed -n 's/^done: //p' | tail -1)"
      fi
    done
  done
  say ""; ok "round-robin OCR finished after $cycle cycle(s) across ${PIPELINES[*]}"
}

# ── import: corpus -> that pipeline's document registry ─────────────────────
# One pipeline's import, factored out so the round-robin OCR driver can re-run it
# after each doc it OCRs (reconciling that PDF from 'processing' to 'processed' so it
# flips live in the panel). `quiet` mode tees only to the per-pipeline log.
import_pipeline() {  # import_pipeline <pipeline> [quiet]
  local p="$1" quiet="${2:-}"
  local cp; cp="$(corpus_for "$p")"
  [ -f "$cp/manifest.jsonl" ] || { warn "$p: no corpus yet — run scrape first."; return 1; }
  local run_ok=0
  # The python exits non-zero when import_corpus reports ok=False (no corpus, …):
  # it used to print that and exit 0, so a failed import looked like a finished one.
  if [ "$quiet" = quiet ]; then
    CORPUS_PATH="$cp" PIPELINE="$p" uv run python -c \
      'import os,sys,json; sys.path.insert(0,"core"); import scrape_import as s; r = s.import_corpus(os.environ["CORPUS_PATH"]); print(json.dumps(r, default=str)[:2000]); sys.exit(0 if r.get("ok") else 1)' \
      >>"$LOG_DIR/import_$p.log" 2>&1 && run_ok=1
  else
    CORPUS_PATH="$cp" PIPELINE="$p" uv run python -c \
      'import os,sys,json; sys.path.insert(0,"core"); import scrape_import as s; r = s.import_corpus(os.environ["CORPUS_PATH"]); print(json.dumps(r, indent=2, default=str)[:4000]); sys.exit(0 if r.get("ok") else 1)' \
      2>&1 | tee -a "$LOG_DIR/import_$p.log" | tee -a "$LOG_DIR/main.log"
    [ "${PIPESTATUS[0]}" = 0 ] && run_ok=1
  fi
  [ "$run_ok" = 1 ]
}

stage_import() {
  head1 "IMPORT — register scraped docs (with provenance) for review"
  for p in "${PIPELINES[@]}"; do
    step_done import "$p" && { ok "$p import already done (resume) — skipping"; continue; }
    local cp; cp="$(corpus_for "$p")"
    [ -f "$cp/manifest.jsonl" ] || { warn "$p: no corpus yet — run scrape first."; continue; }
    say ""; say "${BOLD}$p${OFF}  <- $cp"
    if import_pipeline "$p"; then
      ok "$p import finished"
      mark_done import "$p"
    else
      fail "$p import exited non-zero — see $LOG_DIR/import_$p.log"
      IMPORT_FAILED=1
    fi
  done
}

# ── report: what landed, and what failed ────────────────────────────────────
stage_report() {
  head1 "REPORT — corpus outcomes, failures, and registry counts"
  for p in "${PIPELINES[@]}"; do
    local cp; cp="$(corpus_for "$p")"
    say ""; say "${BOLD}───── $p ─────${OFF}"
    if [ -f "$cp/manifest.jsonl" ]; then
      ( cd "$REPO_ROOT/Scraper" && CG_CORPUS="$cp" env -u UV_NO_SYNC uv run python inspect_corpus.py summary ) 2>&1 | tee -a "$LOG_DIR/main.log"
      ( cd "$REPO_ROOT/Scraper" && CG_CORPUS="$cp" env -u UV_NO_SYNC uv run python inspect_corpus.py kinds )   2>&1 | tee -a "$LOG_DIR/main.log"
      ( cd "$REPO_ROOT/Scraper" && CG_CORPUS="$cp" env -u UV_NO_SYNC uv run python inspect_corpus.py failures --limit 5 ) 2>&1 \
        | tail -40 | tee -a "$LOG_DIR/main.log"
    else
      warn "no corpus at $cp"
    fi
    local reg="$DATA_DIR/$p/documents.json"
    if [ -f "$reg" ]; then
      REG="$reg" uv run python -c '
import json,os,collections
d=json.load(open(os.environ["REG"],encoding="utf-8"))
d=d if isinstance(d,list) else d.get("documents",[])
c=collections.Counter("verified" if x.get("verified") else (x.get("status") or "?") for x in d)
print(f"  registry: {len(d)} docs  " + "  ".join(f"{k}={v}" for k,v in c.most_common()))' \
        2>&1 | tee -a "$LOG_DIR/main.log"
    else
      say "  registry: (none yet)"
    fi
    # Large PDFs deferred by the page budget — resolve DATA_ROOT via pipeline_config
    # so it is correct whether data lives in-repo or under RAG_DATA_ROOT.
    PIPELINE="$p" uv run python -c '
import sys,json; sys.path.insert(0,"core"); import pipeline_config as pc
f = pc.DATA_ROOT / "skipped_large_pdfs.jsonl"
if f.exists():
    rows=[json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"  deferred (too many pages): {len(rows)}  -> {f}")
    for r in rows[:5]:
        print("     %sp  %s" % (r.get("pages"), r.get("url") or r.get("urlhash")))
else:
    print("  deferred (too many pages): 0")' 2>&1 | tee -a "$LOG_DIR/main.log"
  done
}

# ── reset-state: forget resume markers so the next run starts clean ──────────
stage_reset_state() {
  head1 "RESET-STATE — clear resume markers"
  rm -f "$STATE_DIR"/*.done 2>/dev/null
  ok "cleared $STATE_DIR (next run without --resume starts fresh)"
}

# ── run the requested stages, in dependency order ───────────────────────────
say "${BOLD}CHiPS-RAG ingest${OFF}  run $TS  pipelines: ${PIPELINES[*]}"
say "logs -> $LOG_DIR"
[ "$RESUME" = "1" ] && say "${BOLD}resume mode${OFF}: completed steps in $STATE_DIR will be skipped"

# Guard the classic cron footgun: --resume in an unattended run skips every step
# whose marker already exists, so after the FIRST successful run a scheduled job
# would silently do nothing new. A cron wants a plain (non-resume) run.
if [ "$RESUME" = "1" ] && [ "$INTERACTIVE" = "0" ]; then
  warn "--resume + non-interactive (cron?) — after the first run this skips ALL stages"
  warn "and picks up nothing new. For a schedule, drop --resume (use plain --keep-data)."
fi

# reset-state is dispatched explicitly (not via has_stage, which `all` would match)
# and runs before the env check so it works even when the check would fail.
RESET_ONLY=0
for s in "${STAGES[@]}"; do [ "$s" = reset-state ] && { stage_reset_state; RESET_ONLY=1; }; done
for s in "${STAGES[@]}"; do case "$s" in reset-state) ;; *) RESET_ONLY=0 ;; esac; done
[ "$RESET_ONLY" = "1" ] && exit 0

stage_check
if [ ${#FAILURES[@]} -gt 0 ]; then
  err "Environment check failed — fix the above before ingesting."
  printf '  - %s\n' "${FAILURES[@]}"
  exit 1
fi

# Take the single-run lock only when a data-producing stage is in scope. Read-only
# runs (check/verify/report alone) don't touch data, so they never block or wait.
if has_stage wipe || has_stage scrape || has_stage ocr || has_stage import; then
  acquire_lock
fi

has_stage wipe   && stage_wipe
has_stage verify && stage_verify
STOPPED=0
# Scrape/OCR/import never open data/<p>/db (only the app does, on verify), so the
# app CAN stay up during them — pass --keep-stack to keep serving + verify live.
# WIPE is different: it deletes db/, which the running app locks, so wipe always
# stops the stack itself regardless of this flag.
if { has_stage scrape || has_stage ocr || has_stage import; } && [ "$KEEP_STACK" = "0" ]; then
  stack stop; STOPPED=1; ok "stack stopped for ingest (frees CPU + the Qdrant lock)"
elif [ "$KEEP_STACK" = "1" ]; then
  warn "--keep-stack: leaving the app running during ingest (expect CPU contention with OCR)"
  # WIPE stopped the stack to release the Qdrant lock while it deleted db/. With
  # --keep-stack the operator wants to watch docs land, so bring it back up now (the
  # dbs were re-created empty) before scrape/import/ocr.
  if has_stage wipe && [ "$KEEP_DATA" = "0" ]; then
    stack start; ok "stack restarted after wipe (--keep-stack) — panels will fill live"
  fi
fi
has_stage scrape && stage_scrape
# Import BEFORE ocr: registering scraped docs first makes them appear in the
# Documents panel immediately — web pages as 'processed', PDFs as 'processing' with
# their source openable — instead of only after the whole OCR pass. ocr then flips
# each PDF to 'processed' live as its text lands (scrape_import is reconciling, so
# order is safe either way).
has_stage import && stage_import
# --per-pipeline N switches OCR to the round-robin, capped-at-N-most-recent driver
# (one PDF per site per cycle). Without it, OCR does each corpus in full, in turn.
if has_stage ocr; then
  if [ -n "$PER_PIPELINE" ]; then stage_ocr_round_robin; else stage_ocr; fi
fi
# `all` matches has_stage for every name, so this also covers the end-of-run report.
has_stage report && stage_report

# Only restart what we stopped — a read-only `check`/`report` run must not start
# a stack the operator deliberately had down.
if [ "$STOPPED" = "1" ] && [ "$NO_RESTART" = "0" ]; then
  stack start; ok "stack restarted"
fi

head1 "DONE"
if [ ${#FAILURES[@]} -gt 0 ]; then
  err "${#FAILURES[@]} problem(s):"
  printf '  - %s\n' "${FAILURES[@]}" | tee -a "$LOG_DIR/main.log"
else
  ok "no stage reported an error"
fi
say ""
say "Next: open the UI, review each pipeline's Documents panel, and VERIFY —"
say "only verified documents are embedded into the RAG."
say "Debug a crawl:  cd Scraper && CG_CORPUS=$CORPUS_BASE/<p> uv run python inspect_corpus.py failures"
say "Full logs:      $LOG_DIR"
# A failed import must fail the run: callers (deploy/gpu-vm.sh) go on to metadata and
# the search index, which would quietly cover only the documents registered before.
[ "${IMPORT_FAILED:-0}" = 0 ] || exit 1
