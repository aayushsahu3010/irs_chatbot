"""Local-only inventory and evaluation preparation for reviewer-owned documents."""

import hashlib
import json
import re

from .ingestion import FORMATS, blocks, chunks
from .chunking import token_counter


def discover(root):
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in FORMATS:
            yield path


def infer_hazard(filename):
    name = filename.casefold().replace("_", " ").replace("-", " ")
    for marker, hazard in (
        ("thunderstorm", "thunderstorm"), ("lightning", "lightning"),
        ("cold wave", "cold-wave"), ("heat wave", "heat-wave"),
        ("drought", "drought"), ("flood", "flood"),
        ("snake", "snakebite"),
    ):
        if marker in name:
            return hazard
    return None


def inventory(root, output, max_upload=25 * 1024 * 1024, tokenizer_path=""):
    files = []
    cases = []
    count = token_counter(tokenizer_path)
    for path in discover(root):
        relative = path.relative_to(root).as_posix()
        record = {"file": relative, "source_status": "unreviewed"}
        files.append(record)
        try:
            with path.open("rb") as stream:
                content = stream.read(max_upload + 1)
            if len(content) > max_upload:
                record["error"] = "upload_limit"
                continue
            extracted = list(blocks(path.name, content))
            passages = list(chunks(extracted, count))
            if not passages:
                record["error"] = "empty_extraction"
                continue
        except (ValueError, OSError, RuntimeError, EOFError) as error:
            record["error"] = type(error).__name__
            continue
        hazard = infer_hazard(path.name)
        record.update(hazard=hazard, passages=len(passages),
                      table_rows=sum(p.kind == "table" for p in extracted),
                      table_chunks=sum(p.kind == "table" for p in passages))
        sections = {}
        for passage in extracted:
            if passage.section:
                heading = passage.section.split(" / block ", 1)[0]
                if re.match(r"\d+\.\d+\s", heading):
                    sections.setdefault(heading, []).append(passage.section)
        used = 0
        for heading, anchors in sections.items():
            if used >= 18 or len(anchors) < 2:
                continue
            index = used % 3
            label = re.sub(r"^\d+(?:\.\d+)+\s+", "", heading).strip()
            prompts = (
                f"What does the training module explain about “{label}”?",
                f"प्रशिक्षण मॉड्यूल में “{label}” के बारे में क्या बताया गया है?",
                f"Training module mein “{label}” ke baare mein kya bataya gaya hai?",
            )
            case_id = hashlib.sha256(f"{relative}:{heading}".encode()).hexdigest()[:12]
            cases.append({
                "id": case_id, "question": prompts[index], "answer_language": ("en", "hi", "hinglish")[index],
                "source_file": relative, "source_section": heading, "candidate_anchors": anchors[1:4],
                "review_state": "needs_manual_review",
            })
            used += 1
    report = {"files": files, "evaluation_candidates": cases}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    return report
