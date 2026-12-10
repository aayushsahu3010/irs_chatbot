"""Switching the answer model from the chat page — without a GPU:
  · deploy/chat-models.conf is read the same way by the app and by gpu-vm.sh
  · gpu-vm.sh chat-model <key>: the new model starts, the choice is kept (later
    serve/bot runs use it), the page's status file says so; a model that does not
    start is replaced by the previous one; refused while the OCR holds the GPU
  · core/05_webui/chat_model.py: starts the switch as its own process, refuses what
    it should, explains a failed answer while a switch runs; the admin routes
  · llm_client notices the new model by itself (no app restart)

Run:  uv run python tests/test_chat_model.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core" / "05_webui"))
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
BASH = os.getenv("BASH_BIN") or (
    str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")
    if os.name == "nt" else shutil.which("bash"))
os.environ["BASH_BIN"] = BASH or "bash"
import chat_model as cm   # noqa: E402
import llm_client as lc   # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── the list of models ───────────────────────────────────────────────────────
keys = {c["key"]: c for c in cm.choices()}
check(set(keys) >= {"qwen", "sarvam"} and keys["sarvam"]["model"] == "RedHatAI/sarvam-30b-FP8-dynamic"
      and keys["sarvam"]["flags"] == "--trust-remote-code" and keys["qwen"]["flags"] == "",
      "chat-models.conf: qwen and sarvam with their vLLM flags")

# ── gpu-vm.sh chat-model, with the model server stubbed ──────────────────────
tmp = Path(tempfile.mkdtemp(prefix="chat-model-"))


def vm(script, state=None):
    """Run gpu-vm.sh's functions (GPU_VM_LIB=1) in a throwaway copy of the repo."""
    root = tmp / f"repo{len(list(tmp.iterdir()))}"
    (root / "deploy").mkdir(parents=True)
    for f in ("gpu-vm.sh", "chat-models.conf"):
        shutil.copy(REPO / "deploy" / f, root / "deploy" / f)
    sd = root / ".storage" / "state" / "gpu-vm"
    sd.mkdir(parents=True)
    for k, v in (state or {}).items():
        (sd / k).write_text(v, encoding="utf-8")
    (root / "venv" / "bin").mkdir(parents=True)
    (root / "venv" / "bin" / "vllm").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "venv" / "bin" / "vllm").chmod(0o755)
    stubs = f"""
set +u
export VLLM_VENV="{root.as_posix()}/venv"
GPU_VM_LIB=1 source deploy/gpu-vm.sh
command -v flock >/dev/null || flock() {{ return 0; }}     # Git Bash on Windows has none (the VM has)
port_up() {{ case "$1" in 8001|8002) [ -f "$STATE_DIR/ocr-up" ];; *) false;; esac; }}
stop_server() {{ echo "stop $1" >> "$STATE_DIR/trace"; }}
start_chat() {{
  echo "start $CHAT_MODEL [$CHAT_VLLM_ARGS]" >> "$STATE_DIR/trace"
  [ -f "$STATE_DIR/fail-$(basename "$CHAT_MODEL")" ] && return 1
  echo "$CHAT_MODEL 0.75 32768 $CHAT_VLLM_ARGS" > "$STATE_DIR/chat.spec"; return 0
}}
{script}
"""
    r = subprocess.run([BASH, "-c", stubs], cwd=root, capture_output=True, text=True, encoding="utf-8")
    read = lambda f: (sd / f).read_text(encoding="utf-8") if (sd / f).exists() else ""   # noqa: E731
    return r, read


if not BASH or not Path(BASH).exists():
    print("SKIP: no bash for the gpu-vm.sh checks")
else:
    r, read = vm('py() { printf "sarvam-105b 2048\\n"; }; use_running_chat; cat .env',
                 {"chat.spec": "Qwen/Qwen3-32B-FP8 0.75 32768 \n"})
    check(r.returncode == 0 and "LLM_MODEL=sarvam-105b" in r.stdout
          and "LLM_MANAGE_SERVER=0" in r.stdout and "2048" in r.stdout
          and read("chat.spec").startswith("Qwen/") and read("trace") == "",
          "existing Sarvam-105B: keep the model process/spec and configure its served alias")
    r, read = vm('py() { return 1; }; use_running_chat; echo "unexpected success"')
    check(r.returncode != 0 and "Cannot use the existing model server" in r.stdout + r.stderr,
          "an unreachable existing server fails before changing the app")

    r, read = vm("phase_chat_model sarvam", {"chat.spec": "Qwen/Qwen3-32B-FP8 0.75 32768 \n"})
    st = json.loads(read("chat-switch.json"))
    check(r.returncode == 0 and "start RedHatAI/sarvam-30b-FP8-dynamic [--trust-remote-code]" in read("trace")
          and read("chat-choice").strip() == "sarvam" and st["state"] == "ready" and st["key"] == "sarvam",
          "chat-model sarvam: started with its flags, choice kept, status ready")

    r, read = vm('echo "MODEL=$CHAT_MODEL ARGS=$CHAT_VLLM_ARGS"', {"chat-choice": "sarvam\n"})
    check("MODEL=RedHatAI/sarvam-30b-FP8-dynamic ARGS=--trust-remote-code" in r.stdout,
          "a later serve/bot uses the model last chosen")
    r, read = vm('echo "MODEL=$CHAT_MODEL"', {})
    check("MODEL=Qwen/Qwen3-32B-FP8" in r.stdout, "no choice yet: Qwen, as before")

    r, read = vm("phase_chat_model sarvam", {"chat.spec": "Qwen/Qwen3-32B-FP8 0.75 32768 \n",
                                             "fail-sarvam-30b-FP8-dynamic": "x"})
    st = json.loads(read("chat-switch.json"))
    trace = read("trace")
    check(r.returncode != 0 and trace.rstrip().endswith("start Qwen/Qwen3-32B-FP8 []")
          and st["state"] == "failed" and "back on Qwen/Qwen3-32B-FP8" in st["message"]
          and read("chat-choice") == "",
          "a model that does not start: the previous one goes back, status says so")

    r, read = vm("phase_chat_model qwen", {"ocr-up": "1"})
    st = json.loads(read("chat-switch.json"))
    check(r.returncode != 0 and st["state"] == "failed" and "OCR" in st["message"] and read("trace") == "",
          "refused while the OCR server holds the GPU")

    busy = 'flock() { case "$1" in -n) return 1;; -w) return 0;; esac; }\n'
    r, read = vm(busy + 'lock_holders() { echo "  4242 03:10 bash /x/deploy/gpu-vm.sh serve"; }\n'
                 "phase_chat_model sarvam", {"chat.spec": "Qwen/Qwen3-32B-FP8 0.75 32768 \n"})
    st = json.loads(read("chat-switch.json"))
    check(r.returncode == 0 and st["state"] == "ready" and "waiting for: 4242" in r.stdout
          and "start RedHatAI/sarvam-30b-FP8-dynamic" in read("trace"),
          "a serve finishing its check holds the lock: the switch waits for it, then runs")

    r, read = vm(busy + 'lock_holders() { printf "  777 2-01:00:00 bash /x/deploy/gpu-vm.sh ocr\\n  778 1:00 tee x\\n"; }\n'
                 "phase_chat_model sarvam", {"chat.spec": "Qwen/Qwen3-32B-FP8 0.75 32768 \n"})
    st = json.loads(read("chat-switch.json"))
    check(r.returncode != 0 and st["state"] == "failed" and "gpu-vm.sh ocr" in st["message"]
          and "\n" not in st["message"] and read("trace") == "",
          "another run (the OCR) holds it: refused, the message names it (one line, valid JSON)")

    r, read = vm("phase_chat_model nope")
    check(r.returncode != 0 and "unknown answer model" in (r.stdout + r.stderr), "an unknown key is refused")

# ── chat_model.py: starting a switch ─────────────────────────────────────────
root = tmp / "app"
(root / "deploy").mkdir(parents=True)
shutil.copy(REPO / "deploy" / "chat-models.conf", root / "deploy" / "chat-models.conf")
sd = root / ".storage" / "state" / "gpu-vm"
sd.mkdir(parents=True)
(sd / "chat.spec").write_text("Qwen/Qwen3-32B-FP8 0.75 32768 \n", encoding="utf-8")
fake = root / "deploy" / "gpu-vm.sh"           # writes what the real one writes when done
fake.write_text("""sleep 1
printf '{"state": "ready", "key": "%s", "message": "done", "at": "2026-10-13T00:00:00Z", "pid": %s}' "$2" "$$" \
  > .storage/state/gpu-vm/chat-switch.json
""", encoding="utf-8")
cm.REPO, cm.CONF, cm.SCRIPT, cm.STATE_DIR, cm.LOG = (root, root / "deploy" / "chat-models.conf", fake,
                                                     sd, root / "logs" / "chat-switch.log")
os.environ.update(LLM_PROVIDER="gpu", LLM_BASE_URL="http://127.0.0.1:8000/v1")
served = {"model": "Qwen/Qwen3-32B-FP8"}
ocr = {"up": False}
cm.served_model = lambda: served["model"]
cm._port_open = lambda port: ocr["up"] and port in (8001, 8002)

check(cm.managed(), "managed: this machine runs the model server itself")
os.environ["LLM_MANAGE_SERVER"] = "0"
check(not cm.managed(), "a manually served model cannot be replaced from the model picker")
os.environ.pop("LLM_MANAGE_SERVER")
for key, why in (("nope", "Unknown model"), ("qwen", "already answering")):
    try:
        cm.start_switch(key)
        raise AssertionError(key)
    except ValueError as e:
        check(why in str(e), f"refused: {why.lower()}")
ocr["up"] = True
try:
    cm.start_switch("sarvam")
    raise AssertionError("ocr")
except ValueError as e:
    check("OCR" in str(e), "refused while the OCR uses the GPU")
ocr["up"] = False

if BASH and Path(BASH).exists():
    started = cm.start_switch("sarvam", "admin")
    st = cm.status()
    check(st["switching"] and st["switch"]["key"] == "sarvam" and started["label"] == "Sarvam-30B",
          "switch started: the page sees 'switching' at once")
    try:
        cm.start_switch("sarvam")
        raise AssertionError("twice")
    except ValueError as e:
        check("already running" in str(e), "a second switch while one runs is refused")
    check(cm.friendly_error(Exception("connection refused")).startswith("The answer model is being switched to Sarvam-30B"),
          "a failed answer during the switch gets a plain explanation")
    for _ in range(100):
        if not cm.status()["switching"]:
            break
        time.sleep(0.1)
    served["model"] = "RedHatAI/sarvam-30b-FP8-dynamic"
    st = cm.status()
    check(not st["switching"] and st["current"] == "sarvam" and st["current_label"] == "Sarvam-30B"
          and cm.friendly_error(Exception("x")) is None and "switch to sarvam by admin" in cm.LOG.read_text(encoding="utf-8"),
          "the switch ended: Sarvam answering, logged with who asked")

# a 'switching' left by a process that is gone reads as failed
(sd / "chat-switch.json").write_text(json.dumps({"state": "switching", "key": "qwen", "message": "",
                                                  "at": "2026-01-01T00:00:00Z", "pid": 999999}), encoding="utf-8")
check(cm.switch_status()["state"] == "failed", "a stale 'switching' (process gone) reads as failed")

# ── the admin routes ─────────────────────────────────────────────────────────
from flask import Flask   # noqa: E402

app = Flask(__name__)
app.register_blueprint(cm.blueprint())
c = app.test_client()
got = c.get("/api/admin/chat-model").json
check(got["success"] and got["available"] and [x["key"] for x in got["choices"]][:2] == ["qwen", "sarvam"]
      and got["current"] == "sarvam", "GET: the choices and the model answering")
check(c.post("/api/admin/chat-model", json={"key": "sarvam"}).status_code == 409, "POST of the current model is 409")

# ── llm_client follows the switch ────────────────────────────────────────────
class R:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


serving = {"id": "Qwen/Qwen3-32B-FP8"}
lc.requests.get = lambda url, **_: R({"data": [{"id": serving["id"], "max_model_len": 32768}]})
lc.requests.post = lambda url, json=None, **_: R({"count": 100})
cli = lc.GpuLLM("http://127.0.0.1:8000/v1", model="Qwen/Qwen3-32B-FP8")    # LLM_MODEL pinned to Qwen
check(cli.model == "Qwen/Qwen3-32B-FP8", "client: Qwen served")
cli.count_tokens("नमस्ते")
serving["id"] = "RedHatAI/sarvam-30b-FP8-dynamic"
cli._checked -= lc.REDISCOVER_SECONDS + 1                                   # time passes
body, _ = cli._body("sys", "q", 800, 0.2, False, None, False)
check(cli.model == "RedHatAI/sarvam-30b-FP8-dynamic" and body["model"] == cli.model
      and body["messages"][-1]["content"] == "<think></think>" and "नमस्ते" not in cli._count_cache,
      "client: after a switch it answers with Sarvam (even with LLM_MODEL=Qwen), its counts reset")

print(f"\nALL {len(PASSED)} CHAT-MODEL TESTS PASSED")
