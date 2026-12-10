#!/usr/bin/env bash
# Read-only first-pass diagnostics for SDC -> GPU VM nginx -> local LLM.
# Run on the GPU VM. This script does not edit configuration or restart services.
set -uo pipefail

section() { printf '\n==================== %s ====================\n' "$1"; }

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required but is not installed."
  exit 1
fi
if ! command -v sudo >/dev/null 2>&1; then
  echo "sudo is required to read the nginx config and error log."
  exit 1
fi
sudo -v || exit 1

section "GPU VM identity"
hostname -f 2>&1 || hostname 2>&1

section "1. LLM directly on 127.0.0.1:8000"
curl -i --max-time 20 http://127.0.0.1:8000/v1/models 2>&1
printf 'curl exit code: %s\n' "$?"

section "2. nginx on 127.0.0.1:80 forwarding /v1/models"
curl -i --max-time 20 http://127.0.0.1/v1/models 2>&1
printf 'curl exit code: %s\n' "$?"

section "3. Last 40 nginx error-log lines"
sudo tail -40 /var/log/nginx/error.log 2>&1
printf 'tail exit code: %s\n' "$?"

section "4. Effective nginx configuration (nginx -T)"
nginx_dump="$(sudo nginx -T 2>&1)"
nginx_status=$?
# Reports are uploaded to GitHub. Redact lines that look like they contain
# credentials while preserving the proxy, listen, timeout and location settings.
printf '%s\n' "$nginx_dump" \
  | sed -E '/(password|passwd|token|secret|api[_-]?key|authorization|ssl_certificate_key)/I s#.*#[REDACTED: sensitive-looking nginx directive]#'
printf 'nginx -T exit code: %s\n' "$nginx_status"

section "5. Listening TCP ports 80 and 8000"
sudo ss -lntp 2>&1 | grep -E ':(80|8000)([[:space:]]|$)' || true
