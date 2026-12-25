"""per-query 组结构级对齐（T12）：abstain 折算纯函数 + join + 合成替身 + driver 端到端。

运行方式（仓库根目录）：
    pytest tests/test_perquery_align.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import perquery_align as PA  # noqa: E402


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
        "is_cloud": False,
        "abstained": False,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 决策语义子类 → 统一轴（纯函数）
# ---------------------------------------------------------------------------

class TestDecisionSemantics:
    def test_is_abstain_step(self):
        assert PA.is_abstain_step(make_row(decision="abstain"))
        assert PA.is_abstain_step(make_row(abstained=True))
        assert not PA.is_abstain_step(make_row(decision="local"))
        assert not PA.is_abstain_step(make_row())

    def test_selected_model_abstain_is_none(self):
        # abstain 折算：拒答无矩阵判定 → None（不进质量分母）。
        assert PA.selected_model_of(make_row(decision="abstain", model_id="m1")) is None

    def test_selected_model_cloud_folds_to_strong(self):
        assert PA.selected_model_of(make_row(decision="cloud", is_cloud=True, model_id=None)) == "m0"

    def test_selected_model_pick_one_is_model_id(self):
        assert PA.selected_model_of(make_row(model_id="m1")) == "m1"
        assert PA.selected_model_of(make_row(model_id="m2")) == "m2"

    def test_refusal_metrics(self):
        rows = [
            make_row(decision="local"),
            make_row(decision="abstain"),
            make_row(decision="cloud", is_cloud=True),
        ]
        assert PA.refusal_metrics(rows)["n_abstain"] == 1
        assert PA.refusal_metrics(rows)["refusal_rate"] == pytest.approx(1 / 3)


class TestAnswerJoin:
    def test_answer_correct_nested_quant(self):
        table = make_table({"p0": {"m1": True}})
        assert PA.answer_correct(table, "p0", "m1") is True

    def test_answer_correct_missing_is_none(self):
        table = make_table({"p0": {"m1": True}})
        assert PA.answer_correct(table, "p0", "m2") is None
        assert PA.answer_correct(table, "p1", "m1") is None
        assert PA.answer_correct(None, "p0", "m1") is None

    def test_join_fills_unified_correct_and_leaves_abstain_none(self):
        table = make_table({"p0": {"m1": True, "m0": True}})
        rows = [
            make_row(instance_id="p0", model_id="m1", decision="local"),
            make_row(instance_id="p0", model_id="m1", decision="abstain", abstained=True),
            make_row(instance_id="p0", model_id=None, decision="cloud", is_cloud=True),
        ]
        PA.join_answer_table(rows, table)
        assert rows[0]["correct"] is True   # local → m1 的 correct
        assert rows[1]["correct"] is None   # abstain → 无判定（折算）
        assert rows[2]["correct"] is True   # cloud → m0 的 correct


class TestSyntheticRows:
    def test_four_algorithms_and_deterministic(self):
        pids = [f"mtrag_p{i}_step_0" for i in range(10)]
        rows_by_key = PA.synthetic_perquery_rows(pids, seed=0)
        assert set(rows_by_key.keys()) == set(PA.PERQUERY_KEYS)
        assert all(len(rows) == 10 for rows in rows_by_key.values())
        again = PA.synthetic_perquery_rows(pids, seed=0)
        assert again == rows_by_key  # 确定性

    def test_cloud_rows_have_null_endpoint(self):
        rows_by_key = PA.synthetic_perquery_rows([f"qmsum_p{i}_step_0" for i in range(50)], seed=0)
        cloud_rows = [r for r in rows_by_key["consroute"] if r["is_cloud"]]
        assert cloud_rows, "consroute 合成应有 cloud tier"
        assert all(r["device_id"] is None and r["model_id"] is None for r in cloud_rows)

    def test_self_ref_has_abstain_rows(self):
        rows_by_key = PA.synthetic_perquery_rows([f"mtrag_p{i}_step_0" for i in range(50)], seed=0)
        abstain = [r for r in rows_by_key["self-ref"] if PA.is_abstain_step(r)]
        assert abstain, "self-ref 合成应有 abstain 态"
        assert all(r["abstained"] is True and r["correct"] is None for r in abstain)


class TestAlignEndToEnd:
    def _result(self, pids):
        table = make_table({pid: {"m0": True, "m1": True, "m2": True} for pid in pids})
        rows_by_key = PA.synthetic_perquery_rows(pids, seed=0)
        return PA.align_perquery(rows_by_key, answer_table=table)

    def test_align_returns_four_algorithms_with_routing_accuracy(self):
        pids = [f"qmsum_p{i}_step_0" for i in range(6)]
        result = self._result(pids)
        algs = result["per-query"]["algorithms"]
        assert len(algs) == 4
        for alg in algs:
            # 全 correct=True → 每个非 abstain 步选中模型的正确率 = 1.0。
            assert alg["quality"]["routing_accuracy"] == pytest.approx(1.0)
        assert "routeability" in result

    def test_self_ref_refusal_is_reported(self):
        pids = [f"mtrag_p{i}_step_0" for i in range(30)]
        result = self._result(pids)
        self_ref = next(a for a in result["per-query"]["algorithms"] if a["key"] == "self-ref")
        assert self_ref["quality"]["refusal"]["n_abstain"] >= 1

    def test_render_markdown_contains_gate_and_table(self):
        pids = [f"qmsum_p{i}_step_0" for i in range(3)]
        result = self._result(pids)
        md = PA._render_markdown(result)
        assert "routeability 门禁" in md
        assert "per-query 组一张表" in md
        assert "帕累托" in md
