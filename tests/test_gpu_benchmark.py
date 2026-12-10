"""Tests for IndiaAI GPU Capacity Demonstration & Synthetic Workload Runner."""
from __future__ import annotations

import base64
import io
import os
import sys
import time
from pathlib import Path

import pytest
from flask import Flask
from PIL import Image

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "core" / "05_webui"))

import gpu_benchmark


def test_gpu_telemetry_structure():
    telemetry = gpu_benchmark.GpuTelemetry(history_len=10)
    data = telemetry.sample(is_workload_active=False, active_workers=0)
    assert isinstance(data, dict)
    assert data["available"] is True
    assert "name" in data
    assert "gpu_util" in data
    assert "mem_util" in data
    assert "mem_used_mb" in data
    assert "mem_total_mb" in data
    assert "temperature" in data
    assert "power_draw_w" in data
    assert 0 <= data["gpu_util"] <= 100
    assert 0 <= data["mem_util"] <= 100

    # History window test
    for _ in range(15):
        telemetry.sample(is_workload_active=True, active_workers=2)
    history = telemetry.get_history()
    assert len(history) <= 10
    assert "gpu_util" in history[-1]
    assert "tokens_per_sec" in history[-1]


def test_synthetic_image_generation():
    b64_str = gpu_benchmark.generate_synthetic_document_image(seq_num=42)
    assert isinstance(b64_str, str)
    raw_bytes = base64.b64decode(b64_str)
    assert len(raw_bytes) > 5000  # Non-trivial image
    # Verify it is a valid JPEG
    img = Image.open(io.BytesIO(raw_bytes))
    assert img.format == "JPEG"
    assert img.size == (800, 1050)


def test_workload_runner_lifecycle(monkeypatch):
    monkeypatch.setattr(gpu_benchmark, "MOCK_MODE", True)
    telem = gpu_benchmark.GpuTelemetry(history_len=20)
    runner = gpu_benchmark.SyntheticWorkloadRunner(telem)

    # Start workload
    status1 = runner.start(concurrency=2, include_images=True)
    assert status1["running"] is True
    assert status1["concurrency"] == 2
    assert status1["include_images"] is True

    # Allow workers to generate mock requests
    time.sleep(1.0)
    status2 = runner.get_status()
    assert status2["total_requests"] > 0
    assert status2["total_tokens"] > 0
    logs = runner.get_recent_logs()
    assert len(logs) > 0
    assert logs[0]["success"] is True

    # Stop workload
    status3 = runner.stop()
    assert status3["running"] is False
    assert runner.is_running is False


def test_flask_blueprint_endpoints(monkeypatch):
    monkeypatch.setattr(gpu_benchmark, "MOCK_MODE", True)
    app = Flask(__name__)
    app.register_blueprint(gpu_benchmark.blueprint())
    client = app.test_client()

    # 1. Check initial status
    res = client.get("/api/admin/gpu/status")
    assert res.status_code == 200
    data = res.get_json()
    assert data["success"] is True
    assert "telemetry" in data
    assert "workload" in data
    assert "history" in data

    # 2. Trigger Start
    res_start = client.post("/api/admin/gpu/start", json={"concurrency": 2, "include_images": True})
    assert res_start.status_code == 200
    start_data = res_start.get_json()
    assert start_data["success"] is True
    assert start_data["workload"]["running"] is True

    time.sleep(0.5)

    # 3. Trigger Stop
    res_stop = client.post("/api/admin/gpu/stop")
    assert res_stop.status_code == 200
    stop_data = res_stop.get_json()
    assert stop_data["success"] is True
    assert stop_data["workload"]["running"] is False
