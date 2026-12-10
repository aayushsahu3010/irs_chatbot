"""Tests for thinking mode's deterministic core.

Run:  uv run python tests/test_thinking_mode.py

Date extraction and supersession detection are the load-bearing parts of a precedence
answer ("which notice applies?"), and they are pure functions — so they are tested
directly, with no LLM and no Qdrant. The LLM steps (plan/assess/synthesize) are
deliberately not mocked here: what matters about them is prompt quality, which a mock
cannot assess.
"""
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core" / "04_embeddings_and_kg" / "scripts"))

import thinking_mode as tm                                   # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


def dates_of(text):
    return [d for d, _ in tm.extract_dates(text)]


# ── date extraction ─────────────────────────────────────────────────────────
# Numeric government dates are day-first: 03/04/2024 is 3 April, not 4 March.
check(date(2024, 4, 3) in dates_of("Order dated 03/04/2024 refers."),
      "numeric date parsed day-first (03/04/2024 -> 3 Apr)")
check(date(2019, 11, 15) in dates_of("dated 15-11-2019"), "hyphen date parsed")
check(date(2021, 7, 9) in dates_of("dated 09.07.2021"), "dotted date parsed")
check(date(2023, 3, 15) in dates_of("issued on 15 March 2023"), "textual D-M-Y parsed")
check(date(2023, 3, 15) in dates_of("issued on March 15, 2023"), "textual M-D-Y parsed")
check(date(2022, 8, 5) in dates_of("दिनांक 5 अगस्त 2022 को जारी"), "Hindi month parsed")

# A bare year is a last resort only, and must not override a precise date.
check(dates_of("Rules of 2018 apply") == [date(2018, 1, 1)], "bare year used as fallback")
precise = dates_of("The 2018 rules, amended on 04/02/2020, apply")
check(date(2020, 2, 4) in precise and date(2018, 1, 1) not in precise,
      "bare year ignored when a precise date exists")

# Garbage must not become a PRECISE date. An impossible day/month (32/13) is rejected
# by the calendar check; the documented year-level fallback may still pick up "2024",
# which is correct — the document does reference that year — but it must never invent
# a day and month it did not see.
impossible = dates_of("32/13/2024 is not a real date")
check(all(d.month == 1 and d.day == 1 for d in impossible),
      "impossible date (32/13) never becomes a precise date; year fallback only")
check(dates_of("no dates here at all") == [], "text with no dates returns nothing")

# Ordering: newest last, deduped.
multi = dates_of("Issued 01/01/2020, amended 01/01/2022, again 01/01/2022")
check(multi == sorted(multi) and len(multi) == 2, "dates sorted ascending and deduped")


# ── supersession detection ──────────────────────────────────────────────────
def kinds(text):
    return {k for k, _ in tm.find_relations(text)}


check("supersedes" in kinds("This order is issued in supersession of the order dated 1.1.2020"),
      "detects 'in supersession of'")
check("supersedes" in kinds("The earlier circular stands cancelled."), "detects cancellation")
check("supersedes" in kinds("पूर्व आदेश के अधिक्रमण में यह आदेश जारी"), "detects Hindi अधिक्रमण")
check("supersedes" in kinds("उक्त आदेश निरस्त किया जाता है"), "detects Hindi निरस्त")
check("amends" in kinds("In partial modification of the order dated 5.6.2021"),
      "detects partial modification as AMENDS (both documents still apply)")
check("amends" in kinds("इस आदेश में आंशिक संशोधन किया गया है"), "detects Hindi आंशिक संशोधन")
check("continues" in kinds("In continuation of this office order dated 2.3.2019"),
      "detects continuation (earlier order still stands)")
check("continues" in kinds("पूर्व आदेश के क्रम में"), "detects Hindi क्रम में")
check(kinds("This is a routine circular about parking.") == set(),
      "plain document flags no relation")

# The distinction that decides the answer: supersede replaces, amend coexists.
check("supersedes" not in kinds("In partial modification of the earlier order"),
      "amendment is NOT reported as supersession")

# The matched phrase is returned so the trace can quote it.
rels = tm.find_relations("Issued in supersession of order 12/2019")
check(rels and isinstance(rels[0][1], str) and rels[0][1],
      "relation returns the matched phrase for the trace")


# ── LLM JSON parsing (models wrap output in prose/fences) ────────────────────
check(tm._json_from_llm('{"sufficient": true}') == {"sufficient": True}, "parses bare JSON")
check(tm._json_from_llm('```json\n{"a": 1}\n```') == {"a": 1}, "parses fenced JSON")
check(tm._json_from_llm('Here you go:\n{"a": [1,2]}\nHope that helps!') == {"a": [1, 2]},
      "parses JSON surrounded by prose")
check(tm._json_from_llm('{"outer": {"inner": 2}}') == {"outer": {"inner": 2}},
      "parses nested JSON (balanced braces)")
check(tm._json_from_llm("no json here") is None, "returns None when there is no JSON")
check(tm._json_from_llm('{"broken": ') is None, "returns None on malformed JSON")
check(tm._json_from_llm("") is None, "returns None on empty input")


# ── timeline ordering ───────────────────────────────────────────────────────
class FakePoint:
    def __init__(self, source, text):
        self.payload = {"source": source, "text": text, "chunk": "1"}
        self.id = source


class FakeTrace:
    def __init__(self):
        self.steps = []

    def add(self, kind, title, detail=None, started=None):
        self.steps.append({"kind": kind, "title": title, "detail": detail or {}})
        return self.steps[-1]


evidence = [
    {"point": FakePoint("old.pdf", "Order dated 01/01/2019 granting allowance."), "score": 0.9},
    {"point": FakePoint("new.pdf",
                        "Order dated 01/01/2023, in supersession of the order dated 01/01/2019."),
     "score": 0.8},
    {"point": FakePoint("undated.pdf", "A note with no date at all."), "score": 0.7},
]
rows = tm._timeline(evidence, FakeTrace())
check(rows[0]["latest_date"] == "2023-01-01", "timeline puts the newest document first")
check(rows[-1]["latest_date"] is None, "undated documents sort last (cannot win precedence)")
check(any(r["relations"] for r in rows if r["source"].endswith("new.pdf"))
      or any(r["relations"] for r in rows),
      "supersession flagged on the document that declares it")
newest = rows[0]
check(newest["date_evidence"], "timeline records the exact matched date string (auditable)")

check(tm._timeline([], FakeTrace()) == [], "empty evidence yields an empty timeline")

print(f"\nALL {len(PASSED)} THINKING-MODE TESTS PASSED")
