"""校验 T10 真机能耗采集：schema 扩展 + 能耗口径 + 采样预算 + 回填聚合。

- device_schema.json 新增可选 `energy_j` / `deployment_id` / `state_snapshot`（不新增 required，旧行仍过）；
- constants 能耗口径（energy_j_per_token / energy_j_from_power_w / nominal_energy_j_per_tok）；
- upstream/energy_capture.py 纯函数（功率积分 / 采样预算上限）；
- upstream/energy_backfill.py 聚合与回填（无实测采样不写数值）。

运行方式（仓库根目录）：
    pytest tests/test_energy_capture.py
"""
import importlib.util
import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import constants as C  # noqa: E402


def load_validator() -> jsonschema.Draft7Validator:
    return jsonschema.Draft7Validator(
        json.loads((ROOT / "device_schema.json").read_text(encoding="utf-8"))
    )


def minimal_row(**overrides) -> dict:
    row = {
        "id": "t1",
        "benchmark": "async_rbench",
        "instance_id": "i0",
        "scenario_id": "s0",
        "step_index": 0,
        "total_steps": 1,
        "role": "worker",
        "turn": 0,
        "messages": [],
        "device_id": "d0",
        "model_id": "m0",
        "scheduledOn": "00000000-0000-0000-0000-000000000000",
        "seconds": 1.0,
        "t0": 1.0,
    }
    row.update(overrides)
    return row


def _load_upstream(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "upstream" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclass 字符串注解解析需要模块已注册
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# schema：energy_j / deployment_id / state_snapshot
# --------------------------------------------------------------------------- #
def test_energy_fields_are_optional_and_pass():
    load_validator().validate(
        minimal_row(
            energy_j=12.5,
            deployment_id="q4km",
            state_snapshot={
                "thermal_headroom": 23.0,
                "battery_pct": 78,
                "load": 0.4,
                "network_rtt_ms": 3.1,
            },
        )
    )


def test_energy_fields_absent_still_pass():
    # 不含新字段的旧式行仍通过（向后兼容，未新增 required）。
    load_validator().validate(minimal_row())


def test_state_snapshot_subfields_null_pass():
    # 子字段 null = 未采；T10 侧重热/电量/负载，network_rtt_ms 可 null。
    load_validator().validate(
        minimal_row(
            deployment_id="q4km",
            state_snapshot={
                "thermal_headroom": None,
                "battery_pct": None,
                "load": None,
                "network_rtt_ms": None,
            },
        )
    )


def test_deployment_id_null_pass():
    # 上云步无 deployment → null。
    load_validator().validate(minimal_row(deployment_id=None))


@pytest.mark.parametrize(
    "bad",
    [
        {"energy_j": -1.0},                                    # 能耗负值越界
        {"energy_j": "12"},                                    # 能耗类型错误
        {"deployment_id": ""},                                 # deployment_id 空串非法
        {"deployment_id": 5},                                  # deployment_id 类型错误
        {"state_snapshot": "hot"},                             # state_snapshot 必须是对象
        {"state_snapshot": {"battery_pct": 101}},              # 电量越界（>100）
        {"state_snapshot": {"battery_pct": -1}},               # 电量越界（<0）
        {"state_snapshot": {"network_rtt_ms": -0.5}},          # 网络时延负值
        {"state_snapshot": {"thermal_headroom": "high"}},      # 热裕量类型错误
        {"state_snapshot": {"load": "high"}},                  # 负载类型错误
    ],
)
def test_energy_negative_cases_rejected(bad):
    with pytest.raises(jsonschema.ValidationError):
        load_validator().validate(minimal_row(**bad))


# --------------------------------------------------------------------------- #
# constants：能耗口径
# --------------------------------------------------------------------------- #
def test_energy_j_per_token():
    assert C.energy_j_per_token(12.5, 10) == 1.25
    assert C.energy_j_per_token(0.0, 5) == 0.0
    assert C.energy_j_per_token(10.0, 1) == 10.0


def test_energy_j_per_token_rejects_below_1():
    with pytest.raises(ValueError):
        C.energy_j_per_token(10.0, 0)


def test_energy_j_from_power_w():
    assert C.energy_j_from_power_w(5.0, 2.0) == 10.0  # J = W·s


def test_nominal_energy_j_per_tok_returns_none_for_placeholder():
    # 阶段 0 谱 energy_j_per_tok 全为 null → 不虚构数字。
    assert C.nominal_energy_j_per_tok("d0", "m0", "q4km") is None


def test_nominal_energy_j_per_tok_computes_when_filled(monkeypatch):
    filled = {
        "device_id": "d0",
        "model_id": "m0",
        "deployment_id": "q4km",
        "energy_j_per_tok": 1.25,
    }
    monkeypatch.setattr(C, "device_model_entry", lambda d, m, x: filled)
    assert C.nominal_energy_j_per_tok("d0", "m0", "q4km") == 1.25


# --------------------------------------------------------------------------- #
# upstream/energy_capture.py：功率积分 + 采样预算
# --------------------------------------------------------------------------- #
def test_integrate_energy_j_trapezoidal():
    ec = _load_upstream("energy_capture")
    # ∫ P dt，梯形积分：(P0/2 + P1 + P2/2)·dt = (0 + 10 + 10)·1 = 20 J
    assert ec.integrate_energy_j([0.0, 10.0, 20.0], 1.0) == pytest.approx(20.0)


def test_integrate_energy_j_single_and_empty():
    ec = _load_upstream("energy_capture")
    assert ec.integrate_energy_j([5.0], 2.0) == pytest.approx(10.0)  # 单点退化为功率×时长
    assert ec.integrate_energy_j([], 1.0) == 0.0


def test_sampling_budget_caps():
    ec = _load_upstream("energy_capture")
    budget = ec.SamplingBudget(max_steps=2, max_tokens=10, max_wall_s=100.0)
    assert not budget.exhausted()
    budget = budget.record(3, 1.0)
    assert not budget.exhausted()
    budget = budget.record(3, 1.0)  # 第 2 步触顶 max_steps
    assert budget.exhausted()
    assert budget.as_dict()["steps_done"] == 2


def test_sampling_budget_tokens_cap():
    ec = _load_upstream("energy_capture")
    budget = ec.SamplingBudget(max_steps=100, max_tokens=5, max_wall_s=100.0)
    budget = budget.record(6, 1.0)  # tokens 触顶
    assert budget.exhausted()


def test_parse_powermetrics_power_mw():
    ec = _load_upstream("energy_capture")
    sample = (
        "CPU Power: 902 mW\n"
        "GPU Power: 0 mW\n"
        "ANE Power: 0 mW\n"
        "Combined Power (CPU + GPU + ANE): 1234 mW\n"
    )
    assert ec.parse_powermetrics_power_mw(sample) == 1234.0


def test_parse_powermetrics_power_mw_ignores_non_combined():
    ec = _load_upstream("energy_capture")
    # 只有 CPU 单列、无 Combined Power → 不把单列当整机 → None。
    assert ec.parse_powermetrics_power_mw("CPU Power: 500 mW\n") is None
    assert ec.parse_powermetrics_power_mw("no match at all") is None


def test_powermetrics_backend_returns_none_without_powermetrics():
    ec = _load_upstream("energy_capture")
    # 无 powermetrics（本机非 macOS）或无权运行时 → sample_w 返回 None（不编造）。
    backend = ec.MacPowermetricsBackend(sudo=False)
    assert backend.sample_w() is None


# --------------------------------------------------------------------------- #
# upstream/energy_backfill.py：聚合 + 回填
# --------------------------------------------------------------------------- #
def test_aggregate_energy_per_tok_mean_and_skips_missing():
    eb = _load_upstream("energy_backfill")
    records = [
        {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km", "energy_j": 10.0, "tokens_out": 10},
        {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km", "energy_j": 20.0, "tokens_out": 10},
        {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km", "energy_j": None, "tokens_out": 10},  # 未采集 → 跳过
    ]
    agg = eb.aggregate_energy_per_tok(records)
    assert ("d0", "m0", "q4km") in agg
    assert agg[("d0", "m0", "q4km")]["n_samples"] == 2
    assert agg[("d0", "m0", "q4km")]["mean_j_per_tok"] == pytest.approx(1.5)


def test_backfill_only_touches_sampled_deployments():
    eb = _load_upstream("energy_backfill")
    profiles = [
        {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km",
         "energy_j_per_tok": None, "status": "placeholder", "note": "x"},
        {"device_id": "d1", "model_id": "m0", "deployment_id": "q4km",
         "energy_j_per_tok": None, "status": "placeholder", "note": "y"},
    ]
    aggregates = {("d0", "m0", "q4km"): {"mean_j_per_tok": 1.5, "n_samples": 2}}
    # dry-run（apply=False）不改原对象，只返回预览
    preview = eb.backfill(profiles, aggregates, apply=False)
    assert preview[0]["energy_j_per_tok"] is None  # 预览不改值（apply=False）
    # apply=True 才回填
    applied = eb.backfill(profiles, aggregates, apply=True)
    assert applied[0]["energy_j_per_tok"] == pytest.approx(1.5)
    assert applied[0]["status"] == "nominal"
    assert applied[1]["energy_j_per_tok"] is None  # 未采样的部署不动
    assert applied[1]["status"] == "placeholder"
