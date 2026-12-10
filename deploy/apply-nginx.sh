#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — reconcile nginx to the repo's single canonical config.
#
#  Run after every pull:   sudo bash deploy/apply-nginx.sh
#  App on another machine (the GPU VM) — this VM then only forwards; browsers never
#  reach the GPU VM directly:
#      sudo bash deploy/apply-nginx.sh --forward-to <gpu-vm-ip>
#          only the GPU VM's port 80 reachable from here: installs nginx-forward.conf
#          (the GPU VM runs its own nginx: plain `sudo bash deploy/apply-nginx.sh` there)
#      sudo bash deploy/apply-nginx.sh --upstream <gpu-vm-ip>
#          the GPU VM's ports 3000-3003 reachable from here: one nginx, this one
#  (or as part of:  git pull && sudo bash deploy/apply-nginx.sh && \
#                   pm2 restart ecosystem.config.js --update-env)
#
#  What it does, idempotently and SAFELY:
#    1. Backs up all of /etc/nginx to a timestamped tarball.
#    2. Removes any OLD/competing app site configs (files that proxy to the app
#       ports or define a /pipeline location) so none can shadow ours — plus the
#       distro's default site. It NEVER touches /etc/nginx/nginx.conf.
#    3. Installs deploy/nginx-subpath.conf as the one canonical config
#       (/etc/nginx/conf.d/rag.conf).
#    4. Runs `nginx -t`. Reloads ONLY if valid; on ANY failure it RESTORES the
#       backup and exits non-zero — so a broken edit can never take nginx down.
#    5. Verifies the fg2 sub-path redirect.
#
#  Safe to re-run as often as you like. This is the "so nothing breaks" script.
# ============================================================================
set -euo pipefail

# ── Resolve paths & require root (auto-elevates) ────────────────────────────
SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
REPO_ROOT="$(cd "$(dirname "$SELF")/.." && pwd)"
SRC="$REPO_ROOT/deploy/nginx-subpath.conf"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "==> Needs root; re-running with sudo..."
    exec sudo -E bash "$SELF" "$@"
fi

# The app runs on ANOTHER machine (e.g. the GPU VM) and this VM only forwards:
#   --forward-to <host>  browser -> this nginx -> <host>:80 (its own nginx) -> app
#   --upstream <host>    browser -> this nginx -> <host>:3000-3003 (the app itself)
UPSTREAM="127.0.0.1"
FORWARD=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --upstream) UPSTREAM="${2:-}"; shift 2 ;;
        --upstream=*) UPSTREAM="${1#*=}"; shift ;;
        --forward-to) FORWARD="${2:-}"; shift 2 ;;
        --forward-to=*) FORWARD="${1#*=}"; shift ;;
        *) echo "!! unknown option: $1   (usage: apply-nginx.sh [--forward-to <gpu-vm-ip> | --upstream <gpu-vm-ip>])"; exit 1 ;;
    esac
done
[[ "$UPSTREAM" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "!! --upstream needs an IP address or host name"; exit 1; }
if [[ -n "$FORWARD" ]]; then
    [[ "$FORWARD" =~ ^[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo "!! --forward-to needs an IP address or host name"; exit 1; }
    [[ "$UPSTREAM" == "127.0.0.1" ]] || { echo "!! use --forward-to OR --upstream, not both"; exit 1; }
    SRC="$REPO_ROOT/deploy/nginx-forward.conf"
fi

NGINX_DIR="/etc/nginx"
DEST="$NGINX_DIR/conf.d/rag.conf"

[[ -f "$SRC" ]] || { echo "!! Missing $SRC — did you 'git pull'?"; exit 1; }
command -v nginx >/dev/null 2>&1 || { echo "!! nginx is not installed."; exit 1; }

# ── 1. Backup ───────────────────────────────────────────────────────────────
BACKUP="/root/nginx-backup-$(date +%Y%m%d-%H%M%S).tgz"
echo "==> Backing up $NGINX_DIR -> $BACKUP"
tar czf "$BACKUP" "$NGINX_DIR"

restore() {
    echo "!! Restoring nginx config from $BACKUP (no changes kept)."
    rm -rf "$NGINX_DIR"
    tar xzf "$BACKUP" -C /
}

# ── 2. Remove old/competing app configs ─────────────────────────────────────
# Only look inside conf.d and sites-*; NEVER nginx.conf itself. A "competing"
# file is one that defines a /pipeline location or proxies to an app port
# (3000-3003), excluding the canonical DEST we are about to write.
echo "==> Removing old/competing app configs (backup already taken)..."
DEST_REAL="$(readlink -f "$DEST" 2>/dev/null || echo "$DEST")"
SCAN_DIRS=()
for d in "$NGINX_DIR/conf.d" "$NGINX_DIR/sites-available" "$NGINX_DIR/sites-enabled"; do
    [[ -d "$d" ]] && SCAN_DIRS+=("$d")
done

if [[ ${#SCAN_DIRS[@]} -gt 0 ]]; then
    while IFS= read -r f; do
        [[ -z "$f" ]] && continue
        [[ "$(readlink -f "$f" 2>/dev/null || echo "$f")" == "$DEST_REAL" ]] && continue
        echo "    - $f"
        rm -f "$f"
    done < <(grep -rlE 'location[[:space:]]+/pipeline|(127\.0\.0\.1|localhost):300[0-3]' "${SCAN_DIRS[@]}" 2>/dev/null || true)
fi

# Distro default sites that also claim :80 (Debian 'default', RHEL 'default.conf').
for stray in "$NGINX_DIR/sites-enabled/default" "$NGINX_DIR/conf.d/default.conf"; do
    if [[ -e "$stray" && "$(readlink -f "$stray" 2>/dev/null || echo "$stray")" != "$DEST_REAL" ]]; then
        echo "    - $stray (distro default site)"
        rm -f "$stray"
    fi
done

# Drop any now-dangling symlinks in sites-enabled (e.g. an 'enabled' link whose
# target we just removed) — a broken symlink there would fail `nginx -t`.
if [[ -d "$NGINX_DIR/sites-enabled" ]]; then
    find "$NGINX_DIR/sites-enabled" -xtype l -print -delete 2>/dev/null || true
fi

# ── 3. Install the canonical config ─────────────────────────────────────────
mkdir -p "$NGINX_DIR/conf.d"
if [[ -n "$FORWARD" ]]; then
    echo "==> Installing forwarding config -> $DEST  (everything to $FORWARD)"
    sed "s#GPU_VM_HOST#$FORWARD#g" "$SRC" > "$DEST"
    code="$(curl -s -o /dev/null -m 5 -w '%{http_code}' "http://$FORWARD/" || true)"
    if [[ -z "$code" || "$code" == "000" ]]; then
        echo "    !! http://$FORWARD/ does not answer from here — is nginx running on the GPU VM"
        echo "       (sudo bash deploy/apply-nginx.sh there) and port 80 open between the VMs?"
    elif [[ "$code" == "502" ]]; then
        echo "    $FORWARD answers (502: its nginx is up, but the app is not being served right now)"
    else
        echo "    $FORWARD answers (HTTP $code)"
    fi
    if command -v getenforce >/dev/null 2>&1 && [[ "$(getenforce)" == "Enforcing" ]] \
            && ! getsebool httpd_can_network_connect 2>/dev/null | grep -q 'on$'; then
        echo "    !! SELinux blocks nginx from connecting to another machine. Allow it with:"
        echo "         sudo setsebool -P httpd_can_network_connect 1"
    fi
    UPSTREAM="$FORWARD"      # for the messages below
else
    echo "==> Installing canonical config -> $DEST  (app at $UPSTREAM)"
    sed "s#http://127\.0\.0\.1:300#http://$UPSTREAM:300#g" "$SRC" > "$DEST"
fi
chmod 0644 "$DEST"
if [[ "$UPSTREAM" != "127.0.0.1" && -z "$FORWARD" ]]; then
    for port in 3000 3001 3002 3003; do
        if curl -s -o /dev/null -m 5 "http://$UPSTREAM:$port/"; then
            echo "    $UPSTREAM:$port answers"
        else
            echo "    !! $UPSTREAM:$port does not answer from here (app not started yet, or a"
            echo "       firewall between the VMs) — pages will show 502 until it does"
        fi
    done
    if command -v getenforce >/dev/null 2>&1 && [[ "$(getenforce)" == "Enforcing" ]] \
            && ! getsebool httpd_can_network_connect 2>/dev/null | grep -q 'on$'; then
        echo "    !! SELinux blocks nginx from connecting to another machine. Allow it with:"
        echo "         sudo setsebool -P httpd_can_network_connect 1"
    fi
fi

# ── 4. Validate, then reload (rollback on any failure) ──────────────────────
echo "==> nginx -t"
if ! nginx -t; then
    echo ""
    echo "!! nginx -t FAILED after applying the config."
    if nginx -t 2>&1 | grep -qi 'duplicate.*default_server'; then
        echo "   Cause: another server block also claims 'default_server' on :80."
        echo "   Find it (likely inside nginx.conf, which this script won't edit):"
        echo "       grep -rn 'default_server' $NGINX_DIR"
        echo "   Remove the 'default_server' keyword from that OTHER block, then re-run."
    fi
    restore
    nginx -t >/dev/null 2>&1 && echo "==> nginx config restored and still valid." || true
    exit 1
fi

echo "==> Reloading nginx..."
systemctl reload nginx 2>/dev/null || nginx -s reload

# ── 5. Verify ───────────────────────────────────────────────────────────────
echo ""
echo "==> Active server_name / fg2 block:"
nginx -T 2>/dev/null | grep -nE 'server_name|location /pipeline/fg2/' || true

echo ""
echo "==> fg2 sub-path redirect (expect: Location: /pipeline/fg2/login):"
sleep 1
LOC="$(curl -sD - -o /dev/null -H 'Accept: text/html' http://127.0.0.1/pipeline/fg2/ 2>/dev/null | grep -i '^location' || true)"
if [[ -n "$LOC" ]]; then
    echo "    $LOC"
    echo "$LOC" | grep -qi '/pipeline/fg2/login' \
        && echo "==> OK — GAD sub-path redirect is correct." \
        || echo "!! Redirect is NOT prefixed — is the fg2 pipeline running on $UPSTREAM:3003? (pm2 status there)"
else
    echo "    (no redirect — the fg2 pipeline may be down on $UPSTREAM:3003; check 'pm2 status' there)"
fi

echo ""
echo "============================================================"
echo "  nginx reconciled to deploy/$(basename "$SRC") (app at $UPSTREAM)"
echo "  Backup: $BACKUP"
echo "============================================================"
