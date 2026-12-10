#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — register already-OCR'd stage2 docs into the GAD verify panel as
#  UNVERIFIED (review before ingest). Thin wrapper around
#  core/register_unverified.py. Safe: dry-run unless you pass --apply.
#
#     bash deploy/register-stage2.sh              # DRY RUN for fg2 (preview)
#     bash deploy/register-stage2.sh --apply      # actually register (fg2)
#     PIPELINE=chips bash deploy/register-stage2.sh --apply   # another pipeline
# ============================================================================
set -uo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIPELINE="${PIPELINE:-fg2}" uv run python core/register_unverified.py "$@"
