"""Self-REF adapter：local/cloud/abstain 三态映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_self_ref_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.self_ref_adapter import SelfRefAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
LOCAL = "model:local"
NODE = "local-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_self_ref_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "问题",
        "decision": "local",
        "selected_model": LOCAL,
        "selected_device": NODE,
        "correct": None,
        "confidence": 0.8,
    }
    step.update(overrides)
    return step


# ---- local/cloud/abstain 三态映射 -------------------------------------------

def test_local_maps_local_endpoint():
    row = SelfRefAdapter().convert_step(make_step())
    assert row["decision"] == "local"
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False
    assert row["abstained"] is False
    assert row["correct"] is None  # 未判定占位，join 后回填


def test_cloud_maps_cloud_with_null_endpoint():
    row = SelfRefAdapter().convert_step(make_step(decision="cloud"))
    assert row["decision"] == "cloud"
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True
    assert row["abstained"] is False


def test_abstain_maps_local_endpoint_with_abstained_flag():
    row = SelfRefAdapter().convert_step(make_step(decision="abstain", confidence=0.1))
    assert row["decision"] == "abstain"
    assert row["abstained"] is True
    assert row["device_id"] == "d9"  # 本地模型已生成 ŷ，仍带本地端点
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False
    assert row["correct"] is None  # 拒答无判定 → 恒 null


def test_abstain_output_is_none_even_when_provided():
    row = SelfRefAdapter().convert_step(make_step(decision="abstain", output="refused", correct=True))
    assert row["correct"] is None
    assert row["output"] is None


def test_confidence_lands_in_signals():
    row = SelfRefAdapter().convert_step(make_step(confidence=0.6))
    assert row["signals"] == {"confidence": 0.6}


# ---- 输出行过 device_schema（含 cloud/abstain 的 null device/model）---------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),
        make_step(decision="cloud"),
        make_step(decision="abstain", confidence=0.1),
    ]
    v = validator()
    for s in steps:
        v.validate(SelfRefAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -----------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = SelfRefAdapter(
        mapping={
            "scenario_id": "s2",
            "devices": {NODE: "d9"},
            "models": {LOCAL: "m7"},
        }
    )
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = SelfRefAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


# ---- 契约：结构实现 TrajectoryProducerAdapter --------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(SelfRefAdapter(), TrajectoryProducerAdapter)
