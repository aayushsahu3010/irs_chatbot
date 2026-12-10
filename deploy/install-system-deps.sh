#!/usr/bin/env bash
# ============================================================================
#  Install the OS-level packages the Python stack needs but pip/uv CANNOT.
#
#  Why this exists: `opencv-python` (imported by Stage-1 image prep: denoise,
#  deskew, stamp detection) links against system libraries that are NOT bundled
#  in the wheel. On a fresh/headless Linux box `import cv2` then dies with
#      ImportError: libGL.so.1: cannot open shared object file
#  which takes down the whole OCR / ingest pipeline — even though the query
#  flow (which never imports cv2) keeps working. That's the classic
#  "I installed everything but OCR doesn't work" trap this script prevents.
#
#  What it installs: OpenCV's runtime libs (libGL, glib, X11 helpers, libgomp).
#  Tesseract is OPTIONAL — only needed if you switch Stage-2 OCR_ENGINE to
#  "tesseract" (the default is EasyOCR, which is pure-Python). Add it with
#  --with-tesseract.
#
#  PDF rendering uses PyMuPDF (self-contained) so Poppler is NOT required.
#
#  Usage:   bash deploy/install-system-deps.sh [--with-tesseract]
#  Idempotent, safe to re-run. Uses sudo when not already root. Detects the
#  distro package manager (apt / dnf / yum / zypper / pacman) and macOS (brew).
# ============================================================================
set -uo pipefail

WITH_TESSERACT=0
for a in "$@"; do
  case "$a" in
    --with-tesseract) WITH_TESSERACT=1 ;;
    *) echo "[system-deps] unknown option: $a" >&2 ;;
  esac
done

log() { echo "[system-deps] $*"; }

# Root vs sudo. On a box with neither we still try (may work in a container).
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then SUDO="sudo"; else
    log "not root and no sudo — will attempt without privilege escalation."
  fi
fi

OS="$(uname -s)"

install_linux() {
  if command -v apt-get >/dev/null 2>&1; then
    local pkgs=(libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 libgomp1)
    [ "$WITH_TESSERACT" = 1 ] && pkgs+=(tesseract-ocr tesseract-ocr-hin)
    log "apt-get: ${pkgs[*]}"
    $SUDO apt-get update -y && $SUDO apt-get install -y "${pkgs[@]}"
  elif command -v dnf >/dev/null 2>&1; then
    local pkgs=(mesa-libGL glib2 libSM libXext libXrender libgomp)
    [ "$WITH_TESSERACT" = 1 ] && pkgs+=(tesseract tesseract-langpack-hin)
    log "dnf: ${pkgs[*]}"
    $SUDO dnf install -y "${pkgs[@]}"
  elif command -v yum >/dev/null 2>&1; then
    local pkgs=(mesa-libGL glib2 libSM libXext libXrender libgomp)
    [ "$WITH_TESSERACT" = 1 ] && pkgs+=(tesseract tesseract-langpack-hin)
    log "yum: ${pkgs[*]}"
    $SUDO yum install -y "${pkgs[@]}"
  elif command -v zypper >/dev/null 2>&1; then
    local pkgs=(libGL1 glib2 libSM6 libXext6 libXrender1 libgomp1)
    [ "$WITH_TESSERACT" = 1 ] && pkgs+=(tesseract-ocr tesseract-ocr-traineddata-hindi)
    log "zypper: ${pkgs[*]}"
    $SUDO zypper --non-interactive install "${pkgs[@]}"
  elif command -v pacman >/dev/null 2>&1; then
    local pkgs=(mesa glib2 libsm libxext libxrender)
    [ "$WITH_TESSERACT" = 1 ] && pkgs+=(tesseract tesseract-data-hin)
    log "pacman: ${pkgs[*]}"
    $SUDO pacman -Sy --needed --noconfirm "${pkgs[@]}"
  else
    log "no known package manager found."
    log "Install OpenCV's runtime libs manually: libGL (mesa), glib2, libSM, libXext, libXrender, libgomp."
    return 1
  fi
}

install_macos() {
  # pip's opencv-python wheels run on macOS without extra system libs, so only
  # the OPTIONAL tesseract engine needs Homebrew here.
  if [ "$WITH_TESSERACT" = 1 ]; then
    if command -v brew >/dev/null 2>&1; then
      log "brew: tesseract tesseract-lang"
      brew install tesseract tesseract-lang
    else
      log "Homebrew not found — install tesseract manually if you set OCR_ENGINE=tesseract."
    fi
  else
    log "macOS: no system libraries required for the default (EasyOCR) engine."
  fi
}

case "$OS" in
  Linux)  install_linux ;;
  Darwin) install_macos ;;
  MINGW*|MSYS*|CYGWIN*)
    log "Windows detected. opencv-python's wheels are self-contained; you only need the"
    log "Microsoft Visual C++ Redistributable (2015-2022), which is usually already present."
    log "If 'import cv2' fails, install it:  winget install Microsoft.VCRedist.2015+.x64"
    ;;
  *) log "Unrecognised OS '$OS' — install OpenCV runtime libs (libGL, glib) manually." ;;
esac

rc=$?
if [ "$rc" -eq 0 ]; then log "done."; else log "finished with warnings (rc=$rc)."; fi
exit "$rc"
