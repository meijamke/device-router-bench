"""EdgeRouter adapter：local/offload/cloud 三 action 映射 + 边界 + 全部输出行过 device_schema。

运行方式（仓库根目录）：
    pytest tests/test_edgerouter_adapter.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.contract import TrajectoryProducerAdapter  # noqa: E402
from adapters.edgerouter_adapter import EdgeRouterAdapter  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"

# EdgeRouter 观测设备名（来自 reference/edge-router：demo.py / results/lianlian_result.json）。
JIUWEN = "jiuwen"
SYNCO = "synco"
ADMIN = "admin"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_step(**overrides) -> dict:
    """一条按 EdgeRouter 真实字段结构手写的步记录（默认：local jiuwen）。"""
    step = {
        "case": "demo",
        "step_index": 0,
        "total_steps": 3,
        "action": "local",          # RoutingDecision.action
        "target": JIUWEN,           # RoutingDecision.target（本机设备名）
        "handoff": "cache",         # RoutingDecision.handoff
        "slice_id": 0,              # RoutingDecision.slice_id
        "role": "planner",          # DeviceLogRow.role / Step.role
        "turn": 1,                  # DeviceLogRow.turn / Step.turn
        "node": JIUWEN,             # DeviceLogRow.node（= run_bench 输出的 d.target）
        "seconds": 1.0,             # DeviceLogRow.seconds（占位）
        "need": [3] * 8,            # Step.need
        "context": "总结这段文字",    # Step.context
        "confidence": 0.9,          # Step.confidence
        "difficulty": 0.2,          # Step.difficulty
        "correct": None,            # H 多轮无 step oracle → null
        "t0": 0.0,                  # 采集端补，缺省 0.0
    }
    step.update(overrides)
    return step


# ---- 三类 action -------------------------------------------------------------

def test_local_action_maps_device_and_model():
    row = EdgeRouterAdapter().convert_step(make_step())
    assert row["device_id"] == "d0"
    assert row["model_id"] == "m0"
    assert row["is_cloud"] is False
    assert row["is_composite"] is False
    assert row["scheduledOn"] == JIUWEN
    # 题面 / 身份。
    assert row["id"] == "demo@0"
    assert row["instance_id"] == "demo"
    assert row["role"] == "planner"
    assert row["turn"] == 1
    assert row["messages"] == [{"role": "user", "content": "总结这段文字"}]
    # 第 2 层不启用 / 延迟占位标记。
    assert row["target_model_id"] is None
    assert row["seconds"] == pytest.approx(1.0)
    assert row["latency_kind"] == "wall_s"
    assert row["latency_measured"] is False


def test_offload_action_maps_device_and_model():
    step = make_step(action="offload", target=SYNCO, node=SYNCO, handoff="kv_transfer", role="coder")
    row = EdgeRouterAdapter().convert_step(step)
    assert row["device_id"] == "d1"
    assert row["model_id"] == "m0"
    assert row["is_cloud"] is False
    assert row["scheduledOn"] == SYNCO


def test_cloud_action_nulls_device_and_model():
    step = make_step(action="cloud", target="cloud", node="cloud", handoff="text_recompute", seconds=0.0)
    row = EdgeRouterAdapter().convert_step(step)
    assert row["device_id"] is None
    assert row["model_id"] is None
    assert row["is_cloud"] is True
    assert row["is_composite"] is False
    assert row["scheduledOn"] == ""


# ---- 同模型 m0 标记正确 -------------------------------------------------------

def test_same_model_m0_for_all_three_devices():
    adapter = EdgeRouterAdapter()
    for obs, d in ((JIUWEN, "d0"), (SYNCO, "d1"), (ADMIN, "d2")):
        row = adapter.convert_step(make_step(action="local", target=obs, node=obs))
        assert row["device_id"] == d
        assert row["model_id"] == "m0", f"{obs} 未反查到同模型 m0"


# ---- correct / output 保留 ----------------------------------------------------

def test_correct_from_p1p2_preserved():
    adapter = EdgeRouterAdapter()
    assert adapter.convert_step(make_step(correct=True, answer="42"))["correct"] is True
    assert adapter.convert_step(make_step(correct=False, answer="0"))["correct"] is False


def test_h_multiturn_no_oracle_null():
    # H 多轮 case 无 step oracle → correct 必须为 null（不猜）。
    row = EdgeRouterAdapter().convert_step(make_step(correct=None))
    assert row["correct"] is None


def test_output_from_answer_and_none_preserved():
    adapter = EdgeRouterAdapter()
    assert adapter.convert_step(make_step(correct=True, answer="42"))["output"] == "42"
    assert adapter.convert_step(make_step())["output"] is None


# ---- 边界 --------------------------------------------------------------------

def test_total_steps_missing_falls_back_to_step_index_plus_one():
    step = make_step(step_index=4)
    step.pop("total_steps")
    row = EdgeRouterAdapter().convert_step(step)
    assert row["total_steps"] == 5


def test_total_steps_invalid_falls_back():
    row = EdgeRouterAdapter().convert_step(make_step(step_index=2, total_steps=0))
    assert row["total_steps"] == 3


def test_t0_defaults_to_zero():
    step = make_step()
    step.pop("t0")
    assert EdgeRouterAdapter().convert_step(step)["t0"] == 0.0


def test_empty_context_yields_empty_messages():
    row = EdgeRouterAdapter().convert_step(make_step(context=""))
    assert row["messages"] == []


# ---- 输出行全部过 device_schema -------------------------------------------------

def test_all_output_rows_pass_schema():
    steps = [
        make_step(),  # local jiuwen
        make_step(action="offload", target=SYNCO, node=SYNCO),  # offload synco
        make_step(action="cloud", target="cloud", node="cloud", seconds=0.0),  # cloud
        make_step(correct=True, answer="42"),  # P1/P2 已判定
        make_step(role="coder", turn=2, context="", correct=None),  # H 多轮无 oracle + 空 context
    ]
    v = validator()
    for s in steps:
        v.validate(EdgeRouterAdapter().convert_step(s))


# ---- 零硬编码：映射走配置，可被覆盖 -------------------------------------------

def test_adapter_uses_provided_mapping_not_hardcoded():
    adapter = EdgeRouterAdapter(
        mapping={
            "scenario_id": "s2",
            "devices": {JIUWEN: "d9"},
        }
    )
    row = adapter.convert_step(make_step(target=JIUWEN, node=JIUWEN))
    assert row["device_id"] == "d9"
    assert row["scenario_id"] == "s2"


def test_unknown_observable_maps_to_none():
    adapter = EdgeRouterAdapter()
    assert adapter.map_device("unknown-device") is None


# ---- T9：真机延迟采集路径（实测 ttft/itl/total + state 快照） -------------------

def test_measured_latency_path_sets_measured_true_and_seconds():
    step = make_step(
        ttft_ms=120.0,
        itl_ms=20.0,
        total_ms=700.0,
        state_snapshot={"thermal_headroom": 15.0, "battery_pct": 80, "load": 0.4, "network_rtt_ms": 12.0},
        deployment_id="q4km",
        quant_id="q4_K_M",
    )
    row = EdgeRouterAdapter().convert_step(step)
    assert row["latency_measured"] is True
    assert row["seconds"] == pytest.approx(0.7)  # total_ms / 1000
    assert row["latency_ms"] == 700.0
    assert row["ttft_ms"] == 120.0
    assert row["itl_ms"] == 20.0
    assert row["state_snapshot"]["thermal_headroom"] == 15.0
    assert row["deployment_id"] == "q4km"
    assert row["quant_id"] == "q4_K_M"
    validator().validate(row)


def test_measured_latency_path_accepts_latency_ms_alias():
    step = make_step(ttft_ms=120.0, itl_ms=20.0, latency_ms=700.0)
    row = EdgeRouterAdapter().convert_step(step)
    assert row["latency_measured"] is True
    assert row["latency_ms"] == 700.0
    assert row["seconds"] == pytest.approx(0.7)


def test_placeholder_path_stays_unmeasured_without_new_fields():
    row = EdgeRouterAdapter().convert_step(make_step())
    assert row["latency_measured"] is False
    # 占位路径不落位实测字段（不冒充实测）。
    assert "latency_ms" not in row
    assert "ttft_ms" not in row
    assert "itl_ms" not in row
    assert "state_snapshot" not in row
    assert "deployment_id" not in row


def test_explicit_latency_measured_true_without_telemetry():
    # 采集端可显式声明 measured=true，但无 total → seconds 仍取 DeviceLogRow.seconds。
    step = make_step(seconds=1.5, latency_measured=True)
    row = EdgeRouterAdapter().convert_step(step)
    assert row["latency_measured"] is True
    assert row["seconds"] == pytest.approx(1.5)


# ---- 契约：结构实现 TrajectoryProducerAdapter ---------------------------------

def test_adapter_satisfies_contract_protocol():
    assert isinstance(EdgeRouterAdapter(), TrajectoryProducerAdapter)
