"""Tests for evaluation REST API routes and upload schema validation."""
import io
import json
import pytest
from pathlib import Path
from core.eval.validator import parse_and_validate_batch
from core.eval.registry import REGISTRY


def test_validator_csv_success():
    csv_content = """query_id,query,gold_passage_ids,query_language,doc_language,is_exact_match_query
Q1,वेतन नियम क्या है?,"[""order_1.pdf#1""]",hi,hi,false
Q2,What are leave rules?,"[""leave_doc.pdf#2""]",en,en,false
""".encode("utf-8")

    is_valid, rows, errors = parse_and_validate_batch(csv_content, "test.csv", "hybrid_retrieval")
    assert is_valid is True
    assert len(rows) == 2
    assert len(errors) == 0
    assert rows[0]["query_id"] == "Q1"
    assert rows[0]["gold_passage_ids"] == ["order_1.pdf#1"]
    assert rows[0]["is_exact_match_query"] is False


def test_validator_missing_column():
    csv_content = """query_id,query
Q1,Some text
""".encode("utf-8")

    is_valid, rows, errors = parse_and_validate_batch(csv_content, "bad.csv", "hybrid_retrieval")
    assert is_valid is False
    assert len(rows) == 0
    assert any("Missing required columns" in e["error"] for e in errors)


def test_validator_duplicate_id():
    csv_content = """query_id,query,gold_passage_ids
Q1,Query 1,"[""doc1""]"
Q1,Query 2 duplicate,"[""doc2""]"
""".encode("utf-8")

    is_valid, rows, errors = parse_and_validate_batch(csv_content, "dupes.csv", "hybrid_retrieval")
    assert is_valid is False
    assert any("Duplicate ID" in e["error"] for e in errors)


def test_validator_devanagari_normalization():
    # Numerals in Hindi and text with zero-width characters
    raw = """query_id,query,gold_passage_ids
Q1,आदेश\u200B क्र. १२/२०२६,"[""doc_14""]"
""".encode("utf-8")

    is_valid, rows, errors = parse_and_validate_batch(raw, "dev.csv", "hybrid_retrieval")
    assert is_valid is True
    assert len(rows) == 1
    assert "\u200B" not in rows[0]["query"]

