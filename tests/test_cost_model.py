"""成本模型 T4：统一折算公式 + 两行记账（模型成本 vs router_overhead）+ 8 种口径。

运行方式（仓库根目录）：
    pytest tests/test_cost_model.py
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cost_model as CM  # noqa: E402


# ---- 8 种成本口径的 $ 折算判定 ------------------------------------------------

def test_dollar_convertible_dimensions():
    assert CM.dollar_convertible_dimensions() == [
        "GPU-hours", "GPU-seconds", "$-token", "USD-query",
    ]


def test_relative_dimensions_marked_not_into_frontier():
    # 无法折算 $ 的 4 种标「相对值」不入主前沿。
    assert CM.relative_dimensions() == ["占比", "云调用次数", "激活参数×token", "κ"]


def test_cost_dimensions_total_eight():
    assert len(CM.COST_DIMENSIONS) == 8


# ---- cost_model 视图（model_id | device_id → 成本参数）------------------------

def test_load_cost_model_has_model_and_device_keys():
    cm = CM.load_cost_model()
    # 模型键（云侧单价，输入/输出分开；P0-2 真实价）。
    assert cm["m0"]["price_usd_per_mtok_in"] == 0.15
    assert cm["m0"]["price_usd_per_mtok_out"] == 0.6
    # m1/m2 已下架（Qwen2.5 系列）→ null，不编造。
    assert cm["m1"]["price_usd_per_mtok_in"] is None
    assert cm["m1"]["price_usd_per_mtok_out"] is None
    assert cm["m2"]["price_usd_per_mtok_in"] is None
    # 设备键（端侧摊销/电费，P0-2 可配置假设，非 null）。
    assert "amort_usd_per_s" in cm["d0"]
    assert "wh_per_s" in cm["d0"]
    assert cm["d0"]["amort_usd_per_s"] == pytest.approx(3.16880878e-05)
    assert cm["d0"]["wh_per_s"] == pytest.approx(1.16666667e-05)
    # 命名空间不重叠：model_id（m?）与 device_id（d?）同放一个 dict 也不冲突。
    assert "m0" in cm and "d0" in cm
    assert set(cm) >= {"m0", "m1", "m2", "m3", "d0", "d1", "d2", "d3", "d4", "d5"}


# ---- 统一折算公式 -------------------------------------------------------------

def test_cloud_cost_usd_uses_per_mtok_unit():
    # price_usd_per_mtok 是「美元/百万 token」，输入/输出分开：1M in × $0.15 + 1M out × $0.6 = $0.75。
    assert CM.cloud_cost_usd(1_000_000, 1_000_000, 0.15, 0.6) == pytest.approx(0.75)
    assert CM.cloud_cost_usd(2_000_000, 500_000, 1.0, 0.2) == pytest.approx(2.0 + 0.1)


def test_cloud_cost_usd_missing_returns_none():
    assert CM.cloud_cost_usd(None, 1_000_000, 1.0, 1.0) is None
    assert CM.cloud_cost_usd(1_000_000, None, 1.0, 1.0) is None
    assert CM.cloud_cost_usd(1_000_000, 1_000_000, None, 1.0) is None
    assert CM.cloud_cost_usd(1_000_000, 1_000_000, 1.0, None) is None
    assert CM.cloud_cost_usd(1_000_000, 1_000_000, "1.0", 1.0) is None  # 非数值


def test_device_cost_usd_amortization_plus_electricity():
    # (0.001 + 0.0005) × 100s = $0.15。
    assert CM.device_cost_usd(100.0, 0.001, 0.0005) == pytest.approx(0.15)


def test_device_cost_usd_missing_returns_none():
    assert CM.device_cost_usd(None, 0.001, 0.0005) is None
    assert CM.device_cost_usd(100.0, None, 0.0005) is None
    assert CM.device_cost_usd(100.0, 0.001, None) is None


def test_model_cost_usd_cloud_with_explicit_price():
    step = {"is_cloud": True, "device_id": None, "model_id": None, "seconds": 0.0}
    assert CM.model_cost_usd(
        step, tokens_in=1_000_000, tokens_out=1_000_000,
        cloud_price_usd_per_mtok_in=0.15, cloud_price_usd_per_mtok_out=0.6,
    ) == pytest.approx(0.75)


def test_model_cost_usd_cloud_with_model_id_from_cm():
    cm = {"m0": {"price_usd_per_mtok_in": 0.15, "price_usd_per_mtok_out": 0.6}}
    step = {"is_cloud": True, "model_id": "m0", "seconds": 0.0}
    assert CM.model_cost_usd(step, cm, tokens_in=1_000_000, tokens_out=1_000_000) \
        == pytest.approx(0.75)


def test_model_cost_usd_cloud_unpriced_model_returns_none():
    # m1/m2 已下架 → null 价 → 无法折算 $ → None（不编造）。
    cm = {"m1": {"price_usd_per_mtok_in": None, "price_usd_per_mtok_out": None}}
    step = {"is_cloud": True, "model_id": "m1", "seconds": 0.0}
    assert CM.model_cost_usd(step, cm, tokens_in=1_000_000, tokens_out=1_000_000) is None


def test_model_cost_usd_device_with_explicit_cm():
    cm = {"d0": {"amort_usd_per_s": 0.001, "wh_per_s": 0.0005}}
    step = {"is_cloud": False, "device_id": "d0", "seconds": 100.0}
    assert CM.model_cost_usd(step, cm) == pytest.approx(0.15)


def test_model_cost_usd_device_uses_assumption_values():
    # d0 已回填摊销/电费假设 → 端侧成本 = (amort+wh) × seconds。
    step = {"is_cloud": False, "device_id": "d0", "seconds": 100.0}
    assert CM.model_cost_usd(step) == pytest.approx((3.16880878e-05 + 1.16666667e-05) * 100.0)


def test_model_cost_usd_unknown_device_returns_none():
    step = {"is_cloud": False, "device_id": "d99", "seconds": 100.0}
    assert CM.model_cost_usd(step) is None


# ---- P0-2 端侧假设公式 + 真实 token 成本算子 -----------------------------------

def test_amort_usd_per_s_formula():
    # 800 USD / (3 年 × 365.25 天 × 24h × 3600s × 1.0) ≈ 8.45e-6。
    assert CM.amort_usd_per_s(800, 3, 1.0) == pytest.approx(8.45015675e-06)
    assert CM.amort_usd_per_s(None, 3, 1.0) is None
    assert CM.amort_usd_per_s(800, 0, 1.0) is None  # 年限 ≤ 0 → 无意义


def test_wh_per_s_formula():
    # 150 W / 1000 × $0.12/kWh / 3600 = 5e-6。
    assert CM.wh_per_s(150, 0.12) == pytest.approx(5e-06)
    assert CM.wh_per_s(None, 0.12) is None


def test_model_token_cost_usd_real_price():
    cm = {"m0": {"price_usd_per_mtok_in": 0.15, "price_usd_per_mtok_out": 0.6}}
    assert CM.model_token_cost_usd("m0", 1_000_000, 1_000_000, cm) == pytest.approx(0.75)
    assert CM.model_token_cost_usd("m1", 1_000_000, 1_000_000, cm) is None  # 未定价
    assert CM.model_token_cost_usd(None, 1_000_000, 1_000_000, cm) is None


def test_cheapest_correct_model_picks_priced_correct():
    cells = {
        "m0": {"correct": True, "tokens_in": 1000, "tokens_out": 100},
        "m1": {"correct": True, "tokens_in": 1000, "tokens_out": 100},  # 未定价 → 跳过
        "m2": {"correct": False, "tokens_in": 10, "tokens_out": 10},   # 不正确 → 跳过
    }
    cm = {"m0": {"price_usd_per_mtok_in": 0.15, "price_usd_per_mtok_out": 0.6},
          "m1": {"price_usd_per_mtok_in": None, "price_usd_per_mtok_out": None}}
    assert CM.cheapest_correct_model(cells, cm, "fp16") == ("m0", 1000, 100)


def test_cheapest_correct_model_no_priced_correct_returns_none():
    cells = {
        "m1": {"correct": True, "tokens_in": 1000, "tokens_out": 100},  # 未定价
    }
    cm = {"m1": {"price_usd_per_mtok_in": None, "price_usd_per_mtok_out": None}}
    assert CM.cheapest_correct_model(cells, cm, "fp16") is None


# ---- 两行记账 + 净 CostSave ---------------------------------------------------

def test_router_overhead_usd_flat_and_dict_forms():
    assert CM.router_overhead_usd({"router_overhead_usd": 0.03}) == pytest.approx(0.03)
    assert CM.router_overhead_usd({"router_overhead": {"usd": 0.04}}) == pytest.approx(0.04)
    assert CM.router_overhead_usd({}) is None


def test_net_cost_usd_model_plus_overhead():
    cm = {"d0": {"amort_usd_per_s": 0.001, "wh_per_s": 0.0005}}
    step = {
        "is_cloud": False, "device_id": "d0", "seconds": 100.0,
        "router_overhead_usd": 0.05,
    }
    assert CM.net_cost_usd(step, cm) == pytest.approx(0.15 + 0.05)


def test_net_cost_usd_missing_overhead_is_none():
    # router_overhead 未记录时不悄悄按 0 计（如实标「未记」）。
    cm = {"d0": {"amort_usd_per_s": 0.001, "wh_per_s": 0.0005}}
    step = {"is_cloud": False, "device_id": "d0", "seconds": 100.0}
    assert CM.net_cost_usd(step, cm) is None


def test_cost_save_net_deducts_router_overhead():
    # 模型成本省 0.8，扣 router_overhead 0.3 → 净省 0.5。
    assert CM.cost_save_net(0.8, 0.3) == pytest.approx(0.5)
    # 开销大于节约 → 净为负（路由反而更贵，不许虚高）。
    assert CM.cost_save_net(0.8, 0.9) == pytest.approx(-0.1)


def test_cost_save_net_missing_returns_none():
    assert CM.cost_save_net(None, 0.3) is None
    assert CM.cost_save_net(0.8, None) is None


def test_cost_save_net_chain_with_score():
    # 与 score.cost_save 的 gross 模型成本差串联：先扣再判（用显式 prices，因默认
    # price_map 仅 m0 定价，m1/m2 已下架 → None）。
    import score as S

    gross = S.cost_save(
        {"model_id": "m1", "target_model_id": "m0"},
        prices={"m0": 0.6, "m1": 0.15},
    )  # 0.15 → 0.6，省 0.45
    assert gross == pytest.approx(0.45)
    assert CM.cost_save_net(gross, CM.router_overhead_usd({"router_overhead_usd": 0.3})) \
        == pytest.approx(0.15)
