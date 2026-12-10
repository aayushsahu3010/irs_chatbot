"""Tests for the small-window answer path: answer_prompt.py, llm_client.py and their
wiring in rag_pipeline / thinking_mode.

Run:  uv run python tests/test_answer_prompt.py

No model, no GPU: a fake vLLM server answers /v1/models, /tokenize and
/v1/chat/completions and records every request body, so the assertions check what
would actually be sent to the GPU model — thinking on/off, the JSON schema, the
answer budget, the window fit — and what the user gets back (numbered [n]
citations matching a numbered Sources list, unsupported figures flagged).
"""
import json
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "core" / "04_embeddings_and_kg" / "scripts"
sys.path.insert(0, str(REPO / "core"))
sys.path.insert(0, str(SCRIPTS))

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── fake vLLM ────────────────────────────────────────────────────────────────
class Fake:
    bodies: list = []
    window = 32768
    model = "qwen-test"
    condensed = "अनुकंपा नियुक्ति के लिए आयु सीमा क्या है?"      # the follow-up rewrite
    reply = "2026-27 में पूंजीगत व्यय ₹26,500 करोड़ है [1]। पिछले वर्ष यह ₹99,999 करोड़ था [2]।"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.endswith("/v1/models"):
            return self._json({"data": [{"id": Fake.model, "max_model_len": Fake.window}]})
        self._json({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            text = body.get("prompt") or json.dumps(body.get("messages"), ensure_ascii=False)
            return self._json({"count": max(1, len(text) // 4)})
        Fake.bodies.append(body)
        prompt_tokens = max(1, len(json.dumps(body.get("messages"), ensure_ascii=False)) // 4)
        if prompt_tokens + body.get("max_tokens", 0) > Fake.window:
            return self._json({"error": "context length exceeded"}, 400)
        if body.get("response_format"):
            schema = body["response_format"]["json_schema"]["schema"]
            if "question" in schema["properties"]:
                content = json.dumps({"question": Fake.condensed}, ensure_ascii=False)
            elif "archetype" in schema["properties"]:
                content = json.dumps({"archetype": "FACTUAL", "reasoning": "one lookup",
                                      "sub_questions": ["पूंजीगत व्यय 2026-27"]})
            else:
                content = json.dumps({"sufficient": True, "gaps": [], "next_questions": []})
        else:
            content = Fake.reply
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in (content[:20], content[20:]):
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]}, ensure_ascii=False)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._json({"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update({"LLM_PROVIDER": "gpu", "LLM_BASE_URL": f"http://127.0.0.1:{srv.server_address[1]}/v1",
                   "LLM_MODEL": "", "PIPELINE": os.environ.get("PIPELINE", "fg")})
os.environ.pop("ANSWER_THINKING", None)
os.environ.pop("REFERENCE_NOTE", None)

import answer_prompt as ap                                   # noqa: E402
import llm_client                                            # noqa: E402

# ═════════════════════════════════════════════════════════════════════════════
# 1. answer_prompt — pure
# ═════════════════════════════════════════════════════════════════════════════
RAW = ("# Chunk 3\nDocument: abc\nPages: 2-3\nTokens: 400\nHeadings: ['बजट सारांश', 'x']\n\n---\n\n"
       "सारणी 2.1 राज्य का बजट सारांश (राशि करोड़ में)\n| मद | 2025-26 | 2026-27 |\n|---|---|---|\n"
       "| राजस्व प्राप्तियां | 1,25,000 | 1,40,200 |\n| पूंजीगत व्यय | 16,300 | 26,500 |\n")
check(ap.chunk_meta(RAW) == ("2-3", "बजट सारांश"), "pages and first heading read from the chunk header")

long_table = "शीर्षक\n| मद | 2026-27 |\n" + "\n".join(f"| अन्य मद {i} | {i}00 |" for i in range(200)) + "\n| पूंजीगत व्यय | 26,500 |"
t = ap.trim_passage(long_table, ["पूंजीगत", "व्यय"], 120)
check("पूंजीगत व्यय | 26,500" in t and "| मद | 2026-27 |" in t and "…" in t,
      "a long table is trimmed to the matching row, its header line kept, gaps marked")
check(llm_client.estimate_tokens(t) <= 160, "the trimmed passage respects the budget")
head = ap.trim_passage("पहली पंक्ति\n" + "\n".join("कुछ और पाठ यहाँ" for _ in range(300)), ["xyz"], 100)
check(head.startswith("पहली पंक्ति") and head.endswith("…"),
      "with no matching words, the start of the passage is kept")


def hit(source, chunk, text, score=1.0):
    return {"point": types.SimpleNamespace(id=f"{source}-{chunk}",
                                           payload={"source": source, "chunk": chunk, "text": text}),
            "score": score}


def clean(raw):
    i = raw.find("\n---\n")
    return raw[i + 5:].strip() if 0 <= i <= 400 else raw


def label(source):
    return (f"{source} title", f"https://x.test/{source}.pdf")


results = [hit("docA", 3, RAW), hit("docB", 1, "Header\n---\nपिछले वर्ष 2025-26 में व्यय 16,300 करोड़।"),
           hit("docA", 1, "# Chunk 1\nPages: 1\n\n---\n\nपरिचय पाठ।"), hit("docC", 1, "x" * 5000)]
ev, docs = ap.build_evidence(results, budget=600, count=llm_client.estimate_tokens, clean=clean,
                             label=label, terms=["पूंजीगत"])
check([d.source for d in docs][:2] == ["docA", "docB"] and docs[0].n == 1 and docs[1].n == 2,
      "documents are numbered [1], [2] in rank order")
check(ev.index("परिचय पाठ") < ev.index("सारणी 2.1"),
      "a document's passages are shown in reading order (chunk 1 before chunk 3)")
check(ev.count("[1] docA title") == 1, "one header per document, not per chunk")
check(sum(llm_client.estimate_tokens(p) for p in ev.split("\n\n")) <= 700,
      "evidence stays within the token budget (the oversized passage is left out)")

user = ("Passages:\n" + ev + "\n\nQuestion: 2026-27 में पूंजीगत व्यय?\n\nAnswer in Hindi.")
bad = ap.unsupported_numbers("पूंजीगत व्यय ₹26,500 करोड़ [1]। पिछला 16,300 [2]। नया 77,777 [1]।", user)
check(bad == ["77777"], f"a figure in no passage is flagged; real ones pass ({bad})")
check(ap.unsupported_numbers("व्यय 1,40,200 करोड़ है [2].", user) == ["140200"],
      "a real figure cited to the WRONG document is flagged")
check(ap.unsupported_numbers("2026-27 में [1] 3 बिंदु", user, "2026-27 में पूंजीगत व्यय?") == [],
      "single digits, [n] markers and figures from the question are not flagged")
check(ap.unsupported_numbers("2024-25 बजट अनुमान: ₹22,300 करोड़ [1]।",
                              "Passages:\n[1] x\n2024-2025 बजट अनुमान 22300.00\n\nQuestion: q") == [],
      "'2024-25' in the answer matches '2024-2025' in the document (no false 24/25)")
check(ap.unsupported_numbers("2027-28 में ₹22,300 [1]।",
                              "Passages:\n[1] x\n2024-2025 बजट अनुमान 22300.00\n\nQuestion: q") == ["FY2027-2028"],
      "a year range the documents never mention is still caught")
check(llm_client.estimate_tokens(ap.RULES) + llm_client.MIN_ANSWER_TOKENS + llm_client.SAFETY_TOKENS < 2048,
      "the current answer rules leave room for an answer in the smallest supported window")

# ═════════════════════════════════════════════════════════════════════════════
# 2. the GPU path in rag_pipeline, against the fake server
# ═════════════════════════════════════════════════════════════════════════════
import rag_pipeline as rp                                    # noqa: E402
# pipeline_config intentionally refreshes chat routing from the real .env.
# Restore the test-only endpoint after that import; never contact a real model.
os.environ.update(LLM_BASE_URL=f"http://127.0.0.1:{srv.server_address[1]}/v1", LLM_MODEL="", LLM_API_KEY="")
llm_client._client = None

real = [hit("docA", 3, RAW), hit("docB", 1, "Header\n---\nपिछले वर्ष व्यय ₹16,300 करोड़ था।")]
system, user, sources, lang = rp.build_answer_messages("2026-27 में पूंजीगत व्यय कितना है?", real)
check("[1]" in user and "[2]" in user and len(sources) == 2, "the prompt numbers documents; sources match")
check("STANDING FACTS" not in user, "no reference note in the prompt")
check(any("/tokenize" for _ in [0]) and llm_client.client()._tokenize_ok is True,
      "token counts come from the server's /tokenize")

Fake.bodies.clear()
answer = rp.generate_answer("2026-27 में पूंजीगत व्यय कितना है?", real)
b = Fake.bodies[-1]
check(b["chat_template_kwargs"] == {"enable_thinking": False}, "normal answers: thinking OFF")
check(b["max_tokens"] == ap.ANSWER_TOKENS and "response_format" not in b,
      f"normal answers: the answer budget ({b['max_tokens']}), no JSON schema")
check("[1]" in answer and "**स्रोत:**\n[1] docA" in answer and "\n[2] docB" in answer,
      "the answer keeps its [n] markers and the Sources list is numbered to match")
check(rp.check_answer(Fake.reply, user) == ["99999"], "the invented figure in the reply is caught")

Fake.bodies.clear()
txt, _ = rp.call_llm("sys", "Question: x", thinking=False, json_schema={"type": "object", "properties": {"archetype": {}}})
check(Fake.bodies[-1]["response_format"]["type"] == "json_schema" and json.loads(txt)["archetype"] == "FACTUAL",
      "structured output: the schema is sent and valid JSON comes back")

streamed = "".join(rp.call_llm_stream("sys", "Question: x"))
check(streamed == Fake.reply and Fake.bodies[-1]["stream"] is True, "streaming yields the whole reply")

Fake.window = 4096
client2 = llm_client.GpuLLM(os.environ["LLM_BASE_URL"])
try:
    client2.chat("s", "क " * 20000, max_tokens=2000)
    check(False, "an oversized prompt must not be sent")
except llm_client.LLMClientError as e:
    check("prompt too long" in str(e), "a prompt that cannot fit the window fails loudly, not truncated")
Fake.bodies.clear()
client3 = llm_client.GpuLLM(os.environ["LLM_BASE_URL"])
client3.chat("s", "क " * 4000, max_tokens=3000)           # ~2,000-token prompt, 4,096 window
check(Fake.bodies[-1]["max_tokens"] < 3000, "an answer budget that does not fit is trimmed to the window")
Fake.window = 32768

# ═════════════════════════════════════════════════════════════════════════════
# 3. thinking mode on the GPU path
# ═════════════════════════════════════════════════════════════════════════════
import thinking_mode as tm                                   # noqa: E402

trace = tm.Trace() if hasattr(tm, "Trace") else None
if trace is None:
    class _T:
        def add(self, *a, **k):
            pass
    trace = _T()
Fake.bodies.clear()
subs, arch = tm._plan("2026-27 में पूंजीगत व्यय कितना है?", trace)
pb = Fake.bodies[-1]
check(arch == "FACTUAL" and subs == ["पूंजीगत व्यय 2026-27"], "PLAN parses the schema-enforced JSON")
check(pb["chat_template_kwargs"] == {"enable_thinking": False} and "response_format" in pb,
      "PLAN runs with thinking off and a JSON schema")
Fake.bodies.clear()
suff, nxt = tm._assess("2026-27 में पूंजीगत व्यय कितना है?", real, trace, 1)
check(suff is True and nxt == [] and "response_format" in Fake.bodies[-1], "ASSESS uses the schema too")
Fake.bodies.clear()
out, shown = tm._synthesize("2026-27 में पूंजीगत व्यय कितना है?", real, [], "FACTUAL", trace)
sb = Fake.bodies[-1]
check(sb["chat_template_kwargs"] == {"enable_thinking": True}, "thinking-mode synthesis: thinking ON")
check(sb["max_tokens"] == ap.SYNTH_ANSWER_TOKENS + ap.THINK_TOKENS,
      f"synthesis budget = answer + thinking ({sb['max_tokens']})")
check("Document timeline" in sb["messages"][1]["content"] and "[1]" in sb["messages"][1]["content"],
      "synthesis prompt carries the timeline and numbered evidence")
check("\n[1] docA" in out and "\n[2] docB" in out, "synthesis answer ends with the numbered Sources list")
check([r["rank"] for r in shown] == [1, 2]
      and [r["point"].payload["source"] for r in shown] == ["docA", "docB"],
      "thinking mode's sources panel = the documents the answer was given, numbered like [n]")

# ═════════════════════════════════════════════════════════════════════════════
# 4. after the answer: sources shown or hidden, the panel matches the list
# ═════════════════════════════════════════════════════════════════════════════
ug = rp.answer_is_ungrounded
check(not ug("नहीं, अनुकंपा नियुक्ति के लिए परीक्षा आवश्यक नहीं है [1]।"),
      "a cited answer that states a negative fact keeps its sources")
check(not ug("राशि ₹50 करोड़ है [1]। स्वीकृति की तिथि दस्तावेज़ों में नहीं दी गई है।"),
      "a cited answer that also notes a missing detail keeps its sources")
check(ug("दिए गए दस्तावेज़ों में इस प्रश्न की जानकारी उपलब्ध नहीं है।"),
      "an uncited not-found reply hides the sources")
check(ug("The passages do not mention the 2019 amendment."), "English not-found reply hides the sources")
check(ug("") and ug("<think>नहीं मिला [1]</think>\n\n"), "empty answer / a thought with nothing after it: hidden")
check(not ug("<think>the documents do not say much</think>\nThe limit is 35 years [2]."),
      "a 'not found' inside the model's thinking does not hide a cited answer")
srcs = rp.Sources([("docA", None), ("Main Budget", None), ("Main Budget", None)], ["docA", "docX", "docY"])
from types import SimpleNamespace as _NS                     # noqa: E402
ctx = [{"point": _NS(id=i, payload={"source": s, "text": "t"}), "score": 1.0, "rank": i}
       for i, s in enumerate(["docY", "docZ", "docA", "docA", "docX"], 1)]
panel = rp.results_for_sources(ctx, srcs)
check([(r["point"].payload["source"], r["rank"]) for r in panel] == [("docA", 1), ("docX", 2), ("docY", 3)],
      "panel: one entry per document the answer was given, in [n] order — two 'Main Budget' "
      "pages stay two, a retrieved-but-unused document (docZ) is left out")
final, tail, disp = rp.finish_answer("The cap is ₹5 crore [1].\n\nSources:\n- abc123def456.pdf",
                                     user="Passages:\n[1] docA\n₹5 crore\n\nQuestion: q",
                                     question="q", sources=srcs, lang="en", context_results=ctx)
check("abc123def456" not in final and final.rstrip().endswith("[1] docA") and "Main Budget" not in tail
      and tail.startswith("\n\n**Sources:**") and len(disp) == 1,
      "finish_answer: the model's own source list is cut, ours appended — only the cited document, "
      "in the list and in the panel")
final3, tail3, disp3 = rp.finish_answer("The cap is ₹5 crore [1]; the budget lists it [3].",
                                        user="Passages:\n[1] docA\n₹5 crore\n\nQuestion: q",
                                        question="q", sources=srcs, lang="en", context_results=ctx)
check("[1] docA" in tail3 and "[3] Main Budget" in tail3 and "[2]" not in tail3
      and [r["rank"] for r in disp3] == [1, 3],
      "cited [1] and [3]: both listed under their own numbers, the uncited [2] left out")
final2, tail2, disp2 = rp.finish_answer("The passages do not state this.", user="Passages:\n\nQuestion: q",
                                        question="q", sources=srcs, lang="en", context_results=ctx)
check(tail2 == "" and disp2 == [] and "Sources" not in final2, "finish_answer: no sources under a not-found reply")

for uncited in [
    "Hello! How can I help?",
    'The question "hii" is not answerable from the provided passages.',
    "The answer was not supplied in these documents.",
    "The allocation is 500 crore.",
    "The allocation is 500 crore [99].",
    "<think>Passage [1] looks relevant.</think>\nHello!",
    "Hello!\nSources:\n[1] docA",
    "Sources:\n[1] docA",
]:
    final, tail, display = rp.finish_answer(uncited, user="Passages:\n\nQuestion: hi",
                                           question="hi", sources=srcs, lang="en", context_results=ctx)
    check(not display and not tail and "Sources:" not in llm_client.strip_thinking(final),
          f"no source list/drawer without a valid answer-body citation: {uncited[:60]!r}")
final, tail, display = rp.finish_answer(
    "<think>\nSources:\n[2] internal note\n</think>\nThe cap is 35 [1].\nSources:\n[2] Main Budget",
    user="Passages:\n[1] docA\n35\n\nQuestion: q", question="q", sources=srcs, lang="en", context_results=ctx)
check([r['rank'] for r in display] == [1] and '[2] Main Budget' not in tail
      and 'The cap is 35 [1].' in final,
      "citations in thinking or a model-written source list do not attach unrelated documents")

# ═════════════════════════════════════════════════════════════════════════════
# 5. follow-up questions in the current chat
# ═════════════════════════════════════════════════════════════════════════════
hist = rp.clean_history([
    {"question": "पुराना प्रश्न", "answer": "x"},                   # beyond the last 3: dropped
    "not a turn", {"answer": "no question"},                        # malformed: dropped
    {"question": "अनुकंपा नियुक्ति की पात्रता?", "answer": "<think>…</think>पात्रता … [1]\n\n**स्रोत:**\n[1] doc"},
    {"question": "q2", "answer": "a2 " * 1000},
])
check([t["question"] for t in hist] == ["अनुकंपा नियुक्ति की पात्रता?", "q2"]
      and "स्रोत" not in hist[0]["answer"] and "think" not in hist[0]["answer"]
      and len(hist[1]["answer"]) <= 1500 + 2,
      "history: last turns only, malformed dropped, Sources list and thinking cut, length capped")
Fake.bodies.clear()
check(rp.standalone_question("और इसकी आयु सीमा?", []) == "और इसकी आयु सीमा?" and not Fake.bodies,
      "no history: the question is used as asked, no model call")
sq = rp.standalone_question("और इसकी आयु सीमा?", hist)
cb = Fake.bodies[-1]
check(sq == Fake.condensed and cb["chat_template_kwargs"] == {"enable_thinking": False}
      and "question" in cb["response_format"]["json_schema"]["schema"]["properties"]
      and "अनुकंपा नियुक्ति की पात्रता?" in cb["messages"][1]["content"],
      "a follow-up is rewritten from the chat (thinking off, JSON schema, the turns in the prompt)")
Fake.condensed = "x" * 2000
check(rp.standalone_question("और इसकी?", hist) == "और इसकी?", "an implausibly long rewrite falls back to the question")
Fake.condensed = ""
check(rp.standalone_question("और इसकी?", hist) == "और इसकी?", "an empty rewrite falls back to the question")
system, user, sources, lang = rp.build_answer_messages(
    "अनुकंपा नियुक्ति के लिए आयु सीमा क्या है?", real, history=hist, asked="and its age limit?")
check(user.index("Earlier in this conversation") < user.index("Passages:")
      and "Question: अनुकंपा नियुक्ति के लिए आयु सीमा क्या है?" in user and lang == "en",
      "answer prompt: the chat before the passages, the standalone question asked, "
      "the language of the user's own words")
_cc = rp.CHAT_CONTEXT
rp.CHAT_CONTEXT = False
check(rp.clean_history([{"question": "q", "answer": "a"}]) == [], "CHAT_CONTEXT=0: no history is used")
rp.CHAT_CONTEXT = _cc

# Match the manually served AWQ server: alias + 2048 window, while the old
# configured model still says Qwen. Large retrieved evidence must be repacked.
Fake.model, Fake.window = "sarvam-105b", 2048
llm_client._client = llm_client.GpuLLM(os.environ["LLM_BASE_URL"], model="Qwen/Qwen3-32B-FP8")
large = [hit(f"doc{i}", i, "Budget details\n" + "The allocation is 500 crore.\n" * 70) for i in range(6)]
system, user, sources, _ = rp.build_answer_messages("What is the allocation?", large)
check(llm_client.client().model == "sarvam-105b" and llm_client.client().window == 2048,
      "Sarvam-105B AWQ: discover the served alias and actual window despite stale LLM_MODEL")
Fake.bodies.clear()
rp.call_llm(system, user, thinking=False)
b = Fake.bodies[-1]
check(b["model"] == "sarvam-105b" and b["messages"][-1]["content"] == "<think></think>"
      and b["max_tokens"] >= 768 and len(sources) > 0,
      "Sarvam-105B: evidence and a useful answer fit 2048, citations kept, no-thinking prefill used")
check("".join(rp.call_llm_stream(system, user, thinking=False)) == Fake.reply,
      "Sarvam-105B: the same bounded prompt works for streaming")
trace = tm.Trace()
tm._assess("What is the allocation?", large, trace, 1)
check(Fake.bodies[-1].get("response_format", {}).get("type") == "json_schema"
      and not any(s.get("detail", {}).get("error") for s in trace.steps),
      "Sarvam-105B: assessment also fits the small window and keeps structured output")
tm._synthesize("What is the allocation?", large, [], "FACTUAL", trace)
check(Fake.bodies[-1]["model"] == "sarvam-105b"
      and "response_format" not in Fake.bodies[-1],
      "Sarvam-105B: thinking-mode synthesis fits the server window")

srv.shutdown()
print(f"\nALL {len(PASSED)} ANSWER-PROMPT TESTS PASSED")
