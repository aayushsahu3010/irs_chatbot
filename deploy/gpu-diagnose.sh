#!/usr/bin/env bash
# Read-only GPU chat diagnostics. Upload with:
#   bash deploy/report.sh 'bash deploy/gpu-diagnose.sh'
# Also works via `git show FETCH_HEAD:deploy/gpu-diagnose.sh | bash` so an
# outdated VM checkout can report its actual state without switching branches.
set -uo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)" || exit 1
cd "$REPO_ROOT" || exit 1

section() { printf '\n=== %s ===\n' "$1"; }

section "Checked-out code"
git log -1 --oneline
git branch --show-current
if git merge-base --is-ancestor 8003df762e01551dc7ed542ec6853cb3ab5f8f45 HEAD 2>/dev/null; then
    echo "GPU configuration fix is present in this checkout."
else
    echo "GPU configuration fix is NOT present in this checkout."
fi
grep -n 'LLM_PROVIDER' core/04_embeddings_and_kg/scripts/rag_pipeline.py || true

section "Saved provider (no keys/passwords)"
if [[ -f .env ]]; then
    grep -E '^[[:space:]]*(LLM_PROVIDER|LLM_BASE_URL)[[:space:]]*=' .env |
        sed -E 's#(https?://)[^/@[:space:]]+@#\1[redacted]@#g' || true
else
    echo "No root .env found."
fi

section "PM2 process state"
if command -v pm2 >/dev/null 2>&1; then
    pm2 list
    # Show PM2's actual working directory without dumping its secret environment.
    pm2 jlist 2>/dev/null | node -e '
        let input = "";
        process.stdin.on("data", chunk => input += chunk);
        process.stdin.on("end", () => {
            try {
                for (const app of JSON.parse(input)) {
                    if (app.name !== "chips-rag") continue;
                    console.log(JSON.stringify({name: app.name, pid: app.pid,
                        cwd: app.pm2_env.pm_cwd, script: app.pm2_env.pm_exec_path,
                        status: app.pm2_env.status}, null, 2));
                }
            } catch (_) { console.log("Could not parse PM2 process state."); }
        });
    '
else
    echo "PM2 is not on PATH."
fi

section "Running Python backends"
pids="$(pgrep -f '[p]ython.*app.py' || true)"
if [[ -z "$pids" ]]; then
    echo "No Python app.py backend found."
fi
for pid in $pids; do
    echo "PID: $pid"
    printf 'Working directory: '
    readlink "/proc/$pid/cwd" || true
    # Only allowlisted variables; never dump the full process environment.
    if [[ -r "/proc/$pid/environ" ]]; then
        tr '\0' '\n' < "/proc/$pid/environ" |
            grep -E '^(PIPELINE|LLM_PROVIDER|LLM_BASE_URL)=' |
            sed -E 's#(https?://)[^/@[:space:]]+@#\1[redacted]@#g' || true
    else
        echo "Cannot read backend environment as this user."
    fi
done

section "GPU tunnel at configured production address"
curl -sS --fail --max-time 10 http://127.0.0.1:8000/v1/models
printf '\n'

section "Backend health"
for port in 5001 5002 5003; do
    printf 'Port %s: ' "$port"
    curl -sS -o /dev/null -w 'HTTP %{http_code}\n' --max-time 3 "http://127.0.0.1:$port/api/health" || true
done

section "Recent routing and errors"
for pipeline in chips fg fg2; do
    echo "Pipeline: $pipeline"
    log="core/05_webui/flask-$pipeline.log"
    if [[ -f "$log" ]]; then
        # Include routing and exception lines rather than arbitrary log content.
        tail -n 300 "$log" |
            grep -E '\[llm-(request|response|error|budget)\]|^LLMError:|^Traceback |^[A-Za-z_.]*(Error|Exception):|pipeline_initialized|POST /api/(query|chat|init)' |
            sed -E 's/(Bearer)[[:space:]]+[^[:space:]"[:cntrl:]]+/\1 [redacted]/g; s/sk[-_][A-Za-z0-9_-]+/[redacted]/g' || true
    else
        echo "Log is missing: $log"
    fi
done

section "End of GPU diagnostics"
