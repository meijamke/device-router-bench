"""BABR adapter：commit/continue/defer 三态映射 + 边界 + 全部输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_babr_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.babr_adapter import BabrAdapter  # noqa: E402
from adapters.contract import TrajectoryProducerAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"
WEAK = "model:weak"
MEDIUM = "model:medium"
STRONG = "model:strong"
NODE = "a10-node"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    step = {
        "instance_id": "qmsum_babr_step_0",
        "step_index": 0,
        "total_steps": 1,
        "benchmark": "qmsum",
        "context": "级联问题",
        "decision": "commit",
        "selected_model": WEAK,
        "selected_device": NODE,
        "defer": None,
        "correct": None,
        "confidence": 0.9,
        "entropy": 0.1,
        "margin": 0.8,
    }
    step.update(overrides)
    return step


# ---- 三态 commit/continue/defer ---------------------------------------------

def test_commit_maps_weak_stage_endpoint():
    row = BabrAdapter().convert_step(make_step())
    assert row["decision"] == "commit"
    assert row["device_id"] == "d7"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False
    assert row["defer"] is None
    assert row["correct"] is None
    assert row["signals"]["confidence"] == 0.9


def test_continue_maps_medium_stage_endpoint():
    row = BabrAdapter().convert_step(make_step(decision="continue", selected_model=MEDIUM))
    assert row["decision"] == "continue"
    assert row["device_id"] == "d7"
    assert row["model_id"] == "m2"


def test_strong_stage_maps_m0():
    row = BabrAdapter().convert_step(make_step(decision="commit", selected_model=STRONG))
    assert row["model_id"] == "m0"


def test_defer_decision_keeps_stage_endpoint_and_sets_defer():
    row = BabrAdapter().convert_step(make_step(decision="defer", defer=True, selected_model=STRONG))
    assert row["decision"] == "defer"
    assert row["defer"] is True
    assert row["device_id"] == "d7"  # defer 步仍带级联阶段端点
    assert row["model_id"] == "m0"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False
    assert row["correct"] is None  # defer-human 无矩阵判定 → 恒 null


def test_defer_string_target_preserved():
    row = BabrAdapter().convert_step(make_step(decision="defer", defer="human", selected_model=STRONG))
    assert row["defer"] == "human"
    assert row["model_id"] == "m0"


def test_defer_flag_alone_triggers_defer():
    # defer 真值即使 decision 非 defer 也按 defer-human 处理。
    row = BabrAdapter().convert_step(make_step(defer=True, selected_model=STRONG))
    assert row["defer"] is True
    assert row["model_id"] == "m0"
    assert row["correct"] is None


# ---- 信号 / 边界 ------------------------------------------------------------

def test_synthetic_confidence_signals_land_in_signals():
    row = BabrAdapter().convert_step(make_step(confidence=0.6, entropy=0.4, margin=0.2))
    assert row["signals"] == {"confidence": 0.6, "entropy": 0.4, "margin": 0.2}


def test_total_steps_missing_falls_back():
    step = make_step(step_index=3)
    step.pop("total_steps")
    assert BabrAdapter().convert_step(step)["total_steps"] == 4


def test_empty_context_yields_empty_messages():
    assert BabrAdapter().convert_step(make_step(context=""))["messages"] == []


# ---- 输出行全部过 device_schema（含 defer 步的 null device/model）------------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),
        make_step(decision="continue", selected_model=MEDIUM),
        make_step(decision="defer", defer=True, selected_model=STRONG),
        make_step(decision="defer", defer="human", selected_model=STRONG),
    ]
    v = validator()
    for s in steps:
        v.validate(BabrAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -----------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = BabrAdapter(
        mapping={
            "scenario_id": "s2",
            "devices": {NODE: "d9"},
            "models": {WEAK: "m7"},
        }
    )
    row = adapter.convert_step(make_step())
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = BabrAdapter()
    assert adapter.map_device("unknown-node") is None
    assert adapter.map_model("model:unknown") is None


# ---- 契约：结构实现 TrajectoryProducerAdapter --------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(BabrAdapter(), TrajectoryProducerAdapter)
