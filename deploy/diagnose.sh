#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — READ-ONLY diagnostics. Changes nothing. Prints system, data
#  registry, pm2 and nginx state so you can screenshot it back for debugging.
#
#  Run from the repo root:   bash deploy/diagnose.sh
#  (nginx section needs root; it'll use sudo and may prompt for your password.)
# ============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

sec() { printf '\n========== %s ==========\n' "$1"; }

sec "VERSIONS / GIT"
echo "node : $(node --version 2>/dev/null || echo n/a)"
echo "uv   : $(uv --version 2>/dev/null || echo n/a)"
echo "git  : $(git rev-parse --short HEAD 2>/dev/null) on $(git rev-parse --abbrev-ref HEAD 2>/dev/null)"

sec ".env (safe vars shown; secrets only as set/unset)"
if [[ -f .env ]]; then
    for k in RAG_DATA_ROOT NODE_ENV COOKIE_INSECURE LOGIN_URL PIPELINE_PUBLIC_URL AUTO_LAUNCH_PIPELINES; do
        v="$(grep -E "^[[:space:]]*$k[[:space:]]*=" .env | tail -n1 | cut -d= -f2- || true)"
        printf '  %-22s = %s\n' "$k" "${v:-<unset>}"
    done
    for k in JWT_SECRET GAD_SESSION_SECRET SARVAM_API_KEY_CHIPS SARVAM_API_KEY_FG SARVAM_API_KEY_FG2 GAD_ADMIN_PASSWORD; do
        if grep -qE "^[[:space:]]*$k[[:space:]]*=.+" .env; then printf '  %-22s = <set>\n' "$k"; else printf '  %-22s = <unset>\n' "$k"; fi
    done
else
    echo "  NO .env FILE at $REPO_ROOT/.env"
fi

sec "DATA REGISTRY vs DISK (per pipeline)"
# Resolve paths the SAME way the app does: load .env, then import pipeline_config
# per pipeline. This shows whether documents.json exists at the root the app uses
# and how many docs are registered vs how many files are physically present.
uv run python - <<'PY'
import os, sys, json
from pathlib import Path
sys.path.insert(0, 'core')
try:
    from dotenv import load_dotenv          # match the app: .env drives RAG_DATA_ROOT
    load_dotenv(Path('.env'))
except Exception as e:
    print("  (dotenv not loaded:", e, "— RAG_DATA_ROOT may differ from the running app)")
names = list(json.loads(Path('pipelines.json').read_text(encoding='utf-8')).keys())
for name in names:
    os.environ['PIPELINE'] = name
    for m in ('pipeline_config', 'doc_registry'):
        sys.modules.pop(m, None)
    import pipeline_config as pc
    reg = pc.DATA_ROOT / 'documents.json'
    print(f"\n[{name}] DATA_ROOT = {pc.DATA_ROOT}  (exists={pc.DATA_ROOT.exists()})")
    if reg.exists():
        try:
            docs = json.loads(reg.read_text(encoding='utf-8')).get('documents', [])
            print(f"   documents.json : {len(docs)} registered")
            for d in docs[:3]:
                print(f"      - id={d.get('id')} status={d.get('status')} verified={d.get('verified')} pdf={d.get('pdf_path')}")
        except Exception as e:
            print("   documents.json : UNREADABLE —", e)
    else:
        print("   documents.json : MISSING")
    for f in ('input_pdfs', 'used_files', 'stage2', 'chunks', 'db'):
        p = getattr(pc.paths, f)
        print(f"   {f:11s} on disk = " + (str(len(list(p.glob('*')))) if p.exists() else 'NO DIR'))
PY

sec "PM2 PROCESSES"
if command -v pm2 >/dev/null 2>&1; then
    pm2 list 2>/dev/null || echo "  pm2 present but list failed"
else
    echo "  pm2 not found on PATH (install once with: npm install -g pm2)"
fi

sec "PIPELINE PORTS (loopback)"
for p in 3000 3001 3002 3003 5001 5002 5003; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:$p/" 2>/dev/null || echo '---')"
    printf '  :%s -> %s\n' "$p" "$code"
done

sec "NGINX (server blocks + fg2 redirect)"
if command -v nginx >/dev/null 2>&1; then
    echo "  server_name / default_server / pipeline locations:"
    sudo nginx -T 2>/dev/null | grep -nE 'server_name|default_server|location /pipeline' | sed 's/^/    /' || echo "    (nginx -T failed — run the script with sudo?)"
    echo "  fg2 sub-path redirect (want /pipeline/fg2/login):"
    loc="$(curl -sD - -o /dev/null -H 'Accept: text/html' http://127.0.0.1/pipeline/fg2/ 2>/dev/null | grep -i '^location' || true)"
    echo "    ${loc:-<none — nginx or fg2 down>}"
else
    echo "  nginx not installed"
fi

echo; echo "========== END OF DIAGNOSTICS =========="
