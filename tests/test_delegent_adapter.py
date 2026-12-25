"""Delegent adapter：frontier/slm 端/云委派映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_delegent_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.delegent_adapter import DelegentAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
SLM = "model:slm"
NODE = "slm-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_delegent_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "委派",
        "decision": "slm",
        "selected_model": SLM,
        "selected_device": NODE,
        "correct": None,
        "delegated_to": ["slm"],
    }
    step.update(overrides)
    return step


def test_slm_maps_edge_endpoint():
    row = DelegentAdapter().convert_step(make_step())
    assert row["decision"] == "slm"
    assert row["device_id"] == "d13"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False


def test_frontier_maps_cloud_with_null_endpoint():
    row = DelegentAdapter().convert_step(make_step(decision="frontier"))
    assert row["decision"] == "frontier"
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True


def test_delegated_to_lands_in_signals():
    row = DelegentAdapter().convert_step(make_step(delegated_to=["frontier"]))
    assert row["signals"] == {"delegated_to": ["frontier"]}


def test_all_output_rows_pass_schema():
    steps = [make_step(), make_step(decision="frontier")]
    v = validator()
    for s in steps:
        v.validate(DelegentAdapter().convert_step(s))


def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = DelegentAdapter(mapping={"scenario_id": "s2", "devices": {NODE: "d9"}, "models": {SLM: "m7"}})
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"


def test_unknown_observable_maps_to_none():
    adapter = DelegentAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


def test_adapter_satisfies_contract_protocol():
    assert isinstance(DelegentAdapter(), TrajectoryProducerAdapter)
