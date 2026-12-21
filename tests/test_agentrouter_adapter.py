"""AgentRouter adapter：三类 Selection 映射 + 边界 + 全部输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_agentrouter_adapter.py
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.agentrouter_adapter import AgentRouterAdapter, parse_t0  # noqa: E402
from adapters.contract import TrajectoryProducerAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"

WEAK = "model:qwen2.5-7b:v1"
MEDIUM = "model:qwen2.5-32b:v1"
STRONG = "model:deepseek-v4.1-flash:v1"
MOA = "moa:strong+medium+weak"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    """一条按 step_to_dict 真实字段结构手写的轨迹 step（默认：单模型命中）。"""
    step = {
        "instance_id": "inst-1",
        "step_index": 0,
        "benchmark": "swebench",
        "context": "user: fix the bug",
        "ranked": [WEAK, MEDIUM, STRONG],
        "scores": {WEAK: 0.9, MEDIUM: 0.7, STRONG: 0.5},
        "selected_model_id": WEAK,
        "selected_device_id": "device-weak",
        "is_cloud": False,
        "output": "fixed",
        "observations": {
            WEAK: {
                "success": True,
                "end_to_end_latency_ms": 2000.0,
                "input_tokens": 32,
                "output_tokens": 8,
            }
        },
        "total_steps": 3,
        "collected_at": "2026-12-21T10:00:00+00:00",
    }
    step.update(overrides)
    return step


# ---- 三类 Selection ----------------------------------------------------------

def test_single_model_hit_maps_device_model_and_latency():
    row = AgentRouterAdapter().convert_step(make_step())
    # W5 统一注册：device-weak→d3、model:qwen2.5-7b:v1（弱档）→m1。
    assert row["device_id"] == "d3"
    assert row["model_id"] == "m1"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False
    assert row["scheduledOn"] == "device-weak"
    # 观测 → correct / output / seconds / latency 标记。
    assert row["correct"] is True
    assert row["output"] == "fixed"
    assert row["seconds"] == pytest.approx(2.0)
    assert row["latency_kind"] == "wall_s"
    assert row["latency_measured"] is True
    assert row["latency_ms"] == pytest.approx(2000.0)
    # 身份 / 题面。
    assert row["id"] == "inst-1@0"
    assert row["messages"] == [{"role": "user", "content": "user: fix the bug"}]


def test_moa_composite_maps_model_and_null_device():
    step = make_step(
        selected_model_id=MOA,
        selected_device_id=None,
        is_cloud=False,
        observations={
            MOA: {"success": True, "end_to_end_latency_ms": 3000.0, "input_tokens": 64, "output_tokens": 16}
        },
    )
    row = AgentRouterAdapter().convert_step(step)
    assert row["model_id"] == "m3"
    assert row["device_id"] is None
    assert row["is_composite"] is True
    assert row["is_cloud"] is False
    assert row["scheduledOn"] == ""
    assert row["seconds"] == pytest.approx(3.0)
    assert row["correct"] is True


def test_cloud_step_nulls_device_and_model_keeps_observation():
    step = make_step(
        is_cloud=True,
        selected_model_id=WEAK,  # cloud 兜底首选画像（ranked[0]），进观测不回填 model_id
        selected_device_id=None,
        observations={
            WEAK: {"success": None, "end_to_end_latency_ms": 1500.0, "input_tokens": 16, "output_tokens": 4}
        },
    )
    row = AgentRouterAdapter().convert_step(step)
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True
    assert row["is_composite"] is False
    assert row["scheduledOn"] == ""
    # correct/seconds 仍从 observations[selected_model_id] 读（cloud 观测回填）。
    assert row["correct"] is None
    assert row["seconds"] == pytest.approx(1.5)


# ---- 正确性保留 null ---------------------------------------------------------

def test_correct_none_preserved_as_null():
    step = make_step(observations={WEAK: {"success": None, "end_to_end_latency_ms": 1000.0}})
    row = AgentRouterAdapter().convert_step(step)
    assert row["correct"] is None


def test_output_none_preserved_as_null():
    row = AgentRouterAdapter().convert_step(make_step(output=None))
    assert row["output"] is None


# ---- 边界 --------------------------------------------------------------------

def test_total_steps_missing_falls_back_to_step_index_plus_one():
    step = make_step(step_index=4)
    step.pop("total_steps")
    row = AgentRouterAdapter().convert_step(step)
    assert row["total_steps"] == 5  # step_index + 1


def test_total_steps_invalid_falls_back():
    row = AgentRouterAdapter().convert_step(make_step(step_index=2, total_steps=0))
    assert row["total_steps"] == 3


def test_empty_observations_yields_null_correct_and_zero_seconds():
    step = make_step(observations={})
    row = AgentRouterAdapter().convert_step(step)
    assert row["correct"] is None
    assert row["seconds"] == pytest.approx(0.0)
    assert row["latency_ms"] == pytest.approx(0.0)


def test_t0_parsed_and_fallback():
    ts = AgentRouterAdapter().convert_step(make_step())["t0"]
    assert ts == pytest.approx(datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc).timestamp())
    assert parse_t0("") == 0.0
    assert parse_t0("not-a-date") == 0.0


# ---- 输出行全部过 device_schema -------------------------------------------------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),  # 单模型命中
        make_step(  # MoA 复合
            selected_model_id=MOA, selected_device_id=None,
            observations={MOA: {"success": True, "end_to_end_latency_ms": 3000.0}},
        ),
        make_step(  # 上云
            is_cloud=True, selected_model_id=WEAK, selected_device_id=None,
            observations={WEAK: {"success": None, "end_to_end_latency_ms": 1500.0}},
        ),
        make_step(observations={}, total_steps=None),  # 空 observations + 缺 total_steps
    ]
    v = validator()
    for s in steps:
        v.validate(AgentRouterAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -------------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = AgentRouterAdapter(
        mapping={
            "scenario_id": "s2",
            "devices": {"device-weak": "d9"},
            "models": {WEAK: "m7"},
        }
    )
    row = adapter.convert_step(make_step(selected_device_id="device-weak", selected_model_id=WEAK))
    assert row["device_id"] == "d9"
    assert row["model_id"] == "m7"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = AgentRouterAdapter()
    assert adapter.map_device("device-unknown") is None
    assert adapter.map_model("model:unknown") is None


# ---- 契约：结构实现 TrajectoryProducerAdapter ---------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(AgentRouterAdapter(), TrajectoryProducerAdapter)