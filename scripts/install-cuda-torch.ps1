<#
.SYNOPSIS
  Install a CUDA (GPU) build of PyTorch into the project venv, replacing the
  CPU-only torch that `uv sync` pins.

.DESCRIPTION
  The repo pins `torch+cpu` in uv.lock, so `uv sync` always installs the CPU build
  and a GPU box then reports "Torch not compiled with CUDA enabled". Run THIS AFTER
  `uv sync` to swap in a CUDA build — and do NOT run `uv sync` again afterwards, or
  it will revert torch to CPU (re-run this script if you do).

  It keeps the SAME torch version you already have (so other pinned deps stay
  happy) and just switches it to a CUDA build. Default CUDA is cu124, which any
  driver showing CUDA Version >= 12.4 in `nvidia-smi` supports (newer drivers are
  backward compatible).

.EXAMPLE
  .\scripts\install-cuda-torch.ps1            # cu124 (good default)
  .\scripts\install-cuda-torch.ps1 -Cuda cu121   # older driver
  .\scripts\install-cuda-torch.ps1 -Cuda cu118   # driver CUDA 11.8
#>
param([string]$Cuda = "cu124")

$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

Write-Host "==> nvidia-smi (confirm the driver sees the GPU; note its CUDA Version):" -ForegroundColor Cyan
try { nvidia-smi | Select-Object -First 12 } catch { Write-Warning "nvidia-smi not found — is the NVIDIA driver installed?" }

# Keep the currently-installed torch VERSION; only change the build to CUDA.
$ver = ""
try { $ver = (uv run python -c "import torch,sys; sys.stdout.write(torch.__version__.split('+')[0])" 2>$null) } catch {}

$index = "https://download.pytorch.org/whl/$Cuda"
if ($ver) {
  Write-Host "==> Installing torch==$ver ($Cuda build) from $index" -ForegroundColor Cyan
  uv pip install "torch==$ver" --index-url $index --force-reinstall
} else {
  Write-Host "==> Installing latest torch ($Cuda build) from $index" -ForegroundColor Cyan
  uv pip install torch --index-url $index --force-reinstall
}

Write-Host "==> Verifying CUDA is now visible to torch:" -ForegroundColor Cyan
uv run python -c "import torch; ok=torch.cuda.is_available(); print('CUDA available:', ok); print('Device:', torch.cuda.get_device_name(0) if ok else 'CPU only'); print('torch', torch.__version__, '| built for CUDA', torch.version.cuda)"

Write-Host ""
Write-Host "If 'CUDA available: True' -> run the ingest (it will print [GPU]):" -ForegroundColor Green
Write-Host "    uv run python scripts/ingest_corpus.py --bot fg2 --force" -ForegroundColor Green
Write-Host "If still False: pick a lower -Cuda (cu121 / cu118) matching nvidia-smi's CUDA Version, and re-run." -ForegroundColor Yellow
Write-Host "Do NOT run 'uv sync' again — it reverts torch to CPU. Re-run this script if you do." -ForegroundColor Yellow
