"""契约硬约束 1-3 的自动化成员校验（N2）。

- device_id ∈ devices.json
- model_id ∈ models.json
- (device_id, model_id) ∈ endpoints.json

覆盖：配置自身引用一致、两算法 adapter 的 fixture 输出、device_bank.jsonl 全量。
云/复合行 device_id/model_id 可为 null（由 device_schema 的 allOf 约束），这里跳过。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import constants as C  # noqa: E402
from adapters.agentrouter_adapter import AgentRouterAdapter  # noqa: E402
from adapters.babr_adapter import BabrAdapter  # noqa: E402
from adapters.consroute_adapter import ConsRouteAdapter  # noqa: E402
from adapters.delegent_adapter import DelegentAdapter  # noqa: E402
from adapters.edgerouter_adapter import EdgeRouterAdapter  # noqa: E402
from adapters.hera_adapter import HeraAdapter  # noqa: E402
from adapters.hybrid_llm_adapter import HybridLlmAdapter  # noqa: E402
from adapters.hybridinfer_adapter import HybridInferAdapter  # noqa: E402
from adapters.rsi_router_adapter import RsiRouterAdapter  # noqa: E402
from adapters.self_ref_adapter import SelfRefAdapter  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _membership():
    devices = {d["device_id"] for d in C.load_devices()}
    models = {m["model_id"] for m in C.load_models()}
    endpoints = {(e["device_id"], e["model_id"]) for e in C.load_endpoints()}
    return devices, models, endpoints


def _assert_row_membership(row, devices, models, endpoints):
    did, mid = row.get("device_id"), row.get("model_id")
    if did is not None:
        assert did in devices, f"unknown device_id {did!r}"
    if mid is not None:
        assert mid in models, f"unknown model_id {mid!r}"
    if did is not None and mid is not None:
        assert (did, mid) in endpoints, f"unknown endpoint {(did, mid)!r}"


def test_config_references_are_consistent():
    devices, models, _ = _membership()
    for e in C.load_endpoints():
        assert e["device_id"] in devices
        assert e["model_id"] in models
    endpoint_ids = {e["endpoint_id"] for e in C.load_endpoints()}
    scenario_ids = set()
    for s in C.load_scenarios():
        scenario_ids.add(s["scenario_id"])
        for eid in s["eligible_endpoint_ids"]:
            assert eid in endpoint_ids
    for fname, sid in C.load_scenario_map().items():
        if fname.startswith("_"):
            continue
        assert sid in scenario_ids


def test_adapter_and_bank_rows_respect_contract_membership():
    devices, models, endpoints = _membership()
    for filename, adapter in (
        ("agentrouter_steps.jsonl", AgentRouterAdapter()),
        ("edgerouter_steps.jsonl", EdgeRouterAdapter()),
        ("hera_steps.jsonl", HeraAdapter()),
        ("babr_steps.jsonl", BabrAdapter()),
        ("hybrid_llm_steps.jsonl", HybridLlmAdapter()),
        ("self_ref_steps.jsonl", SelfRefAdapter()),
        ("consroute_steps.jsonl", ConsRouteAdapter()),
        ("hybridinfer_steps.jsonl", HybridInferAdapter()),
        ("rsi_router_steps.jsonl", RsiRouterAdapter()),
        ("delegent_steps.jsonl", DelegentAdapter()),
    ):
        lines = (FIXTURES / filename).read_text(encoding="utf-8").splitlines()
        steps = [json.loads(line) for line in lines if line.strip()]
        rows = adapter.convert(steps)
        assert rows
        for row in rows:
            _assert_row_membership(row, devices, models, endpoints)
    lines = (ROOT / "device_bank.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    assert len(rows) == 7960
    for row in rows:
        _assert_row_membership(row, devices, models, endpoints)


def test_membership_check_rejects_unknown_device_model_or_endpoint():
    devices, models, endpoints = _membership()
    good = dict(C.load_endpoints()[0])
    row = {"device_id": good["device_id"], "model_id": good["model_id"]}
    _assert_row_membership(row, devices, models, endpoints)
    with pytest.raises(AssertionError):
        _assert_row_membership({**row, "device_id": "d999"}, devices, models, endpoints)
    with pytest.raises(AssertionError):
        _assert_row_membership({**row, "model_id": "m999"}, devices, models, endpoints)
    with pytest.raises(AssertionError):
        _assert_row_membership({"device_id": "d0", "model_id": "m1"}, devices, models, endpoints)
