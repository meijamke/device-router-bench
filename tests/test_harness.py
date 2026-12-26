"""统一 harness 单测：metrics（帕累托/AIQ/hypervolume/L-DCG/CI）+ units + runner + table + plot。

运行方式（仓库根目录）：pytest tests/test_harness.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import metrics, plot, runner, table, units  # noqa: E402
from adapters.agentrouter_adapter import AgentRouterAdapter, convert_file as ar_convert  # noqa: E402
from adapters.edgerouter_adapter import EdgeRouterAdapter, convert_file as er_convert  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------

class TestParetoFront:
    def test_non_dominated(self):
        pts = [(0.5, 1), (1.0, 2), (0.0, 1.5)]
        front = metrics.pareto_front(pts, (True, False))
        assert [i for i, _ in front] == [0, 1]

    def test_all_frontier_when_tradeoff(self):
        front = metrics.pareto_front([(0.8, 1), (0.6, 0.5)], (True, False))
        assert len(front) == 2

    def test_single_point(self):
        assert [i for i, _ in metrics.pareto_front([(1.0, 2.0)], (True, False))] == [0]


class TestAiq:
    def test_step_envelope(self):
        assert metrics.aiq([(0.5, 1), (1.0, 2)]) == pytest.approx(0.5)

    def test_cheapest_best(self):
        assert metrics.aiq([(1.0, 0), (0.0, 1)]) == pytest.approx(1.0)

    def test_empty(self):
        assert metrics.aiq([]) is None

    def test_single_point_degenerate(self):
        assert metrics.aiq([(0.8, 5)]) == pytest.approx(0.8)

    def test_ignores_none(self):
        assert metrics.aiq([(0.5, 1), (None, 2), (1.0, 2)]) == pytest.approx(0.5)


class TestHypervolume:
    def test_2d(self):
        # (quality, cost)：quality 最大化、cost 最小化；参考 (0, 3)。
        assert metrics.hypervolume([(0.5, 1), (1.0, 2)], (0, 3)) == pytest.approx(1.5)

    def test_nd_single_point(self):
        assert metrics.hypervolume_nd([(1, 1, 1)], (0, 0, 0), (True, True, True)) == pytest.approx(1.0)

    def test_nd_union(self):
        # [0,(1,1,1)] ∪ [0,(1,1,2)] = box (1,1,2)，体积 2。
        assert metrics.hypervolume_nd([(1, 1, 1), (1, 1, 2)], (0, 0, 0), (True, True, True)) == pytest.approx(2.0)

    def test_minimize_direction(self):
        # 单目标最小化：cost ∈ {2, 5}，参考 cost=10 → 支配区域 = [cost, 10]，体积 = 10-min。
        assert metrics.hypervolume_nd([(2,), (5,)], (10,), (False,)) == pytest.approx(8.0)


class TestLatencyWeighted:
    def test_latency_ratio(self):
        assert metrics.latency_ratio(2.0, [1.0, 2.0, 3.0]) == pytest.approx(0.5)
        assert metrics.latency_ratio(2.0, []) == pytest.approx(1.0)
        assert metrics.latency_ratio(None, [1.0]) is None
        assert metrics.latency_ratio(0.0, [1.0]) is None
        assert metrics.latency_ratio(1.0, [1.0]) == pytest.approx(1.0)

    def test_acc_at_1_l(self):
        score, n = metrics.acc_at_1_l([(True, 1.0), (False, 0.5), (True, 0.0), (None, 0.5)])
        assert n == 4
        assert score == pytest.approx(0.25)

    def test_acc_at_1_l_no_valid(self):
        assert metrics.acc_at_1_l([(True, None)]) == (None, 0)

    def test_l_dcg(self):
        score, n = metrics.l_dcg([(True, 1.0, 1), (True, 1.0, 2), (False, 1.0, 1)])
        assert n == 3
        import math
        expected = (1.0 + 1.0 / math.log2(3)) / 3
        assert score == pytest.approx(expected)


class TestBootstrapCi:
    def test_constant(self):
        assert metrics.bootstrap_ci([1.0] * 10) == (1.0, 1.0)

    def test_empty(self):
        assert metrics.bootstrap_ci([]) is None

    def test_range(self):
        ci = metrics.bootstrap_ci([0.0, 1.0], n_boot=200)
        assert 0.0 <= ci[0] <= ci[1] <= 1.0


# ---------------------------------------------------------------------------
# units
# ---------------------------------------------------------------------------

class TestUnits:
    def test_14_algorithms_7_units(self):
        assert len(units.ALGORITHMS) == 14
        assert len(units.UNITS) == 7

    def test_per_step_members(self):
        names = [p.name for p in units.profiles_by_unit("per-step")]
        assert names == ["Hera", "AgentRouter", "EdgeRouter", "BABR"]

    def test_profile_lookup(self):
        assert units.profile_by_key("agentrouter").name == "AgentRouter"
        assert units.profile_by_key("nope") is None

    def test_no_cross_unit_ranking(self):
        # 每个算法恰好归属一个单元（不做跨单元总排名）。
        assert {p.unit for p in units.ALGORITHMS} == set(units.UNITS)


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------

# 真实折算成本模型（测试用）：摊销/电费 + 模型单价（输入/输出分开）都非 null。
def _real_cm() -> dict:
    cm = {}
    for d in ("d0", "d1", "d2", "d3", "d4", "d5"):
        cm[d] = {"amort_usd_per_s": 0.001, "wh_per_s": 0.0001}
    for m, pin, pout in (("m0", 0.15, 0.6), ("m1", 0.2, 0.2), ("m2", 0.5, 0.5), ("m3", 1.2, 1.2)):
        cm[m] = {"price_usd_per_mtok_in": pin, "price_usd_per_mtok_out": pout}
    return cm


def _fixture_rows(tmp_path, convert_fn, adapter, name):
    out = tmp_path / f"{name}_bank.jsonl"
    convert_fn(FIXTURES / f"{name}_steps.jsonl", out, adapter)
    return [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]


class TestRunner:
    def test_evaluate_and_frontier(self, tmp_path):
        ar_rows = _fixture_rows(tmp_path, ar_convert, AgentRouterAdapter(), "agentrouter")
        er_rows = _fixture_rows(tmp_path, er_convert, EdgeRouterAdapter(), "edgerouter")

        report = runner.run(
            {
                "agentrouter": runner.AlgorithmInput("per-step", ar_rows),
                "edgerouter": runner.AlgorithmInput("per-step", er_rows),
            },
            cm=_real_cm(),
        )

        assert report["routeability"] is None
        algs = report["units"]["per-step"]["algorithms"]
        assert len(algs) == 2
        by_key = {a["key"]: a for a in algs}

        # 质量：RowPass = 已判定步中 correct==True 占比。
        assert by_key["agentrouter"]["quality"]["rowpass_rate"] == pytest.approx(5 / 6)
        assert by_key["edgerouter"]["quality"]["rowpass_rate"] == pytest.approx(2 / 3)
        # 成本：真实折算下净成本可得（端侧步 = (amort+wh)*seconds）。
        assert by_key["agentrouter"]["cost"]["net_cost_mean"] is not None
        assert by_key["edgerouter"]["cost"]["net_cost_mean"] is not None
        # L-DCG：AgentRouter 实测延迟步可得；EdgeRouter seconds 占位（latency_measured=False）。
        assert by_key["agentrouter"]["l_dcg"]["n"] >= 1
        assert by_key["edgerouter"]["l_dcg"]["n"] == 0

        pareto = report["units"]["per-step"]["pareto"]
        assert len(pareto["points"]) == 2
        assert len(pareto["frontier"]) == 2  # 质量/成本互有取舍 → 都非支配
        assert pareto["aiq"] is not None
        assert pareto["hypervolume"] is not None

    def test_routeability_from_answer_table(self):
        # 裸 answer_table：2 prefix，m0 恒对、m1 恒错 → headroom = oracle − single_best。
        answer_table = {
            "p1": {"m0": True, "m1": False},
            "p2": {"m0": True, "m1": False},
        }
        report = runner.run({}, answer_table=answer_table)
        assert report["routeability"] is not None
        assert report["routeability"]["routeability"]["oracle_acc"] == pytest.approx(1.0)
        assert report["routeability"]["routeability"]["single_best_acc"] == pytest.approx(1.0)

    def test_quality_none_when_unjudged(self):
        rows = [
            {"instance_id": "a", "step_index": 0, "correct": None},
            {"instance_id": "a", "step_index": 1, "correct": None},
        ]
        q = runner.quality_metrics(rows)
        assert q["rowpass_rate"] is None
        assert q["n_judged"] == 0
        assert q["n_total"] == 2


# ---------------------------------------------------------------------------
# table + plot
# ---------------------------------------------------------------------------

class TestTable:
    def test_per_step_table_has_members_and_missing(self):
        unit_report = {"algorithms": [], "pareto": {"points": []}}
        md = table.render_unit_table("per-step", unit_report)
        for name in ("Hera", "AgentRouter", "EdgeRouter", "BABR"):
            assert name in md
        assert "缺失" in md  # 无结果的成员如实标注缺失

    def test_singleton_no_leaderboard(self):
        md = table.render_unit_table("service", {"algorithms": [], "pareto": {"points": []}})
        assert "PACE" in md
        assert "| 算法 |" not in md  # singleton 不产 leaderboard 表

    def test_render_report_no_cross_unit_total(self):
        report = {"routeability": None, "units": {u: {"algorithms": [], "pareto": {"points": []}} for u in units.UNITS}}
        md = table.render_report(report)
        # 7 个单元各一张表；无「总排名」字样。
        assert md.count("### 单元 ") == 7

    def test_render_report_nested_routeability(self):
        # baselines.evaluate 返回 {routeability: {...}, baselines: {...}}；渲染须取嵌套子对象。
        report = {
            "routeability": {
                "routeability": {"headroom": 0.12, "verdict": "routeable"},
                "baselines": {"SBS": {"acc": 0.5}, "Oracle": {"acc": 0.8}},
            },
            "units": {u: {"algorithms": [], "pareto": {"points": []}} for u in units.UNITS},
        }
        md = table.render_report(report)
        assert "headroom=0.12" in md
        assert "routeable" in md


class TestPlot:
    def test_svg_contains_points(self):
        pareto = {
            "points": [
                {"algorithm": "edgerouter", "quality": 0.667, "cost": 0.001},
                {"algorithm": "agentrouter", "quality": 0.833, "cost": 0.002},
            ],
            "frontier": [
                {"algorithm": "edgerouter", "quality": 0.667, "cost": 0.001},
                {"algorithm": "agentrouter", "quality": 0.833, "cost": 0.002},
            ],
        }
        svg = plot.svg_pareto("per-step", pareto)
        assert svg.startswith("<svg")
        assert "agentrouter" in svg
        assert "edgerouter" in svg

    def test_svg_empty(self):
        svg = plot.svg_pareto("per-step", {"points": [], "frontier": []})
        assert "无可用点" in svg
