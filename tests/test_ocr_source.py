"""Only the chosen OCR model's text is indexed (core/ocr_source.py) — by the bulk
indexer and by the admin panel's verify path (doc_pipeline.index_document).

Run:  uv run python tests/test_ocr_source.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(tempfile.mkdtemp())
os.environ["RAG_DATA_ROOT"] = str(ROOT)
os.environ["PIPELINE"] = "fg2"
os.environ["INDEX_OCR_MODEL_FG2"] = "BIG"

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "core"))
import pipeline_config as pc     # noqa: E402
import doc_registry as registry  # noqa: E402
import doc_pipeline as dp        # noqa: E402
import ocr_source                # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


def doc(name, side):
    d = pc.paths.stage2 / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "structured.md").write_text("<!-- Page 1 -->\nपाठ", encoding="utf-8")
    if side is not None:
        (d / f"{name}.pdf_confidence.json").write_text(json.dumps(side), encoding="utf-8")
    registry.add({"id": name, "doc_dir": name, "source_url": f"https://x/{name}.pdf",
                  "md_path": str(d / "structured.md"), "status": "processed",
                  "indexed": True, "chunk_count": 5})
    return d


def main():
    pc.ensure_dirs()
    small = doc("by8b", {"engine": "vlm", "models": {"primary": {"root": "SMALL"}}})
    old = doc("old", {"engine": "vlm", "models": {"primary": {}}})
    big = doc("by32b", {"engine": "vlm", "models": {"primary": {"root": "BIG"}}})
    web = doc("web", None)

    check(ocr_source.wanted_model("fg2") == "BIG" and ocr_source.wanted_model("chips") == "",
          "the chosen model comes from .env INDEX_OCR_MODEL_<BOT>; a bot without one takes any")
    check(ocr_source.refusal(small, "BIG") and ocr_source.refusal(old, "BIG")
          and ocr_source.refusal(big, "BIG") is None and ocr_source.refusal(web, "BIG") is None
          and ocr_source.refusal(small, "") is None,
          "another model's (or an unrecorded model's) text is refused; the chosen model and web pages pass")

    deleted = []
    fake_client = SimpleNamespace(collection_exists=lambda c: True,
                                  delete=lambda **kw: deleted.append(kw))
    dp._load_rag = lambda: (SimpleNamespace(COLLECTION_NAME="fg2_docs"), fake_client)
    dp.index_document("by8b")
    rec = registry.get("by8b")
    check(rec["indexed"] is False and rec["chunk_count"] == 0 and "not indexed" in rec["error"]
          and len(deleted) == 1,
          "an admin-panel 'Verify' of the 8B's text does not index it, and removes its old vectors")

    print(f"\nALL {len(PASSED)} OCR-SOURCE TESTS PASSED")


if __name__ == "__main__":
    main()
