# shellcheck shell=bash
# ============================================================================
#  Keep every large download INSIDE the project folder — model weights, package
#  caches, Python interpreters, the vLLM environment, compile caches — instead of
#  the home directory. For machines where the home disk is small and the clone
#  sits on a large mounted drive (the GPU VM).
#
#  OPT-IN: active only when <repo>/.storage exists (or RAG_STORAGE is set).
#      mkdir .storage                    # once, in the clone
#  Machines without it (the SDC VM, Windows dev) behave exactly as before.
#
#  The deploy scripts (run.sh, ingest-all.sh, ocr-server.sh, install-cuda-torch.sh)
#  source this themselves. For commands you type directly (uv run python …,
#  .venv/bin/python …) add it to your shell once:
#      echo "source $PWD/deploy/storage-env.sh" >> ~/.bashrc
#
#  Values already set in the environment win, so an explicit HF_HOME etc. is kept.
# ============================================================================

_rag_repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -n "${RAG_STORAGE:-}" ] || [ -d "$_rag_repo/.storage" ]; then
  export RAG_STORAGE="${RAG_STORAGE:-$_rag_repo/.storage}"

  # model weights: vLLM OCR models, bge-m3, reranker (Hugging Face Hub cache)
  export HF_HOME="${HF_HOME:-$RAG_STORAGE/huggingface}"
  # everything that defaults to ~/.cache (uv, vLLM, pip, …)
  export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$RAG_STORAGE/cache}"
  export UV_CACHE_DIR="${UV_CACHE_DIR:-$RAG_STORAGE/cache/uv}"
  # Python interpreters uv downloads (the venvs link to them)
  export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$RAG_STORAGE/python}"
  # vLLM's own environment (deploy/ocr-server.sh)
  export VLLM_VENV="${VLLM_VENV:-$RAG_STORAGE/venvs/vllm}"
  # GPU compile caches (several GB after the first vLLM start)
  export VLLM_CACHE_ROOT="${VLLM_CACHE_ROOT:-$RAG_STORAGE/cache/vllm}"
  export TRITON_CACHE_DIR="${TRITON_CACHE_DIR:-$RAG_STORAGE/cache/triton}"
  export TORCHINDUCTOR_CACHE_DIR="${TORCHINDUCTOR_CACHE_DIR:-$RAG_STORAGE/cache/torchinductor}"
  export CUDA_CACHE_PATH="${CUDA_CACHE_PATH:-$RAG_STORAGE/cache/nv}"
  # Node package downloads
  export npm_config_cache="${npm_config_cache:-$RAG_STORAGE/cache/npm}"
  # Ollama models, if Ollama is started from this shell (a systemd Ollama service
  # needs OLLAMA_MODELS set in its own unit instead)
  export OLLAMA_MODELS="${OLLAMA_MODELS:-$RAG_STORAGE/ollama}"

  mkdir -p "$HF_HOME" "$XDG_CACHE_HOME" "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR" \
           "$(dirname "$VLLM_VENV")" "$VLLM_CACHE_ROOT" "$TRITON_CACHE_DIR" \
           "$TORCHINDUCTOR_CACHE_DIR" "$CUDA_CACHE_PATH" "$npm_config_cache" "$OLLAMA_MODELS" 2>/dev/null || true
fi
unset _rag_repo
