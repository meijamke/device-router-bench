"""Hybrid-LLM adapter：small/large 阈值门映射 + 边界 + 输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_hybrid_llm_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.hybrid_llm_adapter import HybridLlmAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
SMALL = "model:small"
LARGE = "model:large"
NODE = "cascade-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_hybrid_llm_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "问题",
        "decision": "small",
        "selected_model": SMALL,
        "selected_device": NODE,
        "correct": None,
        "quality_score": 0.9,
        "threshold": 0.5,
    }
    step.update(overrides)
    return step


# ---- small/large 阈值门映射 -------------------------------------------------

def test_small_maps_weak_model():
    row = HybridLlmAdapter().convert_step(make_step())
    assert row["decision"] == "small"
    assert row["device_id"] == "d8"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False


def test_large_maps_strong_model():
    row = HybridLlmAdapter().convert_step(make_step(decision="large", selected_model=LARGE))
    assert row["decision"] == "large"
    assert row["device_id"] == "d8"
    assert row["model_id"] == "m0"


def test_quality_score_and_threshold_land_in_signals():
    row = HybridLlmAdapter().convert_step(make_step(quality_score=0.3, threshold=0.6))
    assert row["signals"] == {"quality_score": 0.3, "threshold": 0.6}


def test_total_steps_missing_falls_back():
    step = make_step(step_index=2)
    step.pop("total_steps")
    assert HybridLlmAdapter().convert_step(step)["total_steps"] == 3


def test_empty_context_yields_empty_messages():
    assert HybridLlmAdapter().convert_step(make_step(context=""))["messages"] == []


# ---- 输出行过 device_schema --------------------------------------------------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),
        make_step(decision="large", selected_model=LARGE),
    ]
    v = validator()
    for s in steps:
        v.validate(HybridLlmAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -----------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = HybridLlmAdapter(
        mapping={
            "scenario_id": "s2",
            "devices": {NODE: "d9"},
            "models": {SMALL: "m7"},
        }
    )
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = HybridLlmAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


# ---- 契约：结构实现 TrajectoryProducerAdapter --------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(HybridLlmAdapter(), TrajectoryProducerAdapter)
