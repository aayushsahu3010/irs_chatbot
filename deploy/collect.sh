#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — the current thing Claude wants to inspect on the VM. Read-only
#  (it may install the py-spy tool once, to ~/.local/bin, to read a stuck stack).
#  Operator runs `bash deploy/report.sh` (runs this, pushes output over git).
#
#  THIS ROUND: why pass 1 stalled overnight. From 18:50 to 00:20 UTC almost no
#  document finished, then 65 finished at once with 13,800 s each, and the GPU sat
#  at 0 %. So: what every thread of the OCR process is doing right now (py-spy),
#  what the processes around it wait on (tee into the log, the tmux pane), whether
#  the data mount answers, kernel messages, and a 30-minute timeline of the night
#  from the documents finished and from the OCR server's own load lines.
#  No secrets: from .env only the named non-secret OCR/LLM settings are shown.
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -d .storage ] && source deploy/storage-env.sh 2>/dev/null

section() { printf '\n==================== %s ====================\n' "$1"; }
PY=.venv/bin/python; [ -x "$PY" ] || PY="uv run python"

section "code"
git log -1 --oneline; git status --short | head -20
date -u '+now: %Y-%m-%d %H:%M:%S UTC'

section "gpu-vm status"
timeout 120 bash deploy/gpu-vm.sh status 2>&1 | sed 's/\x1b\[[0-9;]*m//g'

section "the tmux screen (last lines)"
if tmux has-session -t rag 2>/dev/null; then
    tmux capture-pane -p -t rag -S -200 | sed 's/\x1b\[[0-9;]*m//g' | grep -v '^\s*$' | tail -25
    echo "--- pane mode (1 = scrolled up / copy mode):"
    tmux display-message -p -t rag '#{pane_in_mode} #{pane_tty} #{pane_pid} dead=#{pane_dead}'
else
    echo "no tmux session 'rag' (closed)"
fi

# ── the OCR process and the processes around it ─────────────────────────────
OCR_PIDS=()
for pid in $(pgrep -f 'core/01_preprocessing/ocr_scanned.py' 2>/dev/null); do
    case "$(readlink /proc/$pid/exe 2>/dev/null)" in *python*) OCR_PIDS+=("$pid");; esac
done

section "STALL CHECK 1: processes (state, kernel wait channel, cpu time)"
pgrep -af 'ocr_scanned.py|gpu-vm.sh|tee -a' 2>/dev/null | cut -c1-200
echo
for pid in $(pgrep -f 'ocr_scanned.py|gpu-vm.sh|tee -a' 2>/dev/null); do
    ps -o pid=,ppid=,stat=,wchan:28=,etime=,time=,pcpu=,rss=,nlwp=,comm= -p "$pid" 2>/dev/null
done
echo "(columns: pid ppid state wchan elapsed cputime %cpu rss_kb threads command)"
echo "(state D = stuck in the kernel, usually on disk/network I/O; T = stopped; S = sleeping)"

for pid in "${OCR_PIDS[@]}"; do
    section "STALL CHECK 2: OCR python pid $pid — threads by state and wait channel"
    ps -L -o stat=,wchan:28= -p "$pid" 2>/dev/null | sort | uniq -c | sort -nr | head -12
    echo "--- busiest threads:"
    ps -L -o tid=,stat=,pcpu=,time=,wchan:28= -p "$pid" 2>/dev/null | sort -k3 -nr | head -5
    echo "--- cpu seconds and bytes read/written over 10 s (is it doing anything?):"
    t1=$(awk '{print $14+$15}' /proc/$pid/stat 2>/dev/null); io1=$(grep -E '^(rchar|wchar)' /proc/$pid/io 2>/dev/null | tr '\n' ' ')
    sleep 10
    t2=$(awk '{print $14+$15}' /proc/$pid/stat 2>/dev/null); io2=$(grep -E '^(rchar|wchar)' /proc/$pid/io 2>/dev/null | tr '\n' ' ')
    echo "cpu ticks: $t1 -> $t2 (100 ticks = 1 cpu-second)"
    echo "io before: $io1"; echo "io after : $io2"
    echo "--- files it has open (PDFs, logs, pipes):"
    ls -l /proc/$pid/fd 2>/dev/null | awk '{print $NF}' | grep -vE '^(socket|anon_inode):' | sort | uniq -c | sort -nr | head -20
    echo "--- sockets open: $(ls -l /proc/$pid/fd 2>/dev/null | grep -c socket:)"
    grep -E '^(State|Threads|VmRSS|VmSwap|SigBlk|SigIgn|SigCgt)' /proc/$pid/status 2>/dev/null
done
[ ${#OCR_PIDS[@]} -eq 0 ] && echo "no OCR python process running"

section "STALL CHECK 3: py-spy — the Python stack of every thread in the OCR process"
PYSPY="$(command -v py-spy 2>/dev/null || true)"
[ -z "$PYSPY" ] && [ -x "$HOME/.local/bin/py-spy" ] && PYSPY="$HOME/.local/bin/py-spy"
if [ -z "$PYSPY" ] && [ ${#OCR_PIDS[@]} -gt 0 ]; then
    echo "installing py-spy (uv tool install py-spy) ..."
    timeout 180 uv tool install py-spy >/dev/null 2>&1
    [ -x "$HOME/.local/bin/py-spy" ] && PYSPY="$HOME/.local/bin/py-spy"
fi
echo "ptrace_scope: $(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null)"
for pid in "${OCR_PIDS[@]}"; do
    [ -z "$PYSPY" ] && { echo "py-spy not available"; break; }
    DUMP="$(mktemp)"; LDUMP="$(mktemp)"
    if timeout 60 sudo -n "$PYSPY" dump --pid "$pid" > "$DUMP" 2>&1; then how="sudo"
    elif timeout 60 "$PYSPY" dump --pid "$pid" > "$DUMP" 2>&1; then how="no sudo"
    else how="FAILED"; fi
    echo "py-spy dump pid $pid ($how)"
    [ "$how" = "sudo" ] && timeout 90 sudo -n "$PYSPY" dump --locals --pid "$pid" > "$LDUMP" 2>&1
    [ "$how" = "no sudo" ] && timeout 90 "$PYSPY" dump --locals --pid "$pid" > "$LDUMP" 2>&1
    $PY - "$DUMP" "$LDUMP" <<'PY'
import collections, re, sys
def threads(path):
    out, cur = [], None
    for ln in open(path, encoding="utf-8", errors="replace"):
        ln = ln.rstrip("\n")
        if ln.startswith("Thread "):
            cur = [ln]; out.append(cur)
        elif cur is not None:
            cur.append(ln)
    return out
plain = threads(sys.argv[1])
if not plain:
    print(open(sys.argv[1], encoding="utf-8", errors="replace").read()[:3000]); sys.exit()
print(f"{len(plain)} threads")
groups = collections.OrderedDict()
for t in plain:
    frames = tuple(l.strip() for l in t[1:] if l.strip())
    if "MainThread" in t[0]:
        print("\n" + "\n".join(t))
        continue
    sig = tuple(re.sub(r"\s*\(.*?:\d+\)$", "", f) for f in frames)
    groups.setdefault(sig, []).append(t)
for sig, ts in groups.items():
    print(f"\n×{len(ts)} worker thread(s) like this:")
    print("\n".join(ts[0]))
# with locals: the main thread and any thread rendering / opening / writing a document
pick = [t for t in threads(sys.argv[2]) if "MainThread" in t[0] or any(
    k in "\n".join(t) for k in ("render_upright", "page_count", "write_document", "patch_document"))]
pick.sort(key=lambda t: (0 if "MainThread" in t[0] else 1 if "(active" in t[0] else 2))
for t in pick[:6]:
    print("\n--- with locals:")
    for l in t[:160]:
        print(l[:220])
PY
    rm -f "$DUMP" "$LDUMP"
done

section "STALL CHECK 4: kernel messages (hung tasks, storage, OOM)"
{ sudo -n journalctl -k --since "-20h" --no-pager 2>/dev/null || sudo -n dmesg -T 2>/dev/null || dmesg -T 2>/dev/null; } \
    | grep -iE 'hung|blocked for more than|fuse|nfs|cifs|smb|lustre|ceph|oom|killed process|i/o error|timed out|not responding' \
    | tail -30 || echo "(none, or no permission to read kernel messages)"

section "STALL CHECK 5: the data mount — what it is and whether it answers"
findmnt -T . -o TARGET,SOURCE,FSTYPE,OPTIONS 2>/dev/null | cut -c1-240
echo "--- local disks:"
df -hT / /tmp 2>/dev/null; lsblk -d -o NAME,SIZE,TYPE,MODEL 2>/dev/null | head -12
echo "--- timings (each with a 60 s limit):"
t() {
    local s=$(date +%s%N); timeout 60 bash -c "$1" >/dev/null 2>&1; local rc=$?
    printf '  %-48s %7d ms%s\n' "$2" "$(( ($(date +%s%N) - s) / 1000000 ))" "$([ $rc -eq 124 ] && echo '  TIMED OUT')"
}
t "ls data/fg2/stage2 | wc -l" "list data/fg2/stage2"
PDF="$(ls data/scrapped_data/fg2/raw/*/*.pdf 2>/dev/null | sed -n 2000p)"
[ -n "$PDF" ] && t "cat '$PDF'" "read a raw PDF ($(du -h "$PDF" | cut -f1))"
t "tail -c 100000 data/fg2/ocr_quality.jsonl" "read the end of ocr_quality.jsonl"
mkdir -p .storage/tmp
t "dd if=/dev/zero of=.storage/tmp/probe bs=1M count=64 conv=fsync; rm -f .storage/tmp/probe" "write 64 MB + fsync on the data mount"
t "dd if=/dev/zero of=/tmp/probe bs=1M count=64 conv=fsync; rm -f /tmp/probe" "write 64 MB + fsync on local /tmp"
echo "--- memory and load:"
free -g; uptime
vmstat 1 3 2>/dev/null

section "TIMELINE: documents finished per 30 min (UTC), from data/<bot>/ocr_quality.jsonl"
$PY - <<'PY'
import json, glob, datetime as dt, collections, statistics, pathlib
rows = []
for f in glob.glob("data/*/ocr_quality.jsonl"):
    bot = pathlib.Path(f).parts[1]
    for ln in open(f, encoding="utf-8"):
        try:
            r = json.loads(ln)
            rows.append((bot, dt.datetime.fromisoformat(r["at"]), r.get("pages", 0), r.get("seconds") or 0, r.get("uhash"), r.get("status")))
        except Exception:
            pass
since = dt.datetime(2026, 10, 10, 11, 0, tzinfo=dt.timezone.utc)
b = collections.defaultdict(list)
for r in rows:
    if r[1] >= since:
        k = r[1].replace(minute=r[1].minute // 30 * 30, second=0, microsecond=0)
        b[k].append(r)
start, now = since, dt.datetime.now(dt.timezone.utc)
print("slot (UTC)      docs  pages   median s   max s")
while start <= now:
    w = b.get(start, [])
    secs = [r[3] for r in w]
    print(f"{start:%m-%d %H:%M}  {len(w):6d} {sum(r[2] for r in w):6d}   "
          f"{(statistics.median(secs) if secs else 0):8.0f} {(max(secs) if secs else 0):7.0f}")
    start += dt.timedelta(minutes=30)
slow = sorted((r for r in rows if r[3] > 1800), key=lambda r: r[1])
print(f"\n{len(slow)} document(s) that took more than 30 min (finished at, seconds, pages, started at):")
for r in slow[:80]:
    print(f"  {r[0]:5s} {r[4]}  {r[1]:%m-%d %H:%M:%S}  {r[3]:7.0f}s  {r[2]:4d}p  started {(r[1] - dt.timedelta(seconds=r[3])):%m-%d %H:%M:%S}  {r[5]}")
PY

section "TIMELINE: OCR server load per 30 min (from its log; no lines = nothing to do)"
$PY - <<'PY'
import re, collections
pat = re.compile(r"(\d\d)-(\d\d) (\d\d):(\d\d):\d\d.*?Avg generation throughput: ([\d.]+) tokens/s, Running: (\d+) reqs, Waiting: (\d+) reqs, GPU KV cache usage: ([\d.]+)%")
b = collections.defaultdict(list)
try:
    for ln in open("logs/gpu-vm/ocr-primary.log", encoding="utf-8", errors="replace"):
        m = pat.search(ln)
        if m:
            mo, d, h, mi = (int(x) for x in m.groups()[:4])
            if (mo, d) >= (10, 10) and (mo, d, h) >= (10, 10, 11):
                b[(mo, d, h, mi // 30 * 30)].append(tuple(float(x) for x in m.groups()[4:]))
except OSError as e:
    print(e)
print("slot (UTC?)  lines  gen tok/s  running  waiting  KV %")
for k in sorted(b):
    v = b[k]; n = len(v)
    print(f"{k[0]:02d}-{k[1]:02d} {k[2]:02d}:{k[3]:02d}  {n:5d}  {sum(x[0] for x in v)/n:9.0f}  {sum(x[1] for x in v)/n:7.1f}  {sum(x[2] for x in v)/n:7.1f}  {sum(x[3] for x in v)/n:5.1f}")
PY
echo "--- errors / warnings / preemption in the OCR server log (last 15):"
grep -iE 'error|warn|preempt|abort|timeout|exception' logs/gpu-vm/ocr-primary.log 2>/dev/null | grep -v 'Engine 000' | tail -15 | cut -c1-300
echo "--- the OCR log: outcomes so far this run"
grep -cE ': OCR (ok|partial)' logs/gpu-vm/ocr-pass1.log 2>/dev/null | sed 's/^/  read: /'
grep -c 'ENGINE ERROR' logs/gpu-vm/ocr-pass1.log 2>/dev/null | sed 's/^/  engine errors: /'
grep -c 'OCR request failed' logs/gpu-vm/ocr-pass1.log 2>/dev/null | sed 's/^/  request retries (timeouts, server errors): /'
grep 'OCR request failed' logs/gpu-vm/ocr-pass1.log 2>/dev/null | tail -3 | cut -c1-220
grep -E 'ENGINE ERROR|Traceback|Error' logs/gpu-vm/ocr-pass1.log 2>/dev/null | tail -8 | cut -c1-300
echo "--- the OCR log: last 12 lines (may be ahead of the tmux screen)"
tail -12 logs/gpu-vm/ocr-pass1.log 2>/dev/null | cut -c1-200

section "the stall watchdog: thread stacks written when no page finished for 15 min (/tmp/ocr-stall-stacks.log)"
if [ -f /tmp/ocr-stall-stacks.log ]; then
    grep -c '^# armed' /tmp/ocr-stall-stacks.log | sed 's/^/runs armed: /'
    tail -200 /tmp/ocr-stall-stacks.log
else
    echo "no watchdog log yet (it starts with the next OCR start)"
fi

section "pages the orientation check thinks need turning (NOT turned; read as printed)"
$PY scripts/turn_review.py --thumbs 40 2>&1 | head -2000

section "GAD bot: follow-up rewrites and catalogue (from the live test, 2026-10-12)"
echo "--- follow-up questions as the bot understood them (flask-fg2.log):"
grep -hE "follow-up" core/05_webui/flask-fg2.log 2>/dev/null | tail -8 | cut -c1-260
echo "--- what the catalogue gives the model for 'latest circulars':"
PIPELINE=fg2 $PY - <<'PY' 2>&1 | head -40
import sys
sys.path.insert(0, "core")
import catalogue, pipeline_config as pc, json
q = "सामान्य प्रशासन विभाग के नवीनतम परिपत्र कौन से हैं?"
recs = catalogue.records(pc.DATA_ROOT)
allr = json.loads((pc.DATA_ROOT / "doc_metadata.json").read_text(encoding="utf-8"))["documents"]
print(f"records: {len(allr)} in doc_metadata.json, {len(recs)} listed (indexed)")
print(catalogue.answer(q, pc.DATA_ROOT) or "NONE")
PY

section "search index server (Qdrant on :6333)"
$PY - <<'PY'
import json, urllib.request
def get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:6333{path}", timeout=10) as r:
        return json.load(r)
try:
    print("version", get("/").get("version"))
except Exception:
    print("not running (it starts with the index / serve phases)")
    raise SystemExit
for c in get("/collections")["result"]["collections"]:
    r = get(f"/collections/{c['name']}")["result"]
    print(f"  {c['name']}: {r.get('points_count')} points, status {r.get('status')}, "
          f"indexes {sorted((r.get('payload_schema') or {}).keys())}")
PY
grep -E " (ERROR|WARN) " logs/gpu-vm/qdrant.log 2>/dev/null | tail -8 | cut -c1-300

section "OCR server load (last engine lines)"
grep "Engine 000" logs/gpu-vm/ocr-primary.log 2>/dev/null | tail -4 | cut -c1-260

section "GPU"
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu,power.draw --format=csv 2>&1

section ".env (non-secret OCR/LLM settings only)"
grep -E '^\s*(STAGE2_ENGINE|OCR_VLM_URL|OCR_VLM_MODEL|OCR_VLM_FALLBACK_URL|OCR_VLM_CONCURRENCY|OCR_VLM_DPI|OCR_VLM_MAX_SIDE|OCR_VLM_TIMEOUT|RAG_DATA_ROOT)\s*=' .env 2>/dev/null
