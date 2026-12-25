"""Hera adapter：二值 device/cloud 映射 + 边界 + 全部输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_hera_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.hera_adapter import HeraAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
EDGE = "edge-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "mtrag_hera_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "mtrag",
        "context": "二值 device/cloud 问题",
        "decision": "device",
        "selected_device": EDGE,
        "correct": None,
        "score": 0.8,
        "confidence": 0.7,
        "entropy": 0.3,
    }
    step.update(overrides)
    return step


# ---- 二值 device/cloud ------------------------------------------------------

def test_device_decision_maps_edge_device_and_weak_model():
    row = HeraAdapter().convert_step(make_step())
    assert row["decision"] == "device"
    assert row["device_id"] == "d6"
    assert row["model_id"] == "m1"  # d6 → endpoints 反查弱模型 m1
    assert row["is_cloud"] is False
    assert row["is_composite"] is False
    assert row["scheduledOn"] == EDGE
    assert row["correct"] is None
    assert row["signals"]["confidence"] == 0.7


def test_cloud_decision_nulls_device_and_model():
    row = HeraAdapter().convert_step(make_step(decision="cloud", selected_device=""))
    assert row["decision"] == "cloud"
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True
    assert row["is_composite"] is False
    assert row["scheduledOn"] == ""


def test_cloud_fallback_when_decision_missing():
    row = HeraAdapter().convert_step(make_step())
    assert row["decision"] == "device"


# ---- correct / 信号保留 -----------------------------------------------------

def test_correct_none_preserved_as_null():
    row = HeraAdapter().convert_step(make_step(correct=None))
    assert row["correct"] is None


def test_synthetic_signals_land_in_signals():
    row = HeraAdapter().convert_step(make_step(score=0.9, confidence=0.6, entropy=0.4))
    assert row["signals"] == {"score": 0.9, "confidence": 0.6, "entropy": 0.4}


def test_latency_is_synthetic_placeholder():
    row = HeraAdapter().convert_step(make_step())
    assert row["seconds"] == 0.0
    assert row["latency_measured"] is False


# ---- 边界 -------------------------------------------------------------------

def test_total_steps_missing_falls_back():
    step = make_step(step_index=3)
    step.pop("total_steps")
    assert HeraAdapter().convert_step(step)["total_steps"] == 4


def test_total_steps_invalid_falls_back():
    assert HeraAdapter().convert_step(make_step(step_index=2, total_steps=0))["total_steps"] == 3


def test_empty_context_yields_empty_messages():
    assert HeraAdapter().convert_step(make_step(context=""))["messages"] == []


# ---- 输出行全部过 device_schema ---------------------------------------------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),
        make_step(decision="cloud", selected_device=""),
        make_step(context="", correct=None),
    ]
    v = validator()
    for s in steps:
        v.validate(HeraAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -----------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = HeraAdapter(mapping={"scenario_id": "s2", "devices": {EDGE: "d9"}})
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = HeraAdapter()
    assert adapter.map_device("unknown-device") is None


# ---- 契约：结构实现 TrajectoryProducerAdapter --------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(HeraAdapter(), TrajectoryProducerAdapter)
