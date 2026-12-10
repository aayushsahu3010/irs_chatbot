"""Root CLI entrypoint for upgraded document chunking pipeline.

Delegates directly to core/03_chunking/run_pipeline.py.
"""
from importlib import import_module
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

# If executed via system Python (e.g. `python3 run_pipeline.py`) outside the virtualenv,
# automatically delegate to the project's .venv python where dependencies are installed.
if sys.prefix == sys.base_prefix:
    _venv_py = _ROOT / ".venv" / "bin" / "python"
    if not _venv_py.exists():
        _venv_py = _ROOT / ".venv" / "Scripts" / "python.exe"
    if _venv_py.exists() and str(_venv_py) != sys.executable:
        os.execv(str(_venv_py), [str(_venv_py)] + sys.argv)

# Add core and chunking directory to sys.path
_CHUNKING = _ROOT / "core" / "03_chunking"
for p in [str(_ROOT), str(_ROOT / "core"), str(_CHUNKING)]:
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    run_mod = import_module("run_pipeline")
except ModuleNotFoundError as e:
    if "pydantic" in str(e) or "yaml" in str(e):
        sys.stderr.write(
            f"\n[Error] Missing dependencies ({e.name}) in the active Python environment.\n"
            f"Please run using uv or activate the project virtual environment:\n\n"
            f"  uv run python run_pipeline.py {' '.join(sys.argv[1:])}\n\n"
            f"  OR:\n"
            f"  source .venv/bin/activate && python run_pipeline.py {' '.join(sys.argv[1:])}\n\n"
        )
        sys.exit(1)
    raise

if __name__ == "__main__":
    run_mod.main()
