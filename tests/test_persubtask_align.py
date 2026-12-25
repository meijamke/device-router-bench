"""per-subtask 组结构级对齐（T12）：learned vs harness 分开描述 + join + driver 端到端。

运行方式（仓库根目录）：
    pytest tests/test_persubtask_align.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import persubtask_align as PA  # noqa: E402


def make_table(correct_map: dict) -> dict:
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
    }
    row.update(overrides)
    return row


class TestDecisionSemantics:
    def test_selected_model_cloud_folds_to_strong(self):
        assert PA.selected_model_of(make_row(is_cloud=True, model_id=None)) == "m0"

    def test_selected_model_pick_one_is_model_id(self):
        assert PA.selected_model_of(make_row(model_id="m1")) == "m1"
        assert PA.selected_model_of(make_row(model_id="m0")) == "m0"


class TestSyntheticRows:
    def test_two_algorithms_and_deterministic(self):
        pids = [f"mtrag_p{i}_step_0" for i in range(10)]
        rows_by_key = PA.synthetic_persubtask_rows(pids, seed=0)
        assert set(rows_by_key.keys()) == set(PA.PERSUBTASK_KEYS)
        assert all(len(rows) == 10 for rows in rows_by_key.values())
        assert PA.synthetic_persubtask_rows(pids, seed=0) == rows_by_key

    def test_delegent_frontier_is_cloud(self):
        rows_by_key = PA.synthetic_persubtask_rows([f"qmsum_p{i}_step_0" for i in range(50)], seed=0)
        frontier = [r for r in rows_by_key["delegent"] if r["is_cloud"]]
        assert frontier, "delegent 合成应有 frontier（cloud）委派"
        assert all(r["device_id"] is None and r["model_id"] is None for r in frontier)


class TestAlignEndToEnd:
    def _result(self, pids):
        table = make_table({pid: {"m0": True, "m1": True, "m2": True} for pid in pids})
        rows_by_key = PA.synthetic_persubtask_rows(pids, seed=0)
        return PA.align_persubtask(rows_by_key, answer_table=table)

    def test_align_returns_two_algorithms_with_kind_separation(self):
        pids = [f"qmsum_p{i}_step_0" for i in range(6)]
        result = self._result(pids)
        algs = result["per-subtask"]["algorithms"]
        assert len(algs) == 2
        by_key = {a["key"]: a for a in algs}
        assert by_key["rsi-router"]["kind"] == PA.KIND_LEARNED
        assert by_key["delegent"]["kind"] == PA.KIND_HARNESS
        for alg in algs:
            assert alg["quality"]["routing_accuracy"] == pytest.approx(1.0)

    def test_render_markdown_contains_gate_and_separation(self):
        pids = [f"mtrag_p{i}_step_0" for i in range(3)]
        result = self._result(pids)
        md = PA._render_markdown(result)
        assert "routeability 门禁" in md
        assert "learned vs harness 分开描述" in md
        assert "帕累托" in md
