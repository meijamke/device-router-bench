"""RSI-Router adapter：large/small 子任务路由映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_rsi_router_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.rsi_router_adapter import RsiRouterAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
LARGE = "model:large"
SMALL = "model:small"
NODE = "subtask-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_rsi_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "子任务",
        "decision": "large",
        "selected_model": LARGE,
        "selected_device": NODE,
        "correct": None,
        "subtask": "multi-hop",
        "skill_text": "strong skill",
        "confidence": 0.8,
    }
    step.update(overrides)
    return step


def test_large_maps_strong_model():
    row = RsiRouterAdapter().convert_step(make_step())
    assert row["decision"] == "large"
    assert row["device_id"] == "d12"
    assert row["model_id"] == "m0"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False


def test_small_maps_weak_model():
    row = RsiRouterAdapter().convert_step(make_step(decision="small", selected_model=SMALL))
    assert row["decision"] == "small"
    assert row["device_id"] == "d12"
    assert row["model_id"] == "m1"


def test_skill_and_subtask_land_in_signals():
    row = RsiRouterAdapter().convert_step(make_step(subtask="extraction", skill_text="weak skill", confidence=0.9))
    assert row["signals"] == {"subtask": "extraction", "skill_text": "weak skill", "confidence": 0.9}


def test_all_output_rows_pass_schema():
    steps = [make_step(), make_step(decision="small", selected_model=SMALL)]
    v = validator()
    for s in steps:
        v.validate(RsiRouterAdapter().convert_step(s))


def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = RsiRouterAdapter(mapping={"scenario_id": "s2", "devices": {NODE: "d9"}, "models": {LARGE: "m7"}})
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"


def test_unknown_observable_maps_to_none():
    adapter = RsiRouterAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


def test_adapter_satisfies_contract_protocol():
    assert isinstance(RsiRouterAdapter(), TrajectoryProducerAdapter)
