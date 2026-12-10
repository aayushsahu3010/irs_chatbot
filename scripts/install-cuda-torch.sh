#!/usr/bin/env bash
# Install a CUDA (GPU) build of PyTorch into the project venv, replacing the
# CPU-only torch that `uv sync` pins.
#
# The repo pins torch+cpu in uv.lock, so `uv sync` installs the CPU build and a
# GPU box then reports "Torch not compiled with CUDA enabled". Run THIS AFTER
# `uv sync` to swap in a CUDA build, and do NOT run `uv sync` again afterwards
# (it reverts torch to CPU — just re-run this script if you do).
#
# Keeps the SAME torch version you already have (so other pinned deps stay happy)
# and only switches it to a CUDA build. Default CUDA is cu124.
#
# Usage:
#   ./scripts/install-cuda-torch.sh            # cu124 (good default)
#   ./scripts/install-cuda-torch.sh cu121      # older driver
#   ./scripts/install-cuda-torch.sh cu118      # driver CUDA 11.8
set -euo pipefail
CUDA="${1:-cu124}"
cd "$(dirname "$0")/.."
# Package downloads inside the clone when <repo>/.storage exists.
source deploy/storage-env.sh

echo "==> nvidia-smi (confirm the driver sees the GPU; note its CUDA Version):"
nvidia-smi | head -n 12 || echo "nvidia-smi not found — is the NVIDIA driver installed?"

ver="$(uv run python -c "import torch,sys; sys.stdout.write(torch.__version__.split('+')[0])" 2>/dev/null || true)"
index="https://download.pytorch.org/whl/${CUDA}"

if [ -n "$ver" ]; then
  echo "==> Installing torch==${ver} (${CUDA} build) from ${index}"
  uv pip install "torch==${ver}" --index-url "$index" --force-reinstall
else
  echo "==> Installing latest torch (${CUDA} build) from ${index}"
  uv pip install torch --index-url "$index" --force-reinstall
fi

echo "==> Verifying CUDA is now visible to torch:"
uv run python -c "import torch; ok=torch.cuda.is_available(); print('CUDA available:', ok); print('Device:', torch.cuda.get_device_name(0) if ok else 'CPU only'); print('torch', torch.__version__, '| built for CUDA', torch.version.cuda)"

echo
echo "If 'CUDA available: True' -> run the ingest (it will print [GPU]):"
echo "    uv run python scripts/ingest_corpus.py --bot fg2 --force"
echo "If still False: pick a lower CUDA (cu121 / cu118) matching nvidia-smi, and re-run."
echo "Do NOT run 'uv sync' again — it reverts torch to CPU. Re-run this script if you do."
