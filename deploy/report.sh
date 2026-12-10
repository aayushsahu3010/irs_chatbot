#!/usr/bin/env bash
# ============================================================================
#  CHiPS-RAG — push command output back to the maintainer over git.
#
#  The VM can reach GitHub but the operator's screen can only be shared by photo.
#  This captures a command's output to a text file and pushes it to a dedicated
#  'vm-reports' branch, so Claude (or anyone) can read the EXACT text with:
#     git fetch origin vm-reports && git show origin/vm-reports:reports/latest.txt
#  'main' is never touched, so it can't conflict with normal code pulls.
#
#  Usage:
#     bash deploy/report.sh                       # runs deploy/diagnose.sh
#     bash deploy/report.sh 'ls -la ~/CHiPS-RAG/data/fg2'   # any command
#     bash deploy/report.sh 'find ~ -name manifest.jsonl'
#     bash deploy/report.sh --attach /path/to/report.tar.gz 'cat /path/to/summary.md'
# ============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

BRANCH="vm-reports"
TS="$(date +%Y%m%d-%H%M%S)"
# Optional single report artifact. Existing command-only calls keep working.
ATTACH=""
if [[ "${1:-}" == "--attach" ]]; then
    [[ $# -ge 2 ]] || { echo "Usage: bash deploy/report.sh --attach FILE [COMMAND]" >&2; exit 2; }
    ATTACH="$2"
    shift 2
    if [[ ! -f "$ATTACH" || ! -r "$ATTACH" || -L "$ATTACH" ]]; then
        echo "Attachment must be a readable regular file (not a symlink): $ATTACH" >&2
        exit 2
    fi
    ATTACH_NAME="$(basename -- "$ATTACH")"
    if [[ ! "$ATTACH_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
        echo "Attachment filename may contain only letters, numbers, dots, underscores and hyphens." >&2
        exit 2
    fi
    if [[ $(stat -c %s -- "$ATTACH") -gt $((90 * 1024 * 1024)) ]]; then
        echo "Attachment exceeds the 90 MiB report upload limit. Local file retained: $ATTACH" >&2
        exit 2
    fi
fi
# What to run: an explicit arg wins; else deploy/collect.sh (the payload Claude
# edits each round) if present; else the full diagnostics. This lets the operator
# always type just `bash deploy/report.sh` while Claude steers via collect.sh.
if [[ $# -gt 0 ]]; then
    CMD="$*"
elif [[ -f "$REPO_ROOT/deploy/collect.sh" ]]; then
    CMD="bash deploy/collect.sh"
else
    CMD="bash deploy/diagnose.sh"
fi

# ── 1. Run the command, capture combined stdout+stderr ──────────────────────
REPORT="$(mktemp)"
{
    echo "# CHiPS-RAG VM report"
    echo "# time : $TS"
    echo "# host : $(hostname 2>/dev/null)"
    echo "# git  : $(git rev-parse --short HEAD 2>/dev/null) on $(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
    echo "# cmd  : $CMD"
    echo "#-----------------------------------------------------------------------"
    echo
    eval "$CMD"
} >"$REPORT" 2>&1 || true

# ── 2. Commit the report onto 'vm-reports' via a throwaway worktree ─────────
# A separate worktree lets us commit to another branch without disturbing the
# checked-out 'main' (so the VM can keep pulling code normally).
WT="$(mktemp -d)/wt"
cleanup_worktree() {
    git worktree remove --force "$WT" >/dev/null 2>&1 || true
    rm -rf "$(dirname "$WT")" 2>/dev/null || true
}
trap cleanup_worktree EXIT
if git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>&1; then
    # A stale worktree may still own the local vm-reports branch. Use the freshly
    # fetched commit detached; never move or check out that local branch.
    git fetch -q origin "$BRANCH" || exit 1
    git worktree add -q --detach "$WT" FETCH_HEAD || exit 1
else
    # Start report history from an empty root commit without creating a local
    # branch or copying/deleting application files in the temporary worktree.
    EMPTY_TREE="$(git mktree </dev/null)" || exit 1
    REPORT_BASE="$(git -c user.email="vm@chips-rag.local" -c user.name="CHiPS-RAG VM" \
        commit-tree "$EMPTY_TREE" -m "Initialize VM reports")" || exit 1
    git worktree add -q --detach "$WT" "$REPORT_BASE" || exit 1
fi

mkdir -p "$WT/reports" || exit 1
cp "$REPORT" "$WT/reports/diag-$TS.txt" || exit 1
cp "$REPORT" "$WT/reports/latest.txt" || exit 1
if [[ -n "$ATTACH" ]]; then
    mkdir -p "$WT/reports/artifacts" || exit 1
    cp -- "$ATTACH" "$WT/reports/artifacts/$ATTACH_NAME" || exit 1
fi

pushret=1
(
    cd "$WT" || exit 1
    git add -- reports || exit 1
    # Older report branches may still contain the application's *.tar.gz ignore.
    # Force-add only the explicitly requested report artifact.
    if [[ -n "$ATTACH" ]]; then
        git add -f -- "reports/artifacts/$ATTACH_NAME" || exit 1
    fi
    git -c user.email="vm@chips-rag.local" -c user.name="CHiPS-RAG VM" \
        commit -q -m "vm report $TS: $CMD" || exit 1
    git push -q origin "HEAD:refs/heads/$BRANCH"
) && pushret=0

# ── 3. Clean up ─────────────────────────────────────────────────────────────
cleanup_worktree
trap - EXIT

echo "------------------------------------------------------------"
if [[ $pushret -eq 0 ]]; then
    echo "Report pushed to branch '$BRANCH' (reports/latest.txt)."
    if [[ -n "$ATTACH" ]]; then
        echo "Download: branch '$BRANCH' -> reports/artifacts/$ATTACH_NAME -> Download raw file."
    fi
    rm -f "$REPORT"
    echo "Tell Claude: \"read the latest vm-report\"."
else
    echo "!! Push to '$BRANCH' FAILED. See the Git error above."
    echo "   Captured report retained at: $REPORT"
fi
echo "------------------------------------------------------------"
exit "$pushret"
