#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T1 answer_table 质量矩阵单元测试。

覆盖：类型契约 / 候选清单 / workload 加载（结构对齐）/ 统一 judge（确定性 + LLM-judge）
/ 防泄漏切分 / 离线构建。fixture 见 tests/fixtures/answer_table_workload.jsonl（合成、
schema 对齐 TwinRouterBench question_bank.jsonl；真实 338 prefix 全量接入在
``python -m answertable.workload`` 下载后按 SHA-256 校验）。
"""
from __future__ import annotations

import json
import pathlib

import pytest

from answertable.candidates import load_candidates, load_quants, model_ids, quant_ids
from answertable.judge import (
    JudgeVerdict,
    arithmetic_match,
    exact_match,
    judge_correct,
    judge_open_ended,
)
from answertable.split import default_binding_key, split_by_dataset_then_prompt
from answertable.types import AnswerEntry, CandidateSpec, new_answer_table
from answertable.workload import (
    EXPECTED_COUNTS,
    WORKLOADS,
    get_messages,
    iter_question_bank,
    load_workload,
    prefix_id,
)
from answertable.build import build_answer_table, build_meta

FIXTURE = pathlib.Path(__file__).resolve().parent / "fixtures" / "answer_table_workload.jsonl"


@pytest.fixture()
def data_dir(tmp_path):
    """把合成 fixture 放到 workload 加载器期望的缓存目录布局。"""
    d = tmp_path / "twinrouterbench"
    d.mkdir(parents=True)
    (d / "question_bank.jsonl").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return tmp_path


def _fixture_records():
    return [json.loads(l) for l in FIXTURE.read_text(encoding="utf-8").splitlines() if l.strip()]


# ------------------------------ 类型契约 ------------------------------

def test_answer_entry_defaults_and_validation():
    e = AnswerEntry()
    assert e.correct is None and e.tokens_in == 0 and e.tokens_out == 0
    assert e.to_dict() == {"correct": None, "tokens_in": 0, "tokens_out": 0}
    with pytest.raises(ValueError):
        AnswerEntry(tokens_in=-1)
    with pytest.raises(ValueError):
        AnswerEntry(tokens_out=-1)


def test_answer_entry_roundtrip():
    e = AnswerEntry(correct=True, tokens_in=12, tokens_out=34)
    assert AnswerEntry.from_dict(e.to_dict()) == e


def test_candidate_column_key_and_quant_dim():
    cs = load_candidates()
    # 3 列：m1/m2/m0 × fp16（量化维存在，即使当前都是 fp16）。
    assert {c.column_key for c in cs} == {"m1@fp16", "m2@fp16", "m0@fp16"}
    assert model_ids(cs) == ("m1", "m2", "m0")
    assert quant_ids(cs) == ("fp16",)
    assert {q.quant_id for q in load_quants()} == {"fp16", "int8", "int4"}


def test_new_answer_table_empty():
    assert new_answer_table() == {}


# ------------------------------ workload 加载 ------------------------------

def test_workload_filters_mtrag_qmsum(data_dir):
    recs = load_workload(data_dir)
    benches = {r["benchmark"] for r in recs}
    assert benches == {"mtrag", "qmsum"}
    assert len(recs) == 6  # 3 mtrag + 3 qmsum，swebench 被过滤
    # 每条都有稳定 id + messages 前缀
    for r in recs:
        assert prefix_id(r)
        assert isinstance(get_messages(r), list)


def test_iter_question_bank_by_benchmark(data_dir):
    mt = list(iter_question_bank(benchmark="mtrag", data_dir=data_dir))
    assert len(mt) == 3
    with pytest.raises(ValueError):
        list(iter_question_bank(benchmark="swebench", data_dir=data_dir))


def test_workload_expected_counts_constant():
    assert EXPECTED_COUNTS == {"mtrag": 193, "qmsum": 145}
    assert sum(EXPECTED_COUNTS.values()) == 338
    assert WORKLOADS == ("mtrag", "qmsum")


# ------------------------------ 统一 judge ------------------------------

def test_exact_match_normalization():
    assert exact_match("The answer is 42.", "  the answer is 42  ")
    assert exact_match("42", " 42 ")
    assert not exact_match("42", "43")
    assert not exact_match(None, "x") and not exact_match("x", None)


def test_arithmetic_match():
    assert arithmetic_match("42", "The result is 42") is True
    assert arithmetic_match("42.0", "42") is True
    assert arithmetic_match("0.5", "50%") is True
    assert arithmetic_match("42", "43") is False
    # 无数值可抽 → 不猜
    assert arithmetic_match("no number", "also none") is None
    assert arithmetic_match(None, "42") is None


def test_judge_correct_dispatch_deterministic():
    rec = {"benchmark": "qmsum", "messages": [{"role": "user", "content": "q"}]}
    # 确定性 scorer 直接分派
    assert judge_correct(rec, "42", reference="42", method="exact_match").correct is True
    assert judge_correct(rec, "43", reference="42", method="exact_match").correct is False
    assert judge_correct(rec, "42", reference="42", method="arithmetic").correct is True


def test_judge_correct_open_ended_without_client():
    rec = {"benchmark": "mtrag", "messages": [{"role": "user", "content": "q"}]}
    v = judge_correct(rec, "answer")
    # 开放域默认走 LLM-judge，无 client 时不猜
    assert v.correct is None
    assert "client" in v.reason


class _FakeJudgeClient:
    """返回固定结构化 JSON 的 fake judge client。"""

    def __init__(self, passed: bool):
        self._passed = passed

    def complete(self, model_id, messages):
        raw = json.dumps({
            "passed": self._passed,
            "faithfulness": self._passed,
            "appropriateness": self._passed,
            "completeness": self._passed,
            "evidence_conflict": False,
            "uncertain": False,
            "reason": "ok",
        })

        class _R:
            status = "ok"
            raw_output = raw
            error = ""

        return _R()


def test_judge_open_ended_with_client():
    rec = {"benchmark": "qmsum", "messages": [{"role": "user", "content": "transcript..."}]}
    v = judge_open_ended(rec, "answer", client=_FakeJudgeClient(True))
    assert v.correct is True
    assert v.method == "qmsum_open_ended_judge"
    assert v.evidence["faithfulness"] is True


def test_judge_open_ended_rejects_malformed_json():
    class _Bad:
        status = "ok"
        raw_output = "not json"
        error = ""

        def complete(self, model_id, messages):
            return self

    rec = {"benchmark": "qmsum", "messages": []}
    v = judge_open_ended(rec, "answer", client=_Bad())
    assert v.correct is None
    assert "JSON" in v.reason


# ------------------------------ 防泄漏切分 ------------------------------

def test_binding_key_binds_conversation_and_meeting():
    assert default_binding_key({"benchmark": "mtrag", "instance_id": "convA_turn_1"}) == "convA"
    assert default_binding_key({"benchmark": "mtrag", "instance_id": "convA_turn_2"}) == "convA"
    assert default_binding_key({"benchmark": "qmsum", "instance_id": "IS1003b_gen_0"}) == "IS1003b"
    assert default_binding_key({"benchmark": "qmsum", "instance_id": "IS1003b_spec_3"}) == "IS1003b"


def test_split_binds_same_context(data_dir):
    recs = load_workload(data_dir)
    split = split_by_dataset_then_prompt(recs, seed=0, train_frac=0.8)
    assert len(split.train) + len(split.test) == 6
    m = split.split_of()
    # 同一 conversation/meeting 的多条 prefix 必须同 split（防泄漏）。
    assert m["mtrag_convA_turn_1_step_1"] == m["mtrag_convA_turn_2_step_1"]
    assert m["qmsum_IS1003b_gen_0_step_1"] == m["qmsum_IS1003b_spec_3_step_1"]
    # 全部覆盖且无重复
    all_ids = list(split.train) + list(split.test)
    assert sorted(all_ids) == sorted({prefix_id(r) for r in recs})


def test_split_deterministic(data_dir):
    recs = load_workload(data_dir)
    a = split_by_dataset_then_prompt(recs, seed=0, train_frac=0.8)
    b = split_by_dataset_then_prompt(recs, seed=0, train_frac=0.8)
    assert a == b
    # train/test 互斥且覆盖全部 prefix
    assert set(a.train).isdisjoint(a.test)
    assert sorted(list(a.train) + list(a.test)) == sorted(prefix_id(r) for r in recs)


def test_split_train_frac_bounds(data_dir):
    recs = load_workload(data_dir)
    with pytest.raises(ValueError):
        split_by_dataset_then_prompt(recs, train_frac=1.5)
    all_test = split_by_dataset_then_prompt(recs, train_frac=0.0)
    assert all_test.train == () and len(all_test.test) == 6


# ------------------------------ 离线构建 ------------------------------

def test_build_answer_table_structure(data_dir):
    recs = load_workload(data_dir)
    cs = load_candidates()
    table = build_answer_table(recs, cs)
    assert set(table) == {prefix_id(r) for r in recs}
    for pid, mcols in table.items():
        assert set(mcols) == {"m1", "m2", "m0"}
        for qcols in mcols.values():
            assert set(qcols) == {"fp16"}
            e = qcols["fp16"]
            assert e.correct is None and e.tokens_in == 0 and e.tokens_out == 0


def test_build_answer_table_fills_runs_and_verdicts(data_dir):
    recs = load_workload(data_dir)
    cs = load_candidates()
    pid = prefix_id(recs[0])
    runs = {(pid, "m1", "fp16"): {"tokens_in": 7, "tokens_out": 8}}
    verdicts = {(pid, "m1", "fp16"): {"correct": True, "method": "exact_match"}}
    table = build_answer_table(recs, cs, runs=runs, verdicts=verdicts)
    e = table[pid]["m1"]["fp16"]
    assert e.correct is True and e.tokens_in == 7 and e.tokens_out == 8
    # 未提供的单元仍是占位，不猜
    assert table[pid]["m0"]["fp16"].correct is None


def test_build_meta_records_license_and_split(data_dir):
    recs = load_workload(data_dir)
    cs = load_candidates()
    split = split_by_dataset_then_prompt(recs, seed=0, train_frac=0.8)
    meta = build_meta(recs, cs, split)
    assert meta["schema"] == "answer_table.v1"
    assert meta["workload"]["total_prefix"] == 6
    assert meta["license"]["qmsum"] == "MIT（Yale-LILY/QMSum）"
    assert meta["license"]["mtrag"] == "Apache-2.0（IBM/mt-rag-benchmark）"
    assert meta["license"]["twinrouterbench"].startswith("Apache-2.0")
    assert len(meta["split"]["train"]) + len(meta["split"]["test"]) == 6
    assert meta["judge"]["methods"] == ["exact_match", "arithmetic", "open_ended"]
