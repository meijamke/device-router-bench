"""统计审计（P0-4）：纯统计量 + CI + 配对 McNemar + audit 端到端。

运行方式（仓库根目录）：
    pytest tests/test_stats_audit.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import stats_audit as SA  # noqa: E402


# ---------------------------------------------------------------------------
# 纯统计量
# ---------------------------------------------------------------------------

class TestBinomialCdf:
    def test_symmetric_half(self):
        # X~Bin(10, 0.5) 对称：P(X<=5) = 0.5 + P(X=5)/2；P(X<=4) = 0.5 - P(X=5)/2。
        p5 = math.comb(10, 5) / 2 ** 10
        assert SA.binomial_cdf(5, 10, 0.5) == pytest.approx(0.5 + p5 / 2, abs=1e-12)
        assert SA.binomial_cdf(4, 10, 0.5) == pytest.approx(0.5 - p5 / 2, abs=1e-12)

    def test_bounds(self):
        assert SA.binomial_cdf(-1, 10, 0.5) == 0.0
        assert SA.binomial_cdf(10, 10, 0.5) == 1.0
        assert SA.binomial_cdf(11, 10, 0.5) == 1.0


class TestMcNemar:
    def test_no_discordant_is_one(self):
        assert SA.mcnemar_pvalue(0, 0) == 1.0

    def test_symmetric_discordant(self):
        # b=c=1 完全对称：双边 p=2*P(X<=1)=2*0.5=1.0（无方向可辨）。
        assert SA.mcnemar_pvalue(1, 1) == pytest.approx(1.0)

    def test_directional_discordant(self):
        # b=0, c=2：X~Bin(2,0.5)，P(X<=0)=0.25 → 双边 p=0.5。
        assert SA.mcnemar_pvalue(0, 2) == pytest.approx(0.5)

    def test_range(self):
        for b, c in [(0, 10), (3, 7), (1, 15), (20, 1)]:
            p = SA.mcnemar_pvalue(b, c)
            assert 0.0 <= p <= 1.0


class TestHolm:
    def test_identity_order_and_cap(self):
        # step-down 单调（非降）封顶：0.01*3=0.03、0.02*2=0.04、0.03*1=0.03→max(0.03,0.04)=0.04。
        adj = SA.holm([0.01, 0.02, 0.03])
        assert adj[0] == pytest.approx(0.03)
        assert adj[1] == pytest.approx(0.04)
        assert adj[2] == pytest.approx(0.04)
        # 全封顶 1.0。
        assert SA.holm([0.9, 0.9, 0.9]) == [1.0, 1.0, 1.0]

    def test_monotone_non_decreasing(self):
        adj = SA.holm([0.3, 0.001, 0.05])
        # step-down 单调：升序位置的校正值非降。
        assert adj[1] <= adj[2] <= adj[0]


class TestBootstrap:
    def test_constant_stat(self):
        ci = SA.bootstrap_ci_prefix(lambda idx: 0.7, 20, n_boot=100, seed=0)
        assert ci == (0.7, 0.7)

    def test_empty(self):
        assert SA.bootstrap_ci_prefix(lambda idx: 0.0, 0) is None


# ---------------------------------------------------------------------------
# 每-prefix 结果 + audit 端到端
# ---------------------------------------------------------------------------

def make_table(correct_map: dict) -> dict:
    """把 ``{prefix: {model: bool|None}}`` 包成 answer_table（嵌套 quant 形态）。"""
    table = {}
    for prefix, models in correct_map.items():
        table[prefix] = {}
        for model, corr in models.items():
            table[prefix][model] = {"fp16": {"correct": corr, "tokens_in": 0, "tokens_out": 0}}
    return table


class TestAudit:
    def test_accuracy_of_and_ci_contains_point(self):
        outcomes = [("p0", True), ("p1", False), ("p2", True), ("p3", True)]
        rate, n_pass, n_judged = SA.accuracy_of(outcomes)
        assert rate == pytest.approx(0.75)
        assert (n_pass, n_judged) == (3, 4)
        ci = SA.accuracy_bootstrap_ci(outcomes, n_boot=200, seed=0)
        assert ci[0] <= rate <= ci[1]

    def test_accuracy_of_unjudged_is_nan(self):
        rate, n_pass, n_judged = SA.accuracy_of([("p0", None), ("p1", None)])
        assert math.isnan(rate)
        assert n_judged == 0

    def test_audit_structure_on_real_split(self):
        import routeability as R

        table, meta = R.load_answer_table(ROOT / "data" / "answertable" / "answer_table.json")
        table = R.select_split(table, meta, "test")
        result = SA.audit(table, split="test", n_boot=100)

        assert result["meta"]["n_prefix"] == 71
        assert set(result["units"]) == {"per-step", "per-query", "per-subtask"}
        # routeability 门禁：not-routeable + headroom 带 CI。
        assert result["routeability"]["verdict"] == "not-routeable"
        assert result["routeability"]["headroom_ci95"][0] <= result["routeability"]["headroom"] <= result["routeability"]["headroom_ci95"][1]
        # 每单元 4/4/2 算法，均带 accuracy + CI + seed 稳定性 + 逐数据集拆解。
        for unit, n_alg in (("per-step", 4), ("per-query", 4), ("per-subtask", 2)):
            algs = result["units"][unit]["algorithms"]
            assert len(algs) == n_alg
            for a in algs:
                assert a["accuracy_ci95"][0] <= a["accuracy"] <= a["accuracy_ci95"][1]
                assert len(a["seed_stability"]["accuracy_per_seed"]) == len(SA.SEEDS)
                assert a["seed_stability"]["std"] >= 0.0
                assert set(a["by_dataset"]) == {"mtrag", "qmsum"}
                for ds, cell in a["by_dataset"].items():
                    assert cell["ci95"][0] <= cell["accuracy"] <= cell["ci95"][1]
            # dataset_counts 与 test split 的实际分布一致。
            assert result["units"][unit]["dataset_counts"] == {"mtrag": 39, "qmsum": 32}
        # McNemar 结果带 p + p_holm + significant。
        for p in result["units"]["per-step"]["pairs"]:
            if p["kind"] != "baseline-random":
                assert 0.0 <= p["p"] <= 1.0
                assert 0.0 <= p["p_holm"] <= 1.0
                assert isinstance(p["significant"], bool)

    def test_edge_router_equals_sbs(self):
        import routeability as R

        table, meta = R.load_answer_table(ROOT / "data" / "answertable" / "answer_table.json")
        table = R.select_split(table, meta, "test")
        result = SA.audit(table, split="test", n_boot=100)
        er_vs_sbs = next(
            p for p in result["units"]["per-step"]["pairs"]
            if p["a"] == "edgerouter" and p["b"] == "SBS"
        )
        assert er_vs_sbs["discordant_a_only"] == 0
        assert er_vs_sbs["discordant_b_only"] == 0
        assert er_vs_sbs["p"] == 1.0
        assert er_vs_sbs["significant"] is False
