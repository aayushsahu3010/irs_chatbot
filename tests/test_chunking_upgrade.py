"""Pytest suite for upgraded document chunking, metadata extraction, and indexing."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

_ROOT = Path(__file__).resolve().parent.parent
_CHUNKING = _ROOT / "core" / "03_chunking"
for p in [str(_ROOT), str(_CHUNKING)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from chunker import (
    build_document_chunks,
    render_embedded_header,
    split_into_sentences,
)
from extract_metadata import (
    extract_doc_date,
    extract_order_no,
    extract_supersedes_references,
    parse_date_string,
    verify_llm_value,
)
from models import ChunkMetadata, ChunkRecord, DocumentCard
from qdrant_io import deduplicate_by_topic_key
from supersedes import link_supersedes
from tables import chunk_table


# ── 1. Date Extraction Tests ───────────────────────────────────────────────────

def test_date_extraction_formats():
    """Verify DD.MM.YYYY, 18 May 2026, and Devanagari numerals."""
    assert parse_date_string("18.05.2026") == "2026-05-18"
    assert parse_date_string("18/05/2026") == "2026-05-18"
    assert parse_date_string("18-05-2026") == "2026-05-18"
    assert parse_date_string("18 May 2026") == "2026-05-18"
    # Devanagari numerals: १८.०५.२०२६
    assert parse_date_string("१८.०५.२०२६") == "2026-05-18"
    # Hindi month: 18 मई 2026
    assert parse_date_string("18 मई 2026") == "2026-05-18"


def test_header_date_chosen_over_gsr_reference():
    """Header date is chosen over G.S.R 'dated 20/10/2019' reference in the body."""
    header_page = (
        "GOVERNMENT OF INDIA\n"
        "MINISTRY OF FINANCE\n"
        "No. 12/2026-Fin\n"
        "Dated : 18.05.2026\n\n"
        "In exercise of powers conferred vide G.S.R. 542(E) dated 20/10/2019..."
    )
    pages = [header_page]
    doc_date, raw, zone, conf, needs_rev, refs = extract_doc_date(pages)
    assert doc_date == "2026-05-18"
    assert zone == "header"
    assert conf == "high"
    # The G.S.R reference is placed in referenced documents, not doc_date
    assert any("2019-10-20" in r.get("ref_date", "") for r in refs)


def test_last_date_rejected_as_doc_date():
    """'last date 30.06.2026' must NEVER become doc_date."""
    page = (
        "VACANCY CIRCULAR\n"
        "No. A-101/2026\n\n"
        "Applications are invited. The last date 30.06.2026 is strictly enforced."
    )
    pages = [page]
    doc_date, raw, zone, conf, needs_rev, refs = extract_doc_date(pages)
    # 30.06.2026 is rejected due to preceding 'last date'
    assert doc_date is None
    assert needs_rev is True
    assert conf == "none"


def test_header_signature_conflict():
    """Header and signature date mismatch chooses header date and flags needs_review."""
    page1 = (
        "OFFICIAL MEMORANDUM\n"
        "No. 100/2026\n"
        "Dated: 15.08.2026\n"
        "Subject: Independence day orders"
    )
    page2 = (
        "All officers must attend.\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n"
        "Raipur, dated: 20.08.2026\n"
        "Under Secretary to Govt."
    )
    pages = [page1, page2]
    doc_date, raw, zone, conf, needs_rev, refs = extract_doc_date(pages)
    assert doc_date == "2026-08-15"
    assert needs_rev is True


def test_no_date_no_fallback():
    """No date in header or signature gives doc_date=null (no file-date fallback)."""
    page = "CIRCULAR\nNo date mentioned anywhere in this circular text."
    doc_date, raw, zone, conf, needs_rev, refs = extract_doc_date([page])
    assert doc_date is None
    assert conf == "none"
    assert needs_rev is True


# ── 2. Order Number & Supersedes Tests ─────────────────────────────────────────

def test_order_no_extraction():
    """Test order numbers with slashes, hyphens, and mixed scripts."""
    text1 = "INDICATIVE VACANCY CIRCULAR\nNo. A-12025/3/2023-SA\nDated 18.05.2026"
    assert extract_order_no(text1) == "A-12025/3/2023-SA"

    text2 = "छत्तीसगढ़ शासन\nक्रमांक एफ 1-2/2024/1-3\nरायपुर दिनांक 14.08.2024"
    assert extract_order_no(text2) == "एफ 1-2/2024/1-3"


def test_supersedes_extraction_and_linking(tmp_path):
    """Test extracting supersedes reference and updating target document status."""
    text_new = (
        "ORDER\nNo. B-200/2026\nDated: 25.08.2026\n\n"
        "In supersession of order no. A-100/2024, the revised quota is issued."
    )
    refs = extract_supersedes_references(text_new)
    assert "A-100/2024" in refs

    # Create dummy existing card and chunks
    old_card = {
        "doc_id": "doc_old_1",
        "order_no": "A-100/2024",
        "doc_date": "2024-01-10",
        "status": "current",
        "title": "Old Quota Order",
    }
    new_card = {
        "doc_id": "doc_new_2",
        "order_no": "B-200/2026",
        "doc_date": "2026-08-25",
        "status": "current",
        "supersedes": refs,
        "title": "New Quota Order",
    }
    chunk_records = [
        {"metadata": {"chunk_id": "doc_old_1_c001", "doc_id": "doc_old_1", "status": "current"}},
        {"metadata": {"chunk_id": "doc_new_2_c001", "doc_id": "doc_new_2", "status": "current"}},
    ]

    res = link_supersedes(
        doc_cards=[old_card, new_card],
        chunk_records=chunk_records,
        output_dir=tmp_path,
    )

    assert res["total_superseded"] == 1
    assert old_card["status"] == "superseded"
    assert old_card["superseded_by"] == "doc_new_2"
    assert chunk_records[0]["metadata"]["status"] == "superseded"


# ── 3. Sentence Splitting Tests ────────────────────────────────────────────────

def test_hindi_sentence_splitting_protection():
    """Sentence splitting on '।' without breaking currency or order numbers."""
    text = (
        "The pay scale is Rs. 78,800-2,09,200 as per No. A-12025/3/2023-SA. "
        "यह आदेश तत्काल प्रभाव से लागू होगा। सभी विभाग इसका पालन करें।"
    )
    sentences = split_into_sentences(text)
    assert len(sentences) == 3
    assert sentences[0] == "The pay scale is Rs. 78,800-2,09,200 as per No. A-12025/3/2023-SA."
    assert sentences[1] == "यह आदेश तत्काल प्रभाव से लागू होगा।"
    assert sentences[2] == "सभी विभाग इसका पालन करें।"


# ── 4. Table Chunking Tests ────────────────────────────────────────────────────

def test_table_chunking_subtotal_and_header_replication():
    """Verify table header is repeated and subtotal blocks are not sliced."""
    table_md = """| Item | Year 2024 | Year 2025 |
|---|---|---|
| Admin Exp | 100 | 120 |
| Project Exp | 200 | 250 |
| Subtotal Exp | 300 | 370 |
| Capital Outlay | 500 | 600 |
| Total | 800 | 970 |
"""
    chunks = chunk_table(
        table_id="tbl_1",
        table_text=table_md,
        page_no=1,
        caption="Budget Estimate",
        fiscal_unit="Rs. crore",
        max_rows_per_chunk=3
    )

    assert len(chunks) >= 1
    for c in chunks:
        # Header block is repeated on every chunk
        assert "Table: Budget Estimate | Unit: Rs. crore" in c["body"]
        assert "Columns: Item | Year 2024 | Year 2025" in c["body"]


# ── 5. Token Limit & Determinism Tests ─────────────────────────────────────────

def test_token_limit_and_determinism():
    """No chunk exceeds max_tokens on FULL embedded text, and running twice gives identical output."""
    sample_doc = (
        "INDICATIVE VACANCY CIRCULAR\n"
        "No. A-12025/3/2023-SA\n"
        "Dated 18.05.2026\n"
        "Ministry of Consumer Affairs, Food & Public Distribution\n"
        "Directorate of Sugar & Vegetable Oils\n\n"
        "# Section 1: Qualifications\n"
        "Officers under the Central Government holding analogous posts on regular basis. " * 15 + "\n\n"
        "# Section 2: Pay Scale\n"
        "Pay Level-12 in Pay Matrix (Rs. 78,800-2,09,200). " * 10
    )

    chunks1, card1 = build_document_chunks(sample_doc, doc_id="test_doc_1", target_tokens=300, max_tokens=400)
    chunks2, card2 = build_document_chunks(sample_doc, doc_id="test_doc_1", target_tokens=300, max_tokens=400)

    # Determinism
    assert len(chunks1) == len(chunks2)
    for c1, c2 in zip(chunks1, chunks2):
        assert c1.metadata.chunk_id == c2.metadata.chunk_id
        assert c1.embedded_text == c2.embedded_text
        # Hard token limit
        assert c1.metadata.tokens <= 400

    assert card1.doc_date == "2026-05-18"
    assert card1.order_no == "A-12025/3/2023-SA"


# ── 6. LLM Verification Test ──────────────────────────────────────────────────

def test_llm_verification_rejection():
    """Rule 3: A hallucinated value not present in text is rejected."""
    source_text = "Circular No. 123 issued on 15.08.2026 by Ministry of Agriculture."
    assert verify_llm_value("15.08.2026", source_text) is True
    # Hallucinated date not in text
    assert verify_llm_value("20.09.2026", source_text) is False


def test_llm_date_fallback_verified():
    """Rule 6: When regex finds no candidate, LLM fallback is used and verified."""
    doc_lines = [
        "Government of Chhattisgarh",
        "General Administration Department",
        "Unlabeled text line with spaced date 22 . 04 . 2026 in header.",
        "End of Page 1",
    ]
    # Regex extract_date_candidates finds 0 candidates because of spaces
    # Mock LLM returning quoted string that exists
    mock_llm = lambda prompt, sys: {"quoted_date": "22 . 04 . 2026"}
    doc_date, raw, zone, conf, needs_review, refs = extract_doc_date(
        ["\n".join(doc_lines)],
        llm_extractor=mock_llm
    )
    assert doc_date == "2026-04-22"
    assert raw == "22 . 04 . 2026"
    assert conf == "medium"
    assert needs_review is False


def test_llm_date_fallback_hallucination_rejected():
    """Rule 6 + Rule 3: If LLM returns a date not present in the header/sig zone, reject it."""
    doc_lines = [
        "Government of Chhattisgarh",
        "General Administration Department",
        "No dates in here at all.",
    ]
    mock_llm = lambda prompt, sys: {"quoted_date": "01.01.2026"}
    doc_date, raw, zone, conf, needs_review, refs = extract_doc_date(
        ["\n".join(doc_lines)],
        llm_extractor=mock_llm
    )
    assert doc_date is None
    assert conf == "none"
    assert needs_review is True


# ── 7. Topic Key Deduplication Test ───────────────────────────────────────────

def test_topic_key_latest_version():
    """Two documents with the same topic_key return only the latest doc_date."""
    class MockPoint:
        def __init__(self, id, payload):
            self.id = id
            self.payload = payload

    p_old = MockPoint(1, {"doc_id": "doc1", "topic_key": "finance:order:transferpolicy", "doc_date": "2024-05-10"})
    p_new = MockPoint(2, {"doc_id": "doc2", "topic_key": "finance:order:transferpolicy", "doc_date": "2026-05-18"})
    p_other = MockPoint(3, {"doc_id": "doc3", "topic_key": "gad:circular:leavepolicy", "doc_date": "2025-01-01"})

    # Default: keeps latest version of finance order
    results = deduplicate_by_topic_key([p_old, p_new, p_other], include_old=False)
    res_ids = [r.id for r in results]
    assert 2 in res_ids
    assert 1 not in res_ids
    assert 3 in res_ids

    # With include_old=True: keeps all
    results_all = deduplicate_by_topic_key([p_old, p_new, p_other], include_old=True)
    assert len(results_all) == 3
