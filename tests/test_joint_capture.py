"""三轴联合采集 `upstream/joint_capture.py`：纯函数离线单测（无需真机）。

覆盖：流式延迟计时、按时间戳的能耗积分、powermetrics 功率解析、judge 分派。
HTTP/线程真机路径不在此测（由 joint_measure 在真机上执行）。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "upstream"))

import joint_capture as jc  # noqa: E402


# ---- measure_stream（流式延迟） -------------------------------------------------
def test_measure_stream_ttft_itl_total():
    lat = jc.measure_stream(100.0, [100.2, 100.25, 100.35])
    assert lat["n_tokens"] == 3
    assert lat["ttft_ms"] == pytest.approx(200.0)
    assert lat["total_ms"] == pytest.approx(350.0)
    assert lat["itl_ms"] == pytest.approx(75.0)


def test_measure_stream_single_token_itl_null():
    lat = jc.measure_stream(100.0, [100.3])
    assert lat["n_tokens"] == 1
    assert lat["ttft_ms"] == pytest.approx(300.0)
    assert lat["itl_ms"] is None


def test_measure_stream_empty_all_null():
    assert jc.measure_stream(100.0, []) == {
        "ttft_ms": None, "itl_ms": None, "total_ms": None, "n_tokens": 0,
    }


# ---- integrate_energy_j_timed（按时间戳积分） ------------------------------------
def test_integrate_energy_j_timed_trapezoidal():
    # ∫ P dt：两段 Δt=1s，(P0+P1)/2*1 + (P1+P2)/2*1 = 5 + 15 = 20 J
    assert jc.integrate_energy_j_timed([0.0, 10.0, 20.0], [0.0, 1.0, 2.0]) == pytest.approx(20.0)


def test_integrate_energy_j_timed_uses_actual_dt():
    # 实际时间戳不等间隔：Δt=[2,1] → (0+10)/2*2 + (10+20)/2*1 = 10 + 15 = 25 J
    assert jc.integrate_energy_j_timed([0.0, 10.0, 20.0], [0.0, 2.0, 3.0]) == pytest.approx(25.0)


def test_integrate_energy_j_timed_single_point_none():
    # 单点无法积分（无时间跨度）→ None，不编造。
    assert jc.integrate_energy_j_timed([5.0], [0.0]) is None


def test_integrate_energy_j_timed_empty_zero():
    assert jc.integrate_energy_j_timed([], []) == 0.0


# ---- parse_powermetrics_power_mw -------------------------------------------------
def test_parse_powermetrics_power_mw():
    sample = (
        "CPU Power: 902 mW\n"
        "GPU Power: 0 mW\n"
        "ANE Power: 0 mW\n"
        "Combined Power (CPU + GPU + ANE): 1234 mW\n"
    )
    assert jc.parse_powermetrics_power_mw(sample) == 1234.0


def test_parse_powermetrics_power_mw_ignores_non_combined():
    assert jc.parse_powermetrics_power_mw("CPU Power: 500 mW\n") is None
    assert jc.parse_powermetrics_power_mw("no match") is None


# ---- judge ----------------------------------------------------------------------
def test_judge_arithmetic_takes_last_number():
    assert jc.judge_arithmetic("The answer is 42.", "42") is True
    assert jc.judge_arithmetic("The answer is 43.", "42") is False


def test_judge_arithmetic_no_number_returns_none():
    assert jc.judge_arithmetic("no number here", "42") is None
    assert jc.judge_arithmetic(None, "42") is None
    assert jc.judge_arithmetic("42", None) is None


def test_judge_exact_normalizes():
    assert jc.judge_exact("  Hello World ", "hello world") is True
    assert jc.judge_exact("hello", "world") is False


def test_judge_dispatch_open_ended_none():
    assert jc.judge("open_ended", "anything", "anything") is None
    assert jc.judge("arithmetic", "42", "42") is True
    assert jc.judge("exact", "42", "42") is True
