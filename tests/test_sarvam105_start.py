"""Exercise Sarvam-105B startup with fake vLLM/Python commands, without a GPU."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
BASH = os.getenv("BASH_BIN") or (
    str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")
    if os.name == "nt" else shutil.which("bash")
)


@unittest.skipUnless(BASH and Path(BASH).is_file(), "Bash is required")
class Sarvam105Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sarvam105 test ")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "deploy").mkdir()
        for name in ("gpu-vm.sh", "chat-models.conf"):
            shutil.copyfile(REPO / "deploy" / name, self.root / "deploy" / name)
        self.script("run.sh", '#!/usr/bin/env bash\necho "runner $*" >> trace\n')
        self.env = dict(os.environ)
        for key in ("HF_HOME", "HF_HUB_CACHE", "CHAT_MODEL", "CHAT_VLLM_ARGS",
                    "LLM_API_KEY", "FAKE_MODEL", "FAIL_PATCH", "FAIL_START"):
            self.env.pop(key, None)
        self.env["RAG_STORAGE"] = (self.root / ".storage").as_posix()
        (self.root / ".env").write_text("LLM_MODEL=previous\n", encoding="utf-8")

    def script(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        path.chmod(0o755)
        return path

    def downloaded(self):
        self.script(".storage/venvs/sarvam105/bin/python", '''#!/usr/bin/env bash
echo hotpatch >> trace
printf '%s\n' "$@" >> patch-args
[ "${FAIL_PATCH:-0}" = 0 ]
''')
        self.script(".storage/venvs/sarvam105/bin/vllm", '''#!/usr/bin/env bash
echo vllm >> trace
printf '%s\n' "$@" >> vllm-args
printf '%s|%s\n' "$OMP_NUM_THREADS" "$VIRTUAL_ENV" > vllm-env
[ "${FAIL_START:-0}" = 0 ]
''')
        self.cache = self.root / ".storage/huggingface/hub/models--QuantTrio--sarvam-105b-AWQ"
        self.model_dir = self.cache / "snapshots/revision1"
        self.model_dir.mkdir(parents=True)
        (self.model_dir / "model-00001-of-00016.safetensors").write_bytes(b"fake shard")
        (self.model_dir / "hotpatch_vllm.py").write_text("# fake patch\n", encoding="utf-8")

    def read(self, name):
        path = self.root / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def run_phase(self):
        script = '''
GPU_VM_LIB=1 source deploy/gpu-vm.sh
port_up() { [ "$1" = 8000 ] && [ -f server-up ]; }
stop_ocr_servers() { echo ocr-stop >> trace; }
py() { printf '%s 32024\n' "${FAKE_MODEL:-sarvam-105b}"; }
start_server() {
  shift 3
  "$@" || return 1
  touch server-up
}
phase_serve() { echo "app $CHAT_MODEL" >> trace; }
phase_sarvam105
'''
        return subprocess.run([BASH, "-c", script], cwd=self.root, env=self.env,
                              capture_output=True, text=True, encoding="utf-8", timeout=30)

    def test_reuses_running_model_without_needing_local_weights_or_venv(self):
        (self.root / "server-up").touch()
        result = self.run_phase()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read("trace"), "app sarvam-105b\n")
        self.assertIn("LLM_MODEL=sarvam-105b", self.read(".env"))
        self.assertIn("LLM_MANAGE_SERVER=0", self.read(".env"))

    def test_cold_start_uses_supplied_environment_patch_and_all_launch_flags(self):
        self.downloaded()
        result = self.run_phase()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read("trace").splitlines(),
                         ["runner stop", "ocr-stop", "hotpatch", "vllm", "app sarvam-105b"])
        args = self.read("vllm-args").splitlines()
        self.assertEqual(args, [
            "serve", self.model_dir.as_posix(), "--served-model-name", "sarvam-105b",
            "--tensor-parallel-size", "1", "--gpu-memory-utilization", "0.90",
            "--cpu-offload-gb", "16", "--max-model-len", "32024", "--max-num-seqs", "1",
            "--enforce-eager", "--trust-remote-code", "--host", "127.0.0.1", "--port", "8000",
        ])
        self.assertEqual(self.read("patch-args").strip(), (self.model_dir / "hotpatch_vllm.py").as_posix())
        self.assertEqual(self.read("vllm-env").strip(),
                         "4|" + (self.root / ".storage/venvs/sarvam105").as_posix())
        # A second call keeps the loaded model; it does not patch or load again.
        result = self.run_phase()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read("trace").splitlines().count("vllm"), 1)
        self.assertEqual(self.read("trace").splitlines().count("hotpatch"), 1)

    def test_wrong_running_model_is_rejected_before_settings_or_app_change(self):
        (self.root / "server-up").touch()
        self.env["FAKE_MODEL"] = "Qwen3-32B"
        result = self.run_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected sarvam-105b", result.stderr)
        self.assertEqual(self.read(".env"), "LLM_MODEL=previous\n")
        self.assertEqual(self.read("trace"), "")

    def test_missing_environment_is_reported_before_stopping_app(self):
        result = self.run_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("environment missing", result.stderr)
        self.assertEqual(self.read("trace"), "")

    def test_missing_shard_is_reported_before_stopping_app(self):
        self.downloaded()
        (self.model_dir / "model-00001-of-00016.safetensors").unlink()
        result = self.run_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("weights missing", result.stderr)
        self.assertEqual(self.read("trace"), "")

    def test_patch_failure_prevents_model_and_app_start(self):
        self.downloaded()
        self.env["FAIL_PATCH"] = "1"
        result = self.run_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("hotpatch failed", result.stderr)
        self.assertNotIn("vllm", self.read("trace"))
        self.assertNotIn("app sarvam", self.read("trace"))

    def test_model_start_failure_prevents_app_start_and_settings_change(self):
        self.downloaded()
        self.env["FAIL_START"] = "1"
        result = self.run_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Sarvam-105B did not start", result.stderr)
        self.assertNotIn("app sarvam", self.read("trace"))
        self.assertEqual(self.read(".env"), "LLM_MODEL=previous\n")

    def test_cached_main_revision_is_selected(self):
        self.downloaded()
        wanted = self.cache / "snapshots/revision2"
        shutil.copytree(self.model_dir, wanted)
        (self.cache / "refs").mkdir()
        (self.cache / "refs/main").write_text("revision2\n", encoding="utf-8")
        result = self.run_phase()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read("vllm-args").splitlines()[1], wanted.as_posix())


if __name__ == "__main__":
    unittest.main()
