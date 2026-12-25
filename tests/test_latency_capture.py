"""T9 采集脚本 `upstream/capture_latency.py`：纯函数 + 采样预算上限（无真机单测）。

流式测量 ttft/itl/total 与 state 探针的纯逻辑离线可测；HTTP 请求与 subprocess
探针用 monkeypatch 隔离，不依赖真机/引擎。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "upstream"))

import capture_latency as cap  # noqa: E402


# ---- measure_stream（纯函数） -------------------------------------------------

def test_measure_stream_ttft_itl_total():
    lat = cap.measure_stream(100.0, [100.2, 100.25, 100.35])
    assert lat["n_tokens"] == 3
    assert lat["ttft_ms"] == pytest.approx(200.0)
    assert lat["total_ms"] == pytest.approx(350.0)
    assert lat["itl_ms"] == pytest.approx(75.0)  # mean(50ms, 100ms)


def test_measure_stream_single_token_itl_null():
    lat = cap.measure_stream(100.0, [100.3])
    assert lat["n_tokens"] == 1
    assert lat["ttft_ms"] == pytest.approx(300.0)
    assert lat["total_ms"] == pytest.approx(300.0)
    assert lat["itl_ms"] is None  # 单 token 无 token 间时延


def test_measure_stream_empty_all_null():
    assert cap.measure_stream(100.0, []) == {
        "ttft_ms": None,
        "itl_ms": None,
        "total_ms": None,
        "n_tokens": 0,
    }


# ---- state 快照探针 -----------------------------------------------------------

def test_default_state_snapshot_all_null():
    snap = cap.default_state_snapshot()
    assert set(snap) == {"thermal_headroom", "battery_pct", "load", "network_rtt_ms"}
    assert all(v is None for v in snap.values())


def test_run_float_probe_parses_first_number(monkeypatch):
    class FakeOut:
        returncode = 0
        stdout = " reply time 3.2ms "

    monkeypatch.setattr(cap.subprocess, "run", lambda *a, **k: FakeOut())
    assert cap.run_float_probe(["echo", "3.2ms"]) == pytest.approx(3.2)


def test_run_float_probe_failure_returns_none(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(cap.subprocess, "run", boom)
    assert cap.run_float_probe(["nope"]) is None


def test_probe_state_unconfigured_stays_null():
    assert cap.probe_state(None) == cap.default_state_snapshot()
    assert cap.probe_state({}) == cap.default_state_snapshot()


# ---- 采样预算上限（防 R1 失控） ------------------------------------------------

def test_sample_endpoint_respects_budget(monkeypatch):
    monkeypatch.setattr(cap, "measure_one", lambda cfg, prompt, prompt_id: {"prompt_id": prompt_id})
    cfg = {
        "device_id": "d0",
        "model_id": "m0",
        "deployment_id": "q4km",
        "base_url": "http://x",
        "model": "m",
        "state_probes": {},
    }
    batch = cap.sample_endpoint(cfg, ["p"] * 100, max_per_endpoint=3, remaining_budget=2)
    assert len(batch) == 2  # 受剩余全局预算约束


def test_run_capture_total_budget_upper_bound(monkeypatch):
    monkeypatch.setattr(
        cap, "measure_one", lambda cfg, prompt, prompt_id: {"prompt_id": prompt_id}
    )
    config = {
        "prompts": ["p"] * 50,
        "endpoints": [
            {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km"},
            {"device_id": "d1", "model_id": "m0", "deployment_id": "q4km"},
        ],
    }
    samples = cap.run_capture(config, max_per_endpoint=10, max_total=15)
    assert len(samples) == 15  # 严格不超过全局总预算
