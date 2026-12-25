"""per-step 组结构级对齐（T8）：折算纯函数 + join + 合成替身 + driver 端到端。

运行方式（仓库根目录）：
    pytest tests/test_perstep_align.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import perstep_align as PA  # noqa: E402


def make_table(correct_map: dict) -> dict:
    """把 ``{prefix: {model: bool|None}}`` 包成 answer_table（嵌套 quant 形态）。"""
    table = {}
    for prefix, models in correct_map.items():
        table[prefix] = {}
        for model, corr in models.items():
            table[prefix][model] = {"fp16": {"correct": corr, "tokens_in": 0, "tokens_out": 0}}
    return table


def make_row(**overrides) -> dict:
    row = {
        "id": "p0@0",
        "instance_id": "p0",
        "step_index": 0,
        "model_id": "m0",
        "decision": None,
        "rank": None,
        "defer": None,
        "is_cloud": False,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 决策语义子类 → 统一轴（纯函数）
# ---------------------------------------------------------------------------

class TestDecisionSemantics:
    def test_is_defer_step(self):
        assert PA.is_defer_step(make_row(decision="defer"))
        assert PA.is_defer_step(make_row(defer=True))
        assert PA.is_defer_step(make_row(defer="human"))
        assert not PA.is_defer_step(make_row())
        assert not PA.is_defer_step(make_row(defer=None))

    def test_binary_selected_model(self):
        assert PA.binary_selected_model(make_row(decision="cloud")) == "m0"
        assert PA.binary_selected_model(make_row(is_cloud=True)) == "m0"
        assert PA.binary_selected_model(make_row(decision="device")) == "m1"

    def test_ranking_selected_model_rank1(self):
        assert PA.ranking_selected_model(["m0", "m1", "m2"]) == "m0"

    def test_ranking_selected_model_scores_fallback(self):
        assert PA.ranking_selected_model(None, {"m1": 0.9, "m2": 0.7}) == "m1"

    def test_ranking_selected_model_tiebreak_and_fallback(self):
        assert PA.ranking_selected_model(None, {"m2": 0.9, "m1": 0.9}) == "m1"  # 并列字典序
        assert PA.ranking_selected_model(None, None, fallback="m0") == "m0"
        assert PA.ranking_selected_model(None, None) is None

    def test_defer_cost_h(self):
        assert PA.defer_cost_h(make_row(decision="defer"), h_default=1.5) == 1.5
        assert PA.defer_cost_h(make_row(decision="defer", defer_cost_usd=2.0), h_default=1.5) == 2.0
        assert PA.defer_cost_h(make_row(), h_default=1.5) is None

    def test_selected_model_of(self):
        assert PA.selected_model_of(make_row(decision="defer", defer=True)) is None
        assert PA.selected_model_of(make_row(decision="cloud", is_cloud=True)) == "m0"
        assert PA.selected_model_of(make_row(decision="device")) == "m1"
        assert PA.selected_model_of(make_row(rank=["m2", "m1"])) == "m2"
        assert PA.selected_model_of(make_row(model_id="m0")) == "m0"


class TestAnswerJoin:
    def test_answer_correct_nested_quant(self):
        table = make_table({"p0": {"m1": True}})
        assert PA.answer_correct(table, "p0", "m1") is True

    def test_answer_correct_missing_is_none(self):
        table = make_table({"p0": {"m1": True}})
        assert PA.answer_correct(table, "p0", "m2") is None
        assert PA.answer_correct(table, "p1", "m1") is None
        assert PA.answer_correct(None, "p0", "m1") is None

    def test_join_answer_table_fills_unified_correct(self):
        table = make_table({
            "p0": {"m1": True, "m0": False},
            "p1": {"m1": False, "m0": True},
        })
        rows = [
            make_row(instance_id="p0", model_id="m1"),
            make_row(instance_id="p0", model_id="m0"),
            make_row(instance_id="p1", model_id="m1"),
            make_row(instance_id="p1", decision="defer", defer=True, model_id=None),
        ]
        joined = PA.join_answer_table(rows, table)
        assert [r["correct"] for r in joined] == [True, False, False, None]

    def test_join_overrides_adapter_correct(self):
        table = make_table({"p0": {"m1": True}})
        row = make_row(instance_id="p0", model_id="m1", correct=False)  # adapter 观测 False
        PA.join_answer_table([row], table)
        assert row["correct"] is True  # 统一 judge 覆盖


class TestMetrics:
    def test_routing_accuracy(self):
        rows = [
            make_row(correct=True), make_row(correct=False), make_row(correct=True),
        ]
        assert PA.routing_accuracy(rows) == pytest.approx(2 / 3)

    def test_routing_accuracy_unjudged_none(self):
        assert PA.routing_accuracy([make_row(correct=None)]) is None

    def test_defer_cost_metrics(self):
        rows = [
            make_row(decision="defer", defer=True),
            make_row(decision="defer", defer=True),
            make_row(),
        ]
        m = PA.defer_cost_metrics(rows, h_default=0.5)
        assert m["n_defer"] == 2
        assert m["defer_cost_total"] == pytest.approx(1.0)


class TestSyntheticRows:
    def test_four_keys_and_row_counts(self):
        prefixes = ["mtrag_p0_step_0", "mtrag_p1_step_0", "qmsum_p0_step_0"]
        rows_by_key = PA.synthetic_perstep_rows(prefixes, seed=0)
        assert set(rows_by_key) == set(PA.PERSTEP_KEYS)
        for key in PA.PERSTEP_KEYS:
            assert len(rows_by_key[key]) == len(prefixes)

    def test_decision_semantics_present(self):
        rows_by_key = PA.synthetic_perstep_rows(["mtrag_p0_step_0"], seed=0)
        assert rows_by_key["agentrouter"][0]["rank"]  # ranking
        assert rows_by_key["agentrouter"][0]["decision"] == "rank"
        assert rows_by_key["hera"][0]["decision"] in ("device", "cloud")
        assert rows_by_key["babr"][0]["decision"] in ("commit", "continue", "defer")
        # 每个非 cloud/defer 行 model_id 合法（^m[0-9]+$）。
        for key in PA.PERSTEP_KEYS:
            row = rows_by_key[key][0]
            if row["model_id"] is not None:
                assert row["model_id"].startswith("m")


# ---------------------------------------------------------------------------
# driver 端到端
# ---------------------------------------------------------------------------

class TestAlignPerstep:
    def test_structure_with_all_none_correct(self):
        table = make_table({
            f"qmsum_p{i}_step_0": {"m1": None, "m2": None, "m0": None} for i in range(4)
        })
        prefix_ids = list(table.keys())
        rows_by_key = PA.synthetic_perstep_rows(prefix_ids, seed=0)
        result = PA.align_perstep(rows_by_key, answer_table=table)

        assert "routeability" in result
        assert result["routeability"]["routeability"]["verdict"] == "not-routeable"
        perstep = result["perstep"]
        assert len(perstep["algorithms"]) == 4
        for alg in perstep["algorithms"]:
            assert alg["quality"]["routing_accuracy"] is None  # correct 全 None → 缺失
            assert alg["quality"]["n_judged"] == 0
            assert "defer" in alg["cost"]
        assert any("未判定" in n for n in result["notes"])

    def test_filled_correct_produces_routing_accuracy(self):
        table = make_table({
            f"qmsum_p{i}_step_0": {"m1": True, "m2": True, "m0": True} for i in range(4)
        })
        prefix_ids = list(table.keys())
        rows_by_key = PA.synthetic_perstep_rows(prefix_ids, seed=0)
        result = PA.align_perstep(rows_by_key, answer_table=table)
        for alg in result["perstep"]["algorithms"]:
            if alg["key"] == "babr":
                # defer 步 correct=None 不进分母，但 commit/continue 全 True → 1.0（若有已判定步）
                continue
            assert alg["quality"]["routing_accuracy"] == pytest.approx(1.0)

    def test_render_markdown_contains_gate_and_table(self):
        table = make_table({f"qmsum_p{i}_step_0": {"m1": None, "m2": None, "m0": None} for i in range(3)})
        rows_by_key = PA.synthetic_perstep_rows(list(table.keys()), seed=0)
        result = PA.align_perstep(rows_by_key, answer_table=table)
        md = PA._render_markdown(result)
        assert "routeability 门禁" in md
        assert "per-step 组一张表" in md
        assert "帕累托" in md
