"""Unit tests for the Hybrid Retrieval evaluation component."""
import json
import pytest
from pathlib import Path
from core.eval.components.hybrid_retrieval import evaluate_hybrid_retrieval
from core.eval.storage import EvalStorage

SAMPLE_PATH = Path("core/eval/samples/sample_hybrid_retrieval.csv")


def test_evaluate_hybrid_retrieval_mock(tmp_path):
    storage = EvalStorage(tmp_path)
    run_id = "test_run_hybrid_001"

    # Create run record in DB
    storage.create_run(
        run_id=run_id,
        component="hybrid_retrieval",
        dataset_name="sample_hybrid_retrieval.csv",
        model_version="bge-m3-v2",
        config={"mock": True, "alpha": 0.6},
        n_rows=8,
    )

    result = evaluate_hybrid_retrieval(
        batch_path=str(SAMPLE_PATH),
        config={"mock": True, "alpha": 0.6},
        storage=storage,
        run_id=run_id,
    )

    assert result["component"] == "hybrid_retrieval"
    assert result["n_rows"] == 8
    assert "kpis" in result
    assert "recall_at_10" in result["kpis"]
    assert "mrr" in result["kpis"]
    assert "ndcg_at_10" in result["kpis"]
    assert "ablations" in result
    assert "dense_only" in result["ablations"]
    assert "rrf_lift_percent" in result["ablations"]
    assert "slices" in result

    # Check that status is properly recorded in SQLite
    storage.finish_run(
        run_id=run_id,
        status="done",
        n_errors=result["n_errors"],
        kpis=result["kpis"],
        slices=result["slices"],
        latency=result["latency_ms"],
    )

    stored_run = storage.get_run(run_id)
    assert stored_run is not None
    assert stored_run["status"] == "done"
    assert stored_run["n_rows"] == 8
    assert "recall_at_10" in stored_run["kpis"]

    # Check per-row results
    rows = storage.get_run_rows(run_id)
    assert len(rows) == 8
    assert rows[0]["row_id"] == "Q001"
    assert rows[0]["passed"] is True

