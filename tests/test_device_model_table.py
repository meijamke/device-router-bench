"""校验 device_model_table 静态谱 + 延迟 Eq.1 口径（T3）。

- 静态谱覆盖全部端点（每个 (device, model) 至少一个 deployment）；
- endpoints.json 的 deployment_ids 挂载与静态谱双向一致；
- 每项含标称 ttft/itl/tps 字段 + status 标记（placeholder/nominal）；
- 延迟口径 latency = TTFT + (N−1)·ITL（RouterWorld Eq.1）。

运行方式（仓库根目录）：
    pytest tests/test_device_model_table.py
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import constants as C  # noqa: E402


def test_table_covers_every_endpoint_bidirectionally():
    endpoints = C.load_endpoints()
    profiles = C.load_device_model_table()
    assert profiles
    covered = {(p["device_id"], p["model_id"]) for p in profiles}
    endpoint_pairs = {(e["device_id"], e["model_id"]) for e in endpoints}
    # 每个端点都有静态谱，且静态谱不引用未登记端点（阶段 0 为 1:1 覆盖）。
    assert covered == endpoint_pairs


def test_every_entry_has_nominal_ttft_itl_tps_fields():
    for p in C.load_device_model_table():
        for field in ("ttft_ms", "itl_ms_per_tok", "tps"):
            assert field in p, f"{p['device_id']}/{p['model_id']}/{p['deployment_id']} 缺 {field}"


def test_status_marker_is_valid():
    for p in C.load_device_model_table():
        assert p["status"] in ("placeholder", "nominal")


def test_endpoint_deployment_ids_resolve_to_table():
    for e in C.load_endpoints():
        for dep in e.get("deployment_ids", []):
            assert (
                C.device_model_entry(e["device_id"], e["model_id"], dep) is not None
            ), f"端点 {e['endpoint_id']} 的 deployment {dep!r} 不在静态谱里"


def test_table_deployments_are_listed_on_their_endpoint():
    for p in C.load_device_model_table():
        endpoint = C.endpoint_by_device_model(p["device_id"], p["model_id"])
        assert endpoint is not None
        assert p["deployment_id"] in endpoint.get("deployment_ids", [])


def test_latency_eq1():
    # latency = TTFT + (N−1)·ITL
    assert C.latency_ms(100.0, 10.0, 5) == 140.0
    assert C.latency_ms(100.0, 10.0, 1) == 100.0  # N=1：只有首 token
    assert C.latency_ms(0.0, 25.0, 3) == 50.0


def test_latency_rejects_n_below_1():
    with pytest.raises(ValueError):
        C.latency_ms(100.0, 10.0, 0)


def test_nominal_latency_returns_none_for_placeholder():
    # 未采到的谱保持占位（ttft/itl = null）→ 不虚构延迟。d0 已真机回填，改用仍未采的 d1。
    assert C.nominal_latency_ms("d1", "m0", "q4km", 10) is None


def test_nominal_latency_computes_for_backfilled_d0():
    # d0/m0/q4km 已真机回填 nominal（ttft/itl 中位数）→ Eq.1 可算出真实延迟。
    entry = C.device_model_entry("d0", "m0", "q4km")
    assert entry is not None and entry["status"] == "nominal"
    n = 10
    assert C.nominal_latency_ms("d0", "m0", "q4km", n) == pytest.approx(
        entry["ttft_ms"] + (n - 1) * entry["itl_ms_per_tok"]
    )


def test_nominal_latency_computes_when_values_present(monkeypatch):
    filled = {
        "device_id": "d0",
        "model_id": "m0",
        "deployment_id": "q4km",
        "ttft_ms": 120.0,
        "itl_ms_per_tok": 20.0,
    }
    monkeypatch.setattr(C, "device_model_entry", lambda d, m, x: filled)
    assert C.nominal_latency_ms("d0", "m0", "q4km", 4) == 120.0 + 3 * 20.0


def test_lookup_miss_returns_none():
    assert C.device_model_entry("d0", "m0", "no-such-deployment") is None


def test_deployment_ids_for():
    assert C.deployment_ids_for("d0", "m0") == ["q4km"]
    assert C.deployment_ids_for("d5", "m0") == ["default"]
