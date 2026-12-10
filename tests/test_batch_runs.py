"""Batch test runs (core/05_webui/batch_runs.py) — the admins' Batch test panel.

A fake bot stands in for the answering code, so no model is loaded:
  · questions are answered one after another, in order, and kept on disk
  · a failed question is recorded and the run goes on; five failures in a row stop it
  · "Answer the rest" answers the pending and the failed questions only
  · Stop ends a run after its current question; a queued run waits for the one before
  · a run that was going when the app stopped comes back "stopped"
  · CSV opens in Excel (BOM, Hindi kept), with the expected answers when given
  · the HTTP routes: create / list / get / stop / resume / delete / download

Run:  uv run python tests/test_batch_runs.py
"""
import csv
import io
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core" / "05_webui"))
import batch_runs as br          # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


def wait_for(runs, rid, statuses=("done", "stopped"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        run = runs.load(rid)
        if run and run["status"] in statuses and not runs.is_active(rid):
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {rid} did not reach {statuses}: {runs.load(rid)['status']}")


class FakeBot:
    def __init__(self):
        self.asked = []
        self.fail = set()
        self.gate = None          # a threading.Event the bot waits on, when set

    def __call__(self, question, mode):
        self.asked.append(question)
        if self.gate:
            self.gate.wait(5)
        if question in self.fail:
            raise RuntimeError("The answer model failed: timeout")
        return {"answer": f"उत्तर: {question}\n\nSources:\n[1] आदेश क्र. 12",
                "sources": [{"label": "आदेश क्र. 12", "url": "https://gad.cg.gov.in/x.pdf"}],
                "retrieved": ["आदेश क्र. 12", "परिपत्र 2025"]}


tmp = Path(tempfile.mkdtemp(prefix="batch-runs-"))

# ── creating a run ───────────────────────────────────────────────────────────
bot = FakeBot()
runs = br.Runs(tmp / "a", bot)
for bad, why in [([], "no questions"), (["  ", ""], "only blank questions"), ("q1\nq2", "not a list")]:
    try:
        runs.create(bad, "normal")
        raise AssertionError(why)
    except ValueError:
        pass
check(True, "a run without questions is refused")
try:
    runs.create(["q"], "fast")
    raise AssertionError("bad mode")
except ValueError:
    check(True, "an unknown mode is refused")
try:
    runs.create([f"q{i}" for i in range(br.MAX_QUESTIONS + 1)], "normal")
    raise AssertionError("too many")
except ValueError as e:
    check(str(br.MAX_QUESTIONS) in str(e), "more than BATCH_MAX_QUESTIONS questions is refused")
check(runs.load("../../etc/passwd") is None and runs.load("x") is None, "run ids are checked (no paths)")

# ── answering ────────────────────────────────────────────────────────────────
run = runs.create(["अर्जित अवकाश कितने दिन?", {"question": " transfer policy ", "expected": "10% limit"}, ""],
                  "normal", "Leave rules", "admin")
check(run["status"] == "queued" and len(run["items"]) == 2, "blank lines are dropped, the run is queued")
done = wait_for(runs, run["id"])
check(done["status"] == "done" and all(i["status"] == "done" for i in done["items"]),
      "every question answered, the run is done")
check(bot.asked == ["अर्जित अवकाश कितने दिन?", "transfer policy"], "questions asked in order, trimmed")
it = done["items"][1]
check(it["expected"] == "10% limit" and it["answer"].startswith("उत्तर: transfer policy")
      and it["sources"][0]["url"].endswith("x.pdf") and it["retrieved"] == ["आदेश क्र. 12", "परिपत्र 2025"]
      and isinstance(it["seconds"], float), "answer, sources, retrieved documents, expected answer and time kept")
check(done["started_by"] == "admin" and done["name"] == "Leave rules" and done["finished_at"],
      "who started it, its name and finish time kept")
s = runs.summary(done)
check(s["total"] == 2 and s["answered"] == 2 and s["errors"] == 0 and "items" not in s, "summary counts")

# ── failures ─────────────────────────────────────────────────────────────────
bot.fail = {"bad1"}
run = runs.create(["ok1", "bad1", "ok2"], "normal")
done = wait_for(runs, run["id"])
check(done["status"] == "done" and [i["status"] for i in done["items"]] == ["done", "error", "done"]
      and "timeout" in done["items"][1]["error"], "a failed question is recorded and the run goes on")

bot.fail = {f"down{i}" for i in range(br.STOP_AFTER_ERRORS)}
qs = [f"down{i}" for i in range(br.STOP_AFTER_ERRORS)] + ["after1", "after2"]
run = runs.create(qs, "normal")
done = wait_for(runs, run["id"])
check(done["status"] == "stopped" and "in a row failed" in done["stop_reason"]
      and [i["status"] for i in done["items"]][-2:] == ["pending", "pending"],
      f"{br.STOP_AFTER_ERRORS} failures in a row stop the run (the bot is down)")

bot.fail = set()
bot.asked.clear()
runs.resume(run["id"])
done = wait_for(runs, run["id"])
check(done["status"] == "done" and bot.asked == qs, "Answer the rest: the failed and the pending questions")
try:
    runs.resume(run["id"])
    raise AssertionError("resume of a finished run")
except ValueError:
    check(True, "nothing to resume when every question is answered")

# ── stop, queue order ────────────────────────────────────────────────────────
bot.gate = threading.Event()
bot.asked.clear()
first = runs.create(["s1", "s2", "s3"], "normal")
second = runs.create(["t1"], "thinking")
time.sleep(0.2)
check(bot.asked == ["s1"] and runs.load(second["id"])["status"] == "queued",
      "one question at a time; the next run waits in the queue")
try:
    runs.delete(first["id"])
    raise AssertionError("delete while running")
except ValueError:
    check(True, "a running run cannot be deleted")
runs.stop(first["id"])
bot.gate.set()
done = wait_for(runs, first["id"])
check(done["status"] == "stopped" and [i["status"] for i in done["items"]] == ["done", "pending", "pending"]
      and done["stop_reason"] == "stopped by an admin", "Stop ends the run after its current question")
done2 = wait_for(runs, second["id"])
check(done2["status"] == "done" and bot.asked == ["s1", "t1"], "the queued run then runs")
bot.gate = None

bot.gate = threading.Event()
blocker = runs.create(["b1"], "normal")
queued = runs.create(["c1"], "normal")
time.sleep(0.1)
runs.stop(queued["id"])
check(runs.load(queued["id"])["status"] == "stopped", "a queued run stops at once")
bot.gate.set()
wait_for(runs, blocker["id"])
bot.gate = None

# ── restart ──────────────────────────────────────────────────────────────────
root = tmp / "b"
root.mkdir()
(root / "20261012-101500-abcdef.json").write_text(json.dumps({
    "id": "20261012-101500-abcdef", "name": "x", "mode": "normal", "created_at": "2026-10-12T10:15:00",
    "started_by": None, "status": "running", "started_at": None, "finished_at": None, "stop_reason": None,
    "items": [{"n": 1, "question": "q", "status": "pending"}]}), encoding="utf-8")
again = br.Runs(root, FakeBot())
r = again.load("20261012-101500-abcdef")
check(r["status"] == "stopped" and r["stop_reason"] == "the app restarted",
      "a run that was going when the app stopped comes back stopped")

# ── CSV ──────────────────────────────────────────────────────────────────────
run = runs.load(blocker["id"])
text = br.to_csv(run)
check(text.startswith("﻿"), "CSV starts with a BOM (Excel reads it as UTF-8)")
rows = list(csv.reader(io.StringIO(text[1:])))
check("Expected answer" not in rows[0] and rows[0][-2:] == ["Correct? (fill in)", "Notes (fill in)"],
      "no Expected column when no question has one; two columns for the reviewer")
leave = next(x for x in runs.list() if x["name"] == "Leave rules")
rows = list(csv.reader(io.StringIO(br.to_csv(runs.load(leave["id"]))[1:])))
check(rows[0][2] == "Expected answer" and rows[2][2] == "10% limit" and "\n" in rows[1][3]
      and rows[1][1] == "अर्जित अवकाश कितने दिन?", "Expected column, Hindi and line breaks kept")

# ── HTTP ─────────────────────────────────────────────────────────────────────
from flask import Flask   # noqa: E402

app = Flask(__name__)
web_bot = FakeBot()
web_runs = br.Runs(tmp / "web", web_bot)
app.register_blueprint(br.blueprint(web_runs))
c = app.test_client()
res = c.post("/api/batch/runs", json={"name": "Web", "mode": "normal",
                                       "questions": [{"question": "प्रश्न 1"}, "q2"]},
             headers={"X-Gad-User": "admin"})
check(res.status_code == 201 and res.json["run"]["total"] == 2, "POST creates a run")
rid = res.json["run"]["id"]
check(c.post("/api/batch/runs", json={"questions": []}).status_code == 400, "POST without questions is 400")
wait_for(web_runs, rid)
lst = c.get("/api/batch/runs").json
check(lst["runs"][0]["id"] == rid and lst["runs"][0]["answered"] == 2 and lst["runs"][0]["started_by"] == "admin"
      and lst["runs"][0]["status"] == "done", "list shows the run with its counts and who started it")

# saving while the panel keeps reading the run (each poll opens the file)
reads = threading.Event()


def reader():
    while not reads.is_set():
        c.get("/api/batch/runs")
        c.get(f"/api/batch/runs/{rid}")


th = threading.Thread(target=reader, daemon=True)
th.start()
rid2 = c.post("/api/batch/runs", json={"questions": [f"r{i}" for i in range(30)]}).json["run"]["id"]
busy = wait_for(web_runs, rid2)
reads.set()
th.join(5)
check(busy["status"] == "done" and busy["stop_reason"] is None, "saving goes on while the panel reads the run")
c.delete(f"/api/batch/runs/{rid2}")
got = c.get(f"/api/batch/runs/{rid}").json["run"]
check(got["items"][0]["answer"].startswith("उत्तर") and got["answered"] == 2, "GET returns the answers")
check(c.get("/api/batch/runs/nope").status_code == 404, "unknown run is 404")
dl = c.get(f"/api/batch/runs/{rid}/download?format=csv")
check(dl.status_code == 200 and "attachment" in dl.headers["Content-Disposition"]
      and dl.headers["Content-Disposition"].endswith('-Web.csv"') and dl.data.startswith(b"\xef\xbb\xbf"),
      "CSV download is an attachment with a BOM")
dj = c.get(f"/api/batch/runs/{rid}/download?format=json")
check(json.loads(dj.data)["items"][0]["question"] == "प्रश्न 1", "JSON download has the whole run")
check(c.post(f"/api/batch/runs/{rid}/resume").status_code == 409, "resume of a finished run is 409")
check(c.delete(f"/api/batch/runs/{rid}").json["success"] and c.get(f"/api/batch/runs/{rid}").status_code == 404,
      "DELETE removes the run")

print(f"\nALL {len(PASSED)} BATCH-RUN TESTS PASSED")
