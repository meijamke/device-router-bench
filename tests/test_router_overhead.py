"""router_overhead 实际记账（P0-3）：登记表 + 折算 $ + harness CostSave 先扣 + 计时脚手架。

运行方式（仓库根目录）：
    pytest tests/test_router_overhead.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import router_overhead as ROH  # noqa: E402
from harness import runner  # noqa: E402


# ---------------------------------------------------------------------------
# 登记表（router_overhead.json）
# ---------------------------------------------------------------------------

def test_registry_has_all_ten_algorithms():
    cfg = ROH.load_config()
    algs = cfg.get("algorithms") or {}
    expected = {
        "hera", "agentrouter", "edgerouter", "babr",
        "hybrid-llm", "self-ref", "consroute", "hybridinfer",
        "rsi-router", "delegent",
    }
    assert set(algs) == expected


def test_profile_lookup_and_unknown():
    assert ROH.profile("agentrouter") is not None
    assert ROH.profile("AgentRouter") is not None  # key 归一为小写
    assert ROH.profile("no-such-algorithm") is None


def test_agentrouter_public_range():
    p = ROH.profile("agentrouter")
    assert ROH.decision_time_ms(p) == pytest.approx((0.095, 0.134))
    assert ROH.status_of(p) == "public"
    assert "0.095" in ROH.source_of(p) and "0.134" in ROH.source_of(p)


def test_unknown_algorithms_marked_unknown_not_fabricated():
    for key in ("hera", "edgerouter", "babr", "hybrid-llm", "self-ref",
                "consroute", "hybridinfer", "rsi-router", "delegent"):
        p = ROH.profile(key)
        assert ROH.decision_time_ms(p) is None, key  # 无公开/实测数字，不编造
        assert ROH.status_of(p) == "unknown", key


# ---------------------------------------------------------------------------
# 折算 $（单价 null = 未定价 → None；给价后可折算）
# ---------------------------------------------------------------------------

def test_overhead_usd_none_when_price_placeholder():
    # 单价 null（未定价占位）→ 折算 None（不假设为 0）。
    assert ROH.overhead_usd(ROH.profile("agentrouter")) is None
    assert ROH.overhead_usd(ROH.profile("edgerouter")) is None


def test_overhead_usd_single_point_time_with_price():
    # 单点决策时间（自造 profile）+ 决策算力单价 → 折算 $。
    p = {"decision_time_ms": 1.0, "decision_tokens": None, "calls": 1}
    # 1ms = 0.001s × $2/s = $0.002。
    assert ROH.overhead_usd(p, compute_price_usd_per_s=2.0) == pytest.approx(0.002)


def test_overhead_usd_calls_multiplier():
    p = {"decision_time_ms": 10.0, "decision_tokens": None, "calls": 3}
    # 10ms × 3 calls = 30ms = 0.03s × $2/s = $0.06。
    assert ROH.overhead_usd(p, compute_price_usd_per_s=2.0) == pytest.approx(0.06)


def test_overhead_usd_range_not_collapsed():
    # 公开区间（lo<hi）不折叠成单点 → overhead_usd 返回 None（区间走 range）。
    p = ROH.profile("agentrouter")
    assert ROH.overhead_usd(p, compute_price_usd_per_s=2.0) is None
    lo, hi = ROH.overhead_usd_range(p, compute_price_usd_per_s=2.0)
    assert lo == pytest.approx(2.0 * 0.095 / 1000.0)
    assert hi == pytest.approx(2.0 * 0.134 / 1000.0)


def test_overhead_usd_token_component():
    # 决策 token × 决策 LLM 单价 → 折算 $。
    p = {"decision_time_ms": None, "decision_tokens": 1_000_000, "calls": 1}
    assert ROH.overhead_usd(p, decision_price_usd_per_mtok=0.5) == pytest.approx(0.5)


def test_summary_and_format():
    s = ROH.summary(ROH.profile("agentrouter"))
    assert s["decision_time_ms"] == {"lo": 0.095, "hi": 0.134}
    assert s["status"] == "public"
    assert s["usd"] is None  # 未定价
    text = ROH.format_overhead(s)
    assert "0.095" in text and "0.134" in text and "公开" in text and "未定价" in text

    u = ROH.summary(ROH.profile("edgerouter"))
    assert "unknown" in ROH.format_overhead(u)


# ---------------------------------------------------------------------------
# harness：CostSave 先扣 router_overhead（gross vs net contrast）
# ---------------------------------------------------------------------------

def _real_cm() -> dict:
    cm = {}
    for d in ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7",
              "d8", "d9", "d10", "d11", "d12", "d13"):
        cm[d] = {"amort_usd_per_s": 0.001, "wh_per_s": 0.0001}
    for m, pin, pout in (("m0", 1.0, 1.0), ("m1", 0.2, 0.2), ("m2", 0.5, 0.5), ("m3", 1.2, 1.2)):
        cm[m] = {"price_usd_per_mtok_in": pin, "price_usd_per_mtok_out": pout}
    return cm


def _step_row() -> dict:
    return {
        "id": "a@0", "benchmark": "agentrouter", "instance_id": "a",
        "scenario_id": "s4", "step_index": 0, "total_steps": 1,
        "role": "user", "turn": 1, "messages": [], "scheduledOn": "",
        "model_id": "m1", "target_model_id": "m0", "device_id": "d3",
        "is_cloud": False, "seconds": 10.0, "t0": 0.0, "correct": True,
        # P0-2 起 gross CostSave 用真实 token 成本：tokens_in × 云价（输入/输出分开）。
        "selected_model_id": "m1",
        "tokens_in": 1_000_000, "tokens_out": 0,
        "target_tokens_in": 1_000_000, "target_tokens_out": 0,
    }


def test_cost_metrics_gross_vs_net_contrast():
    cm = _real_cm()
    c = runner.cost_metrics([_step_row()], cm, overhead_usd=0.3)
    # gross CostSave（真实 token 成本）= token_cost(m0) − token_cost(m1) = 1.0 − 0.2 = 0.8（未扣）。
    assert c["cost_save_gross_mean"] == pytest.approx(0.8)
    # net CostSave = 0.8 − 0.3（先扣 router_overhead）。
    assert c["cost_save_net_mean"] == pytest.approx(0.5)
    assert c["router_overhead_mean"] == pytest.approx(0.3)
    assert c["router_overhead_recorded"] == 1
    # 净成本 = 模型成本 (0.0011×10=0.011) + overhead 0.3。
    assert c["net_cost_mean"] == pytest.approx(0.311)
    assert c["model_cost_mean"] == pytest.approx(0.011)


def test_cost_metrics_no_overhead_stays_honest():
    cm = _real_cm()
    c = runner.cost_metrics([_step_row()], cm)
    assert c["router_overhead_recorded"] == 0
    assert c["cost_save_net_mean"] is None  # 未扣不等于省了 → None 而非 0.8


def test_evaluate_algorithm_carries_overhead_summary():
    cm = _real_cm()
    res = runner.evaluate_algorithm(
        "agentrouter", "per-step", [_step_row()], cm=cm
    )
    oh = res["overhead"]
    assert oh["status"] == "public"
    assert oh["decision_time_ms"] == {"lo": 0.095, "hi": 0.134}


# ---------------------------------------------------------------------------
# 计时脚手架（benchmarks）
# ---------------------------------------------------------------------------

def test_timeit_structure():
    from benchmarks.bench_router_overhead import timeit

    stat = timeit(lambda: 1 + 1, n_calls=50, repeat=3)
    assert stat["n_calls"] == 50
    assert stat["repeat"] == 3
    assert stat["min_ms"] <= stat["median_ms"] <= stat["max_ms"]
    assert stat["median_ms"] >= 0.0
