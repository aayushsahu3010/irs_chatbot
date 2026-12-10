"""Answer-model client (core/04_embeddings_and_kg/scripts/llm_client.py) — what it
sends to the vLLM server, without a server:
  · thinking off on a Sarvam model: the reply is started with an empty think block
    (continue_final_message), so the model cannot think its way past the answer
  · not for Qwen (its template already writes the empty block), not with thinking on,
    not when LLM_NOTHINK_PREFILL=off
  · the token count asks /tokenize for the same continued prompt
  · strip_thinking also drops a thought that was cut off (no closing tag)

Run:  uv run python tests/test_llm_client.py
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
import llm_client as lc   # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


class FakeResponse:
    status_code = 200

    def __init__(self, count):
        self._count = count

    def json(self):
        return {"count": self._count}


SENT = []


def fake_post(url, json=None, headers=None, timeout=None, **_):
    SENT.append((url, json))
    return FakeResponse(1000)


lc.requests.post = fake_post


def client(model):
    c = lc.GpuLLM("http://model.test/v1", model=model)
    c._window = 32768                     # known: no /v1/models call
    c._checked = float("inf")
    return c


SARVAM, QWEN = "RedHatAI/sarvam-30b-FP8-dynamic", "Qwen/Qwen3-32B-FP8"

# ── the started reply ────────────────────────────────────────────────────────
check(lc.nothink_prefill(SARVAM) == "<think></think>" and lc.nothink_prefill("sarvamai/sarvam-30b") == "<think></think>",
      "auto: Sarvam models get the empty think block")
check(lc.nothink_prefill(QWEN) == "", "auto: Qwen gets nothing (its template writes the block)")

SENT.clear()
body, prompt = client(SARVAM)._body("sys", "question", 1500, 0.2, False, None, True)
msgs = body["messages"]
check(msgs[-1] == {"role": "assistant", "content": "<think></think>"}
      and body["continue_final_message"] is True and body["add_generation_prompt"] is False
      and body["chat_template_kwargs"] == {"enable_thinking": False} and body["stream"] is True,
      "Sarvam, thinking off: reply started with <think></think>, continue_final_message")
tok = [j for u, j in SENT if u.endswith("/tokenize")][-1]
check(tok["continue_final_message"] is True and tok["add_generation_prompt"] is False
      and tok["messages"][-1]["role"] == "assistant" and prompt == 1000,
      "the token count is asked for the same continued prompt")

body, _ = client(SARVAM)._body("sys", "question", 1500, 0.2, True, None, False)
check(body["messages"][-1]["role"] == "user" and "continue_final_message" not in body
      and body["chat_template_kwargs"] == {"enable_thinking": True},
      "Sarvam, thinking on: no started reply")

SENT.clear()
body, _ = client(QWEN)._body("sys", "question", 1500, 0.2, False, None, False)
tok = [j for u, j in SENT if u.endswith("/tokenize")][-1]
check(body["messages"][-1]["role"] == "user" and "continue_final_message" not in body
      and tok["add_generation_prompt"] is True and tok["continue_final_message"] is False,
      "Qwen, thinking off: request unchanged")

lc.NOTHINK_PREFILL = "off"
body, _ = client(SARVAM)._body("sys", "question", 1500, 0.2, False, None, False)
check(body["messages"][-1]["role"] == "user" and "continue_final_message" not in body,
      "LLM_NOTHINK_PREFILL=off turns it off")
lc.NOTHINK_PREFILL = "auto"

body, _ = client(SARVAM)._body("sys", "q", 400, 0.0, False, {"type": "object"}, False)
check(body["response_format"]["type"] == "json_schema" and body["continue_final_message"] is True,
      "JSON steps keep their schema with the started reply")

# ── strip_thinking ───────────────────────────────────────────────────────────
check(lc.strip_thinking("<think>plan</think>\nउत्तर [1]") == "उत्तर [1]", "a closed thought is removed")
check(lc.strip_thinking("<think>still thinking when the budget ran out") == "",
      "a thought cut off by the token limit is removed (nothing to show as an answer)")
check(lc.strip_thinking("<think></think>\nउत्तर") == "उत्तर", "an empty think block is removed")
check(lc.strip_thinking("plain answer") == "plain answer", "text without thinking is unchanged")

print(f"\nALL {len(PASSED)} LLM-CLIENT TESTS PASSED")
