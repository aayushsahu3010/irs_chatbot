"""Model metadata pass (core/02_optimization/doc_model_meta.py) — the guardrails, with a fake model.

Run:  uv run python tests/test_doc_model_meta.py
"""
from importlib import import_module
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
mm = import_module("02_optimization.doc_model_meta")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


DOC = """<!-- Page 1 -->

## छत्तीसगढ़ शासन सामान्य प्रशासन विभाग

क्रमांक एफ 1-2/2026/1-3 नवा रायपुर, दिनांक 14/08/2026

विषय: स्वतंत्रता दिवस समारोह 2026 के आयोजन बाबत।

सभी जिलों में 15 अगस्त 2026 को समारोह आयोजित किया जाएगा। जानकारी दिनांक 20.08.2026 तक भेजें।

(हेमंत कुमार पाण्डेय) अवर सचिव
"""

REC = {"doc_id": "d1", "doc_dir": "d1", "title": None, "title_source": None, "doc_type": "other",
       "doc_type_source": "no rule matched", "subject": None, "order_number": "एफ 1-2/2026/1-3",
       "issue_date": "2026-08-14", "issuing_office": "सामान्य प्रशासन विभाग", "scope": "state",
       "entities": {"people": [{"name": "हेमंत कुमार पाण्डेय", "post": "अवर सचिव", "as_of": "2026-08-14",
                                 "role": "signatory"}]},
       "listing": {"title": "Independence Day 2026"}, "source_url": "https://gad.cg.gov.in/x.pdf"}

GOOD = {"title_hi": "स्वतंत्रता दिवस समारोह 2026 के आयोजन संबंधी निर्देश",
        "title_en": "Instructions for Independence Day 2026 celebrations",
        "doc_type": "circular", "topics": ["events"],
        "summary_hi": "सभी जिलों में 15 अगस्त 2026 को समारोह आयोजित करने के निर्देश; जानकारी 20.08.2026 तक भेजनी है।",
        "summary_en": "All districts to hold celebrations on 15 August 2026; reports due by 20.08.2026.",
        "applies_to": "सभी जिले", "effective": "", "deadline": "20.08.2026",
        "people": [{"name": "हेमंत कुमार पाण्डेय", "post": "अवर सचिव"}], "scope": "state"}


def main():
    text = mm.excerpt(DOC)
    # ── the evidence check ───────────────────────────────────────────────────
    check(mm.unsupported_numbers("15 अगस्त 2026 और 20.08.2026", text) == [], "numbers from the text pass")
    check(mm.unsupported_numbers("₹ 5,000 करोड़ का प्रावधान", text) == ["5000"], "an invented amount is caught")
    check(mm.unsupported_numbers("वर्ष 2026-27", "वर्ष 2026-2027 का बजट") == [], "year ranges match both ways")
    check(mm.name_supported("श्री हेमंत कुमार पाण्डेय", text) and not mm.name_supported("रमेश साहू", text),
          "a name must be in the text (honorifics ignored)")

    kept, problems = mm.check({**GOOD, "summary_en": "Budget of 5,000 crore", "deadline": "31.12.2026",
                               "people": GOOD["people"] + [{"name": "रमेश साहू", "post": "सचिव"}]}, text)
    check(kept["summary_en"] is None and kept["deadline"] == "" and len(kept["people"]) == 1
          and any("रमेश" in p for p in problems),
          "unsupported summary / deadline / person are dropped, with the reason recorded")

    # ── one document, with a retry for a bad summary ─────────────────────────
    calls = []

    def fake_chat(system, user):
        calls.append(user)
        if len(calls) == 1:
            return json.dumps({**GOOD, "summary_hi": "कुल 999 करोड़ का बजट।"})   # invented number
        return json.dumps(GOOD)

    res = mm.run_one(REC, DOC, fake_chat)
    check(res["status"] == "ok" and len(calls) == 2 and "previous summary" in calls[1]
          and res["out"]["summary_hi"] == GOOD["summary_hi"],
          "a summary with an invented number is regenerated once, and the clean one kept")
    check("website label (may be wrong): Independence Day 2026" in calls[0] and "Document text:" in calls[0],
          "the prompt carries the document text and the website label marked as possibly wrong")

    # ── merging into the rules record ────────────────────────────────────────
    rec = json.loads(json.dumps(REC))
    m = {"status": "ok", "out": res["out"], "model": "Qwen/Qwen3-32B-FP8"}
    mm.apply(rec, m)
    check(rec["title"] == GOOD["title_hi"] and rec["title_source"] == "model"
          and rec["title_en"] == GOOD["title_en"] and rec["doc_type"] == "circular"
          and rec["doc_type_source"] == "model" and rec["topics"] == ["events"]
          and rec["key_facts"] == {"applies_to": "सभी जिले", "deadline": "20.08.2026"},
          "the model fills a missing title and an 'other' type, marked as model")
    check([p["name"] for p in rec["entities"]["people"]] == ["हेमंत कुमार पाण्डेय"],
          "a person already known from the rules is not added twice")
    strong = {**json.loads(json.dumps(REC)), "title": "विषय पंक्ति का शीर्षक", "title_source": "subject_line",
              "doc_type": "order", "doc_type_source": "printed: order"}
    mm.apply(strong, m)
    check(strong["title"] == "विषय पंक्ति का शीर्षक" and strong["doc_type"] == "order"
          and strong["title_model"] == GOOD["title_hi"],
          "the document's own subject line and printed type are never overwritten")
    mm.apply(rec, None)
    check(rec["title"] is None and rec["doc_type"] == "other",
          "merging is repeatable: without a model output the rules record comes back")
    m2 = {"status": "ok", "out": {**res["out"], "title_hi": "नया शीर्षक"}, "model": "m"}
    mm.apply(rec, m2)
    check(rec["title"] == "नया शीर्षक", "a newer model output replaces the older one")

    # ── a schema that vLLM can enforce ───────────────────────────────────────
    s = mm.SCHEMA
    check(set(s["required"]) == set(s["properties"]) and s["properties"]["topics"]["items"]["enum"] == mm.TOPICS,
          "every field required; topics from the fixed list")

    run_against_a_server()
    print(f"\nALL {len(PASSED)} MODEL-METADATA TESTS PASSED")


def run_against_a_server():
    """The whole run, against a fake vLLM: a server that rejects the request must stop
    the run at the first document (it used to fail every document and end 'done')."""
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))
    import llm_client

    state = {"reject": True, "calls": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(200, {"data": [{"id": "m", "max_model_len": 32768}]})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            if self.path.endswith("/tokenize"):
                return self._send(200, {"count": 500})
            state["calls"] += 1
            if state["reject"]:
                return self._send(400, {"error": "unsupported JSON schema feature"})
            self._send(200, {"choices": [{"message": {"content": json.dumps(GOOD)}, "finish_reason": "stop"}]})

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["LLM_BASE_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    llm_client._client = None
    root = Path(tempfile.mkdtemp())
    docs = {}
    for i in range(5):
        (root / "stage2" / f"d{i}").mkdir(parents=True)
        (root / "stage2" / f"d{i}" / "structured.md").write_text(DOC, encoding="utf-8")
        docs[f"d{i}"] = {**REC, "doc_id": f"d{i}", "doc_dir": f"d{i}"}
    (root / "doc_metadata.json").write_text(json.dumps({"documents": docs}, ensure_ascii=False), encoding="utf-8")
    try:
        try:
            mm.run(root, workers=2, log=lambda *_: None)
            stopped = None
        except SystemExit as e:
            stopped = str(e)
        check(stopped and "first document failed" in stopped and "unsupported JSON schema" in stopped
              and state["calls"] == 1,
              "a server that rejects the request stops the run at the first document, with its reason")
        state["reject"] = False
        _cache, done, failed = mm.run(root, workers=2, log=lambda *_: None)
        check(len(done) == 5 and failed == 0 and all(_cache[d]["status"] == "ok" for d in done),
              "with a working server every document is read (first alone, then in parallel)")
        _cache, done, failed = mm.run(root, workers=2, log=lambda *_: None)
        check(done == [], "a re-run reads nothing that is already done")
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
