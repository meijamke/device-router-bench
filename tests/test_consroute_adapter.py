"""ConsRoute adapter：on-device/edge/cloud 三层 tier 映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_consroute_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.consroute_adapter import ConsRouteAdapter  # noqa: E402
from adapters.contract import TrajectoryProducerAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
ONDEV = "model:on-device"
EDGE = "model:edge"
NODE = "on-device-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_consroute_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "问题",
        "decision": "on-device",
        "selected_model": ONDEV,
        "selected_device": NODE,
        "correct": None,
        "consistency": 0.9,
        "cluster": 1,
    }
    step.update(overrides)
    return step


def test_ondevice_maps_weak_model():
    row = ConsRouteAdapter().convert_step(make_step())
    assert row["decision"] == "on-device"
    assert row["device_id"] == "d10"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False


def test_edge_maps_medium_model():
    row = ConsRouteAdapter().convert_step(make_step(decision="edge", selected_model=EDGE))
    assert row["decision"] == "edge"
    assert row["device_id"] == "d10"
    assert row["model_id"] == "m2"


def test_cloud_maps_null_endpoint():
    row = ConsRouteAdapter().convert_step(make_step(decision="cloud"))
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True


def test_consistency_and_cluster_land_in_signals():
    row = ConsRouteAdapter().convert_step(make_step(consistency=0.5, cluster=3))
    assert row["signals"] == {"consistency": 0.5, "cluster": 3}


def test_all_output_rows_pass_schema():
    steps = [make_step(), make_step(decision="edge", selected_model=EDGE), make_step(decision="cloud")]
    v = validator()
    for s in steps:
        v.validate(ConsRouteAdapter().convert_step(s))


def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = ConsRouteAdapter(mapping={"scenario_id": "s2", "devices": {NODE: "d9"}, "models": {ONDEV: "m7"}})
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"


def test_unknown_observable_maps_to_none():
    adapter = ConsRouteAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


def test_adapter_satisfies_contract_protocol():
    assert isinstance(ConsRouteAdapter(), TrajectoryProducerAdapter)
