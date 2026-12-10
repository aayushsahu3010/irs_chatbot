"""Unit tests for pure evaluation metrics with hand-computed examples."""
import pytest
from core.eval.metrics import (
    recall_at_k,
    hit_at_k,
    reciprocal_rank,
    ndcg_at_k,
    exact_match_hit,
    compute_lift,
    percentiles,
    precision_recall_f1,
    character_error_rate,
    word_error_rate,
    confusion_matrix,
    mean,
)
from core.eval.normalizer import (
    normalize_unicode,
    normalize_digits,
    normalize_eval_text,
    extract_numbers,
)


def test_retrieval_recall_and_hit():
    gold = ["doc_A", "doc_B"]
    retrieved = ["doc_C", "doc_A", "doc_D", "doc_B", "doc_E"]

    # At k=1: neither doc_A nor doc_B is at index 0
    assert recall_at_k(retrieved, gold, k=1) == 0.0
    assert hit_at_k(retrieved, gold, k=1) == 0.0

    # At k=2: doc_A is present (1 out of 2)
    assert recall_at_k(retrieved, gold, k=2) == 0.5
    assert hit_at_k(retrieved, gold, k=2) == 1.0

    # At k=4: both doc_A and doc_B are present (2 out of 2)
    assert recall_at_k(retrieved, gold, k=4) == 1.0
    assert hit_at_k(retrieved, gold, k=4) == 1.0


def test_reciprocal_rank():
    gold = {"target"}
    # Rank 1 -> 1.0
    assert reciprocal_rank(["target", "other"], gold) == 1.0
    # Rank 2 -> 0.5
    assert reciprocal_rank(["other", "target"], gold) == 0.5
    # Rank 4 -> 0.25
    assert reciprocal_rank(["a", "b", "c", "target"], gold) == 0.25
    # Not found -> 0.0
    assert reciprocal_rank(["a", "b", "c"], gold) == 0.0


def test_ndcg_at_k():
    gold = ["d1", "d2"]
    # Perfect retrieval: d1 at rank 1, d2 at rank 2
    perfect = ["d1", "d2", "d3"]
    assert pytest.approx(ndcg_at_k(perfect, gold, k=2), 0.001) == 1.0

    # Inverted: d3 at rank 1, d1 at rank 2
    # DCG@2 = 0 + 1 / log2(3) = 1 / 1.58496 = 0.6309
    # IDCG@2 = 1 / log2(2) + 1 / log2(3) = 1 + 0.6309 = 1.6309
    # nDCG@2 = 0.6309 / 1.6309 = 0.3868
    imperfect = ["d3", "d1", "d4"]
    assert pytest.approx(ndcg_at_k(imperfect, gold, k=2), 0.01) == 0.387


def test_lift_calculation():
    # 0.8 vs 0.5 -> ((0.8 - 0.5) / 0.5) * 100 = 60.0%
    assert compute_lift(0.8, 0.5) == 60.0
    # Baseline 0 -> 100% if positive
    assert compute_lift(0.5, 0.0) == 100.0


def test_percentiles():
    data = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    p = percentiles(data, ps=[50, 95])
    assert p["p50"] == 55.0
    assert p["p95"] == 95.5


def test_precision_recall_f1():
    # tp=8, fp=2, fn=2
    res = precision_recall_f1(tp=8, fp=2, fn=2)
    assert res["precision"] == 0.8
    assert res["recall"] == 0.8
    assert res["f1"] == 0.8


def test_cer_and_wer():
    ref = "शासन आदेश"
    hyp = "शासन आदेश"
    assert character_error_rate(ref, hyp) == 0.0
    assert word_error_rate(ref, hyp) == 0.0

    # 1 insertion in ref "cat" -> "cats" -> CER = 1/3
    assert pytest.approx(character_error_rate("cat", "cats"), 0.01) == 0.333
    # 1 word changed out of 3 -> WER = 1/3
    assert pytest.approx(word_error_rate("one two three", "one four three"), 0.01) == 0.333


def test_normalizer():
    # Devanagari numerals to Arabic
    assert normalize_digits("वर्ष २०१६ में ४५%", to_script="arabic") == "वर्ष 2016 में 45%"
    assert normalize_digits("FY 2026-27", to_script="devanagari") == "FY २०२६-२७"

    # Number extraction
    nums = extract_numbers("आदेश क्र. १२/२०२३ दिनांक १४.०८.२०२६ राशि ५,००० रुपये")
    assert "12" in nums
    assert "2023" in nums
    assert "2026" in nums

