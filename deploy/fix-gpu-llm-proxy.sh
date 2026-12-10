#!/usr/bin/env bash
# Fix the GPU VM's LLM proxy selection without changing the application server.
# Run only on the GPU VM. Backs up the proxy config, validates, then reloads nginx.
set -euo pipefail

TARGET=/etc/nginx/sites-enabled/gpu-proxy
GPU_PRIVATE_IP=10.71.12.1

if ! command -v sudo >/dev/null 2>&1; then
  echo "sudo is required."
  exit 1
fi
sudo -v

if ! sudo test -f "$TARGET"; then
  echo "Expected Nginx proxy config not found: $TARGET"
  exit 1
fi

REAL_TARGET=$(sudo readlink -f "$TARGET")
if ! sudo test -f "$REAL_TARGET"; then
  echo "Could not resolve Nginx proxy config: $TARGET"
  exit 1
fi

# Make sure this is the reported proxy config and only its duplicate catch-all
# name is being changed. Refuse to edit if the live file differs unexpectedly.
if ! sudo grep -Eq '^[[:space:]]*proxy_pass[[:space:]]+http://127\.0\.0\.1:8000[;[:space:]]*$' "$REAL_TARGET"; then
  echo "Expected proxy_pass to 127.0.0.1:8000 was not found; no changes made."
  exit 1
fi
NAME_COUNT=$(sudo grep -Ec '^[[:space:]]*server_name[[:space:]]+_;[[:space:]]*$' "$REAL_TARGET" || true)
if [ "$NAME_COUNT" -ne 1 ]; then
  echo "Expected exactly one 'server_name _;' in $REAL_TARGET; found $NAME_COUNT. No changes made."
  exit 1
fi

BACKUP="/root/gpu-proxy.nginx.bak.$(date +%Y%m%d-%H%M%S)"
sudo cp -a "$REAL_TARGET" "$BACKUP"
echo "Backup: $BACKUP"

sudo python3 - "$REAL_TARGET" "$GPU_PRIVATE_IP" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path(sys.argv[1])
gpu_ip = sys.argv[2]
text = path.read_text()
updated, count = re.subn(
    r'(?m)^([\t ]*server_name[\t ]+)_([\t ]*;[\t ]*)$',
    rf'\g<1>{gpu_ip}\g<2>',
    text,
    count=1,
)
if count != 1:
    raise SystemExit("Expected one catch-all server_name; no change made.")
path.write_text(updated)
PY

if ! sudo nginx -t; then
  echo "Nginx validation failed; restoring backup."
  sudo cp -a "$BACKUP" "$REAL_TARGET"
  sudo nginx -t
  exit 1
fi

sudo systemctl reload nginx
echo "Nginx reloaded. No model process was restarted."

printf '\n=== Direct LLM check (port 8000) ===\n'
curl -i --max-time 20 http://127.0.0.1:8000/v1/models || true

printf '\n=== GPU Nginx proxy check (port 80, Host: %s) ===\n' "$GPU_PRIVATE_IP"
curl -i --max-time 20 -H "Host: $GPU_PRIVATE_IP" http://127.0.0.1/v1/models || true

printf '\n=== UFW status (read only) ===\n'
sudo ufw status numbered 2>&1 || true
