"""Exercise the real restart script with fake PM2 and GPU startup commands."""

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
class RestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copyfile(REPO / "run.sh", self.root / "run.sh")
        (self.root / "deploy").mkdir()
        (self.root / "deploy/storage-env.sh").write_text(":\n", encoding="utf-8")
        self.script("deploy/gpu-vm.sh", '''#!/usr/bin/env bash
printf 'gpu %s | %s | %s | %s | %s\n' "$*" "${CHAT_MODEL:-default}" \
  "${CHAT_GPU_UTIL:-default}" "${CHAT_MAX_LEN:-default}" "${CHAT_VLLM_ARGS:-}" >> trace
exit "${FAKE_GPU_EXIT:-0}"
''')
        self.script("test-bin/pm2", '#!/usr/bin/env bash\nprintf "pm2 %s\\n" "$*" >> trace\n')
        self.env = dict(os.environ, VLLM_VENV="test-vllm")
        for key in ("LLM_PROVIDER", "LLM_BASE_URL", "CHAT_MODEL", "CHAT_GPU_UTIL",
                    "CHAT_MAX_LEN", "CHAT_VLLM_ARGS", "LLM_MANAGE_SERVER", "FAKE_GPU_EXIT"):
            self.env.pop(key, None)
        self.env["PATH"] = str(self.root / "test-bin") + os.pathsep + self.env["PATH"]

    def script(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def configured(self, provider="gpu", url="http://127.0.0.1:8000/v1", managed=True, vllm=True):
        (self.root / ".env").write_text(
            f'LLM_PROVIDER="{provider}"\nLLM_BASE_URL="{url}"\n', encoding="utf-8")
        if managed:
            spec = self.root / ".storage/state/gpu-vm/chat.spec"
            spec.parent.mkdir(parents=True)
            spec.write_text("Custom/Qwen 0.72 24576 --max-num-seqs 8\n", encoding="utf-8")
        if vllm:
            self.script("test-vllm/bin/vllm", "#!/usr/bin/env bash\nexit 0\n")

    def run_restart(self, *args):
        result = subprocess.run([BASH, "run.sh", "restart", *args], cwd=self.root,
                                env=self.env, capture_output=True, text=True)
        trace = self.root / "trace"
        return result, trace.read_text(encoding="utf-8") if trace.exists() else ""

    def test_managed_gpu_restores_saved_model_before_app_startup(self):
        self.configured()
        result, trace = self.run_restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace, "gpu serve | Custom/Qwen | 0.72 | 24576 | --max-num-seqs 8\n")

    def test_explicit_settings_override_saved_model(self):
        self.configured()
        self.env.update(CHAT_MODEL="New/Qwen", CHAT_VLLM_ARGS="")
        result, trace = self.run_restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace, "gpu serve | New/Qwen | 0.72 | 24576 | \n")

    def test_sdc_tunnel_host_without_local_vllm_restarts_pm2(self):
        self.configured(vllm=False)
        result, trace = self.run_restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace, "pm2 restart ecosystem.config.js --update-env\npm2 list\n")

    def test_manually_served_sarvam_is_preserved_despite_old_chat_spec(self):
        self.configured()
        with (self.root / ".env").open("a", encoding="utf-8") as f:
            f.write("LLM_MODEL=sarvam-105b\nLLM_MANAGE_SERVER=0\n")
        result, trace = self.run_restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace, "pm2 restart ecosystem.config.js --update-env\npm2 list\n")

    def test_api_and_remote_gpu_modes_retain_pm2_restart(self):
        self.configured()
        for provider, url in (("sarvam", "http://127.0.0.1:8000/v1"),
                              ("gpu", "http://10.0.0.2:8000/v1")):
            with self.subTest(provider=provider, url=url):
                (self.root / ".env").write_text(
                    f"LLM_PROVIDER={provider}\nLLM_BASE_URL={url}\n", encoding="utf-8")
                result, trace = self.run_restart()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("gpu serve", trace)
                (self.root / "trace").unlink()

    def test_explicit_gpu_restart_supports_first_start(self):
        self.configured(managed=False)
        result, trace = self.run_restart("--gpu")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace, "gpu serve | default | default | default | \n")

    def test_model_startup_failure_is_returned_to_user(self):
        self.configured()
        self.env["FAKE_GPU_EXIT"] = "7"
        result, trace = self.run_restart()
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertNotIn("pm2 restart", trace)


if __name__ == "__main__":
    unittest.main()
