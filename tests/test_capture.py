"""T11 采集：预算上限 / 多模型矩阵 / schema 校验 / 旧 7960 行降级。

运行方式（仓库根目录）：
    pytest tests/test_capture.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import constants as C  # noqa: E402
from capture.backend import InferenceResult, InvokeRequest, MockBackend  # noqa: E402
from capture.budget import (  # noqa: E402
    MAX_PREFIXES,
    MAX_STEPS_PER_PREFIX,
    MAX_TOTAL_STEPS,
    SamplingBudget,
)
from capture.runner import Prefix, emit_bank, run_capture  # noqa: E402
from capture.spec import CaptureSpec, endpoints_for_scenario  # noqa: E402

SCHEMA = json.loads((ROOT / "device_schema.json").read_text(encoding="utf-8"))


def _validator():
    return jsonschema.Draft7Validator(SCHEMA)


def _prefixes(n: int) -> list[Prefix]:
    return [
        Prefix(
            id=f"p{i}",
            messages=[{"role": "user", "content": f"q{i}"}],
            reference=f"ref-{i}",
            judge_method="exact",
        )
        for i in range(n)
    ]


def _judge(prefix: Prefix, output: str | None) -> bool | None:
    """测试 judge：无 reference/无 output → None；否则 output==reference。"""
    if output is None or prefix.reference is None:
        return None
    return output == prefix.reference


class _TimedBackend:
    """模拟「真机计时」后端（仅测试管线字段传播，不代表真实数据）。"""

    measured = True

    def invoke(self, req: InvokeRequest) -> InferenceResult:
        return InferenceResult(
            output=f"out-{req.model_id}",
            end_to_end_s=0.42,
            ttft_ms=87.0,
            tokens_out=2,
            measured=True,
        )


# ---- 采样预算：硬上限 + 运行预算 -------------------------------------------

def test_budget_default_within_hard_caps():
    b = SamplingBudget()
    assert b.max_prefixes <= MAX_PREFIXES
    assert b.max_steps_per_prefix <= MAX_STEPS_PER_PREFIX
    assert b.max_total_steps <= MAX_TOTAL_STEPS


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_prefixes": MAX_PREFIXES + 1},
        {"max_steps_per_prefix": MAX_STEPS_PER_PREFIX + 1},
        {"max_total_steps": MAX_TOTAL_STEPS + 1},
    ],
)
def test_budget_rejects_over_hard_caps(kwargs):
    with pytest.raises(ValueError):
        SamplingBudget(**kwargs)


# ---- 采集矩阵：多模型 + 异模型 s4 ------------------------------------------

def test_s4_endpoints_are_multi_model():
    targets = endpoints_for_scenario("s4")
    models = {t.model_id for t in targets}
    assert len(models) >= 2, f"expect >=2 models in s4, got {models}"
    assert models == {"m0", "m1", "m2"}


# ---- run_capture：schema 校验 + 预算截断 + latency_measured 传播 ------------

def test_run_capture_multi_model_schema_valid_and_correct_non_null():
    rows = run_capture(
        prefixes=_prefixes(2),
        spec=CaptureSpec(scenario_ids=("s4",)),
        budget=SamplingBudget(max_prefixes=50, max_steps_per_prefix=3, max_total_steps=150),
        backend=MockBackend(),
        judge=_judge,
        validate=True,
    )
    v = _validator()
    assert len(rows) == 6  # 2 前缀 × 3 端点（e3/e4/e5）
    models = {r["model_id"] for r in rows}
    assert models == {"m0", "m1", "m2"}  # 多模型
    for r in rows:
        v.validate(r)
        assert r["correct"] is not None  # correct 非空（judge 已判定）
        assert r["latency_measured"] is False  # Mock 后端不是实测
        assert r["scenario_id"] == "s4"


def test_run_capture_budget_caps_total_steps():
    rows = run_capture(
        prefixes=_prefixes(100),
        spec=CaptureSpec(scenario_ids=("s4",)),
        budget=SamplingBudget(max_prefixes=100, max_steps_per_prefix=3, max_total_steps=12),
        backend=MockBackend(),
        judge=_judge,
        validate=True,
    )
    assert len(rows) == 12  # 受 max_total_steps 截断


def test_run_capture_budget_caps_prefixes():
    rows = run_capture(
        prefixes=_prefixes(100),
        spec=CaptureSpec(scenario_ids=("s4",)),
        budget=SamplingBudget(max_prefixes=4, max_steps_per_prefix=3, max_total_steps=150),
        backend=MockBackend(),
        judge=_judge,
        validate=True,
    )
    assert len(rows) == 12  # 4 前缀 × 3 端点


def test_run_capture_timed_backend_sets_latency_measured_true():
    rows = run_capture(
        prefixes=_prefixes(1),
        spec=CaptureSpec(scenario_ids=("s4",)),
        budget=SamplingBudget(),
        backend=_TimedBackend(),
        judge=_judge,
        validate=True,
    )
    assert len(rows) == 3
    for r in rows:
        v = _validator()
        v.validate(r)
        assert r["latency_measured"] is True
        assert r["latency_kind"] == "wall_s"
        assert r["latency_ms"] == pytest.approx(420.0)
        assert r["ttft_ms"] == 87.0


def test_emit_bank_roundtrip(tmp_path):
    rows = run_capture(
        prefixes=_prefixes(1),
        spec=CaptureSpec(scenario_ids=("s4",)),
        budget=SamplingBudget(),
        backend=MockBackend(),
        judge=_judge,
        validate=True,
    )
    out = tmp_path / "bank.jsonl"
    n = emit_bank(rows, out)
    assert n == len(rows)
    read = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert read == rows


# ---- 旧 7960 行降级：provenance + 代码强制 ---------------------------------

def test_old_bank_downgraded_to_ledger():
    role = C.artifact_role("device_bank.jsonl")
    assert role == "ledger"
    assert C.is_quality_loop_eligible("device_bank.jsonl") is False


def test_new_multimodel_bank_quality_loop_eligible():
    assert C.artifact_role("results/new_multimodel_bank.jsonl") == "quality_loop"
    assert C.is_quality_loop_eligible("results/new_multimodel_bank.jsonl") is True


def test_unregistered_path_defaults_eligible():
    # 未登记数据不静默阻断（按内容本身决定，如 score 同模型退化）。
    assert C.is_quality_loop_eligible("some/unknown/bank.jsonl") is True
