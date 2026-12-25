"""HybridInfer adapter：on-device/edge/cloud 三层 tier 映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_hybridinfer_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.hybridinfer_adapter import HybridInferAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
ONDEV = "model:on-device"
EDGE = "model:edge"
NODE = "on-device-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_hybridinfer_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "问题",
        "decision": "on-device",
        "selected_model": ONDEV,
        "selected_device": NODE,
        "correct": None,
        "quality": 0.9,
        "latency": 0.1,
        "cost": 0.0,
        "thermal_headroom": 30.0,
    }
    step.update(overrides)
    return step


def test_ondevice_maps_weak_model():
    row = HybridInferAdapter().convert_step(make_step())
    assert row["decision"] == "on-device"
    assert row["device_id"] == "d11"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False


def test_edge_maps_medium_model():
    row = HybridInferAdapter().convert_step(make_step(decision="edge", selected_model=EDGE))
    assert row["decision"] == "edge"
    assert row["device_id"] == "d11"
    assert row["model_id"] == "m2"


def test_cloud_maps_null_endpoint():
    row = HybridInferAdapter().convert_step(make_step(decision="cloud"))
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True


def test_four_signals_land_in_signals():
    row = HybridInferAdapter().convert_step(make_step(quality=0.8, latency=0.5, cost=0.01, thermal_headroom=20.0))
    assert row["signals"] == {"quality": 0.8, "latency": 0.5, "cost": 0.01, "thermal_headroom": 20.0}


def test_all_output_rows_pass_schema():
    steps = [make_step(), make_step(decision="edge", selected_model=EDGE), make_step(decision="cloud")]
    v = validator()
    for s in steps:
        v.validate(HybridInferAdapter().convert_step(s))


def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = HybridInferAdapter(mapping={"scenario_id": "s2", "devices": {NODE: "d9"}, "models": {ONDEV: "m7"}})
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"


def test_unknown_observable_maps_to_none():
    adapter = HybridInferAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


def test_adapter_satisfies_contract_protocol():
    assert isinstance(HybridInferAdapter(), TrajectoryProducerAdapter)
