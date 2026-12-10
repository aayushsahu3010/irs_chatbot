#!/usr/bin/env bash
# Collect existing Ubuntu/Linux utilization records; upload through report.sh.
# No services, models, monitoring settings or packages are changed.
set -euo pipefail
umask 077
export LC_ALL=C S_TIME_FORMAT=ISO S_COLORS=never

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PUSH=1
GPU_LOGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --local-only) PUSH=0; shift ;;
        --gpu-log)
            [[ $# -ge 2 ]] || { echo "--gpu-log requires a CSV path." >&2; exit 2; }
            GPU_LOGS+=("$2"); shift 2 ;;
        -h|--help)
            echo "Usage: bash deploy/vm-usage-report.sh [--local-only] [--gpu-log /path/to/usage.csv]"
            echo "Default: collect a 30-calendar-day report and push its archive to vm-reports."
            exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
[[ "$(uname -s)" == Linux ]] || { echo "Run this on the Ubuntu GPU VM, not Windows." >&2; exit 1; }
for tool in date timeout find stat tar; do
    command -v "$tool" >/dev/null || { echo "Required command missing: $tool" >&2; exit 1; }
done

TS="$(date -u +%Y%m%d-%H%M%S)-$$"
START_DATE="$(date -d '29 days ago' +%F)"
END_DATE="$(date +%F)"
RUN_DIR="$REPO_ROOT/logs/vm-usage/$TS"
OUT="$RUN_DIR/vm_usage_last30days"
ARCHIVE="$RUN_DIR/vm-usage-last30days-$TS.tar.gz"
mkdir -p "$OUT/historical/sysstat" "$OUT/historical/gpu"
WORK="$(mktemp -d "$RUN_DIR/.work.XXXXXX")"
cleanup() { rm -f -- "$WORK/cpu.txt" "$WORK/data"; rmdir -- "$WORK" 2>/dev/null || true; }
trap cleanup EXIT

# A missing tool, unsupported GPU field or unrecorded sar metric is reported,
# rather than aborting collection or silently presenting it as zero usage.
capture() {
    local dest="$1"; shift
    {
        printf '$'; printf ' %q' "$@"; printf '\n\n'
        if timeout 30 "$@"; then :; else
            printf '\nUnavailable or failed (exit %s).\n' "$?"
        fi
    } >> "$dest" 2>&1
}

echo "Collecting VM usage: $START_DATE through $END_DATE (VM local dates)."
for cmd in 'date --iso-8601=seconds' hostname lscpu 'free -h' 'df -hT' lsblk uptime; do
    # These are fixed commands, with no user-provided shell input.
    read -r -a args <<< "$cmd"
    capture "$OUT/current_vm_status.txt" "${args[@]}"
done
capture "$OUT/current_activity.txt" vmstat 1 2
capture "$OUT/current_activity.txt" ip -s link
capture "$OUT/sysstat_files_on_disk.txt" ls -lh /var/log/sysstat/ /var/log/sa/
if command -v sar >/dev/null 2>&1; then
    capture "$OUT/current_activity.txt" sar -u -r -d -n DEV 1 1
fi

GPU_STATUS="nvidia-smi is not installed/on PATH; no GPU snapshot available."
if command -v nvidia-smi >/dev/null 2>&1; then
    if timeout 30 nvidia-smi > "$OUT/current_gpu_status.txt" 2>&1; then
        GPU_STATUS="GPU snapshot collected (current_gpu_status.txt)."
    else
        GPU_STATUS="nvidia-smi failed; see current_gpu_status.txt."
    fi
    if ! timeout 30 nvidia-smi \
        --query-gpu=timestamp,index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw \
        --format=csv > "$OUT/current_gpu_status.csv" 2> "$OUT/gpu_query_errors.txt"; then
        GPU_STATUS+=" CSV query failed; see gpu_query_errors.txt."
    fi
fi

INDEX="$OUT/historical/sysstat_files.tsv"
printf 'recorded_date\tcpu\tram\tdisk_io\tnetwork\tsource\n' > "$INDEX"
: > "$OUT/historical/sysstat_dates.txt"
HIST_FILES=0
SAR_STATUS="sar not installed/on PATH; existing binary history cannot be decoded."
declare -A SEEN_FILES=()
if command -v sar >/dev/null 2>&1; then
    SAR_STATUS="Only readable daily sysstat records with header dates inside the requested period are included."
    capture "$OUT/sysstat_version.txt" sar -V
    for folder in /var/log/sysstat /var/log/sa; do
        [[ -d "$folder" ]] || continue
        while IFS= read -r -d '' file; do
            base="$(basename -- "$file")"
            # saDD or saYYYYMMDD, optionally compressed; exclude sar text reports.
            [[ "$base" =~ ^sa([0-9]{2}|[0-9]{8})(\.(gz|xz|bz2))?$ ]] || continue
            if ! key="$(stat -c '%d:%i' -- "$file" 2>> "$OUT/discovery_errors.txt")"; then
                printf 'unknown\tstat_failed\t-\t-\t-\t%s\n' "$file" >> "$INDEX"
                continue
            fi
            [[ -z "${SEEN_FILES[$key]:-}" ]] || continue
            SEEN_FILES[$key]=1
            input="$file"
            if [[ "$base" == *.* ]]; then
                case "$base" in
                    *.gz) unzipper=gzip ;;
                    *.xz) unzipper=xz ;;
                    *.bz2) unzipper=bzip2 ;;
                esac
                # Bound decompression to 64 MiB per daily file.
                if ! timeout 30 "$unzipper" -cd -- "$file" 2>> "$OUT/discovery_errors.txt" |
                    head -c $((64 * 1024 * 1024 + 1)) > "$WORK/data"; then
                    printf 'unknown\tdecompression_failed\t-\t-\t-\t%s\n' "$file" >> "$INDEX"
                    continue
                fi
                if [[ $(stat -c %s -- "$WORK/data") -gt $((64 * 1024 * 1024)) ]]; then
                    printf 'unknown\tdecompressed_file_over_64MiB\t-\t-\t-\t%s\n' "$file" >> "$INDEX"
                    continue
                fi
                input="$WORK/data"
            fi
            cpu=ok
            timeout 30 sar -u -f "$input" > "$WORK/cpu.txt" 2>&1 || cpu=unavailable
            header="$(head -n 1 "$WORK/cpu.txt")"
            if [[ ! "$header" =~ ([0-9]{4}-[0-9]{2}-[0-9]{2}) ]]; then
                printf 'unknown\tunreadable_or_unknown_date\t-\t-\t-\t%s\n' "$file" >> "$INDEX"
                head -n 5 "$WORK/cpu.txt" >> "$OUT/discovery_errors.txt"
                continue
            fi
            day="${BASH_REMATCH[1]}"
            [[ "$day" < "$START_DATE" || "$day" > "$END_DATE" ]] && continue
            echo "Reading sysstat: $day ($file)"
            name="${day}_$(basename "$folder")_${base//./_}"
            cp -- "$WORK/cpu.txt" "$OUT/historical/sysstat/${name}_cpu.txt"
            statuses=("$cpu")
            for metric in ram disk_io network; do
                case "$metric" in
                    ram) flags=(-r) ;;
                    disk_io) flags=(-d) ;;
                    network) flags=(-n DEV) ;;
                esac
                status=ok
                timeout 30 sar "${flags[@]}" -f "$input" \
                    > "$OUT/historical/sysstat/${name}_${metric}.txt" 2>&1 || status=unavailable
                statuses+=("$status")
            done
            printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$day" "${statuses[@]}" "$file" >> "$INDEX"
            if [[ " ${statuses[*]} " == *" ok "* ]]; then
                HIST_FILES=$((HIST_FILES + 1))
                printf '%s\n' "$day" >> "$OUT/historical/sysstat_dates.txt"
            fi
        done < <(find "$folder/" -maxdepth 1 -type f -name 'sa[0-9]*' -print0 2>> "$OUT/discovery_errors.txt")
    done
fi
sort -u "$OUT/historical/sysstat_dates.txt" -o "$OUT/historical/sysstat_dates.txt"
HIST_DAYS="$(wc -l < "$OUT/historical/sysstat_dates.txt")"

# Discover names only. Do not upload arbitrary logs, application data or .env.
find "$HOME" /var/log -maxdepth 3 -type f \
    \( -iname '*gpu*.csv' -o -iname '*dcgm*.csv' -o -iname '*nvidia*.csv' \) \
    -mtime -30 -print > "$OUT/possible_gpu_history_files.txt" 2>> "$OUT/discovery_errors.txt" || true
[[ ! -f "$HOME/gpu_usage.csv" ]] || GPU_LOGS=("$HOME/gpu_usage.csv" "${GPU_LOGS[@]}")
printf 'status\tbytes\tarchive_file\tsource\n' > "$OUT/historical/gpu_files.tsv"
GPU_COUNT=0
GPU_BYTES=0
declare -A SEEN_GPU=()
for file in "${GPU_LOGS[@]}"; do
    if [[ ! -f "$file" || ! -r "$file" || -L "$file" || "$file" != *.[cC][sS][vV] ]]; then
        printf 'not_readable_regular_csv\t-\t-\t%s\n' "$file" >> "$OUT/historical/gpu_files.tsv"
        continue
    fi
    if ! key="$(stat -c '%d:%i' -- "$file" 2>> "$OUT/discovery_errors.txt")"; then
        printf 'stat_failed\t-\t-\t%s\n' "$file" >> "$OUT/historical/gpu_files.tsv"
        continue
    fi
    [[ -z "${SEEN_GPU[$key]:-}" ]] || continue
    SEEN_GPU[$key]=1
    if ! bytes="$(stat -c %s -- "$file" 2>> "$OUT/discovery_errors.txt")"; then
        printf 'stat_failed\t-\t-\t%s\n' "$file" >> "$OUT/historical/gpu_files.tsv"
        continue
    fi
    if [[ "$bytes" -gt $((16 * 1024 * 1024)) || $((GPU_BYTES + bytes)) -gt $((64 * 1024 * 1024)) ]]; then
        printf 'skipped_size_limit\t%s\t-\t%s\n' "$bytes" "$file" >> "$OUT/historical/gpu_files.tsv"
        continue
    fi
    GPU_COUNT=$((GPU_COUNT + 1))
    GPU_BYTES=$((GPU_BYTES + bytes))
    name="gpu-history-$GPU_COUNT.csv"
    # Copy exactly the size observed, even if an active logger keeps appending.
    if head -c "$bytes" -- "$file" > "$OUT/historical/gpu/$name" 2>> "$OUT/discovery_errors.txt"; then
        printf 'copied_as_recorded\t%s\t%s\t%s\n' "$bytes" "$name" "$file" >> "$OUT/historical/gpu_files.tsv"
    else
        rm -f -- "$OUT/historical/gpu/$name"
        GPU_COUNT=$((GPU_COUNT - 1))
        GPU_BYTES=$((GPU_BYTES - bytes))
        printf 'copy_failed\t%s\t-\t%s\n' "$bytes" "$file" >> "$OUT/historical/gpu_files.tsv"
    fi
done

cat > "$OUT/README.md" <<EOF
# GPU VM utilization report

- Generated: $(date --iso-8601=seconds)
- Host: $(hostname)
- Code: $(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)
- Requested period: $START_DATE 00:00 through report generation on $END_DATE, VM local time ($(date +%Z)).
- This means 30 calendar dates including today; today's records may be partial.
- Sysstat files with at least one readable metric: $HIST_FILES
- Distinct dates with at least one readable metric: $HIST_DAYS / 30
- GPU history CSV files copied: $GPU_COUNT
- GPU status: $GPU_STATUS

## What was found

$SAR_STATUS

See historical/sysstat_dates.txt for recorded dates and historical/sysstat_files.tsv
for availability of each metric per file. A recorded date does not imply complete
24-hour coverage. Missing records are unavailable, never treated as zero usage.
If no usable sysstat records exist, this report contains current snapshots only
plus any separately available GPU CSVs. Installing monitoring now cannot recover
unrecorded past usage.

## Files

- current_vm_status.txt: CPU specification, current RAM and filesystem capacity, block devices and uptime.
- current_activity.txt: short CPU/I/O sample and network counters; sar rates if installed. vmstat's first row is since boot.
- current_gpu_status.txt / .csv: current NVIDIA snapshot, not 30-day history.
- historical/sysstat/: CPU, RAM, disk I/O and network sar output for selected daily files (including daily averages).
- sysstat_files_on_disk.txt: existing log directory listing, even when sar is missing.
- historical/gpu/: existing CSV logs copied as recorded, WITHOUT assuming their schema, timezone, date range or completeness.
- historical/gpu_files.tsv: copied/skipped log inventory. CSVs are bounded to 16 MiB each and 64 MiB total.
- possible_gpu_history_files.txt: other candidate filenames modified within 30 days, NOT proof of historical coverage. These files are not automatically uploaded.
- discovery_errors.txt: permission, decoding or missing-command details, if any.

The standard HOME/gpu_usage.csv is included if readable and within size limits.
Use --gpu-log /path/to/usage.csv to include another known GPU metrics CSV.
Unknown CSV formats are not used to invent monthly averages or peaks; they may
include records outside the requested period. No provider billing hours/costs
can be derived from these VM snapshots.

## Download

After a successful push, select the vm-reports branch on GitHub, open
reports/artifacts/$(basename "$ARCHIVE"), and click Download raw file.
Extract with: tar -xzf $(basename "$ARCHIVE")

Only report files are uploaded. Application code, model files, secrets and chat
records are not collected. No model/service restart or monitoring change is made.
EOF

tar -czf "$ARCHIVE" -C "$RUN_DIR" vm_usage_last30days
cat "$OUT/README.md"
printf '\nLocal archive: %s\n' "$ARCHIVE"
ls -lh -- "$ARCHIVE"
if [[ "$PUSH" -eq 1 ]]; then
    printf -v cmd 'cat -- %q' "$OUT/README.md"
    bash "$REPO_ROOT/deploy/report.sh" --attach "$ARCHIVE" "$cmd"
else
    echo "Local-only mode: nothing pushed."
fi
