"""routeability 门禁：to_evals 归一 / audit（headroom + 判决）/ should_deploy（MARC）。

运行方式（仓库根目录）：
    pytest tests/test_routeability.py
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import routeability as R  # noqa: E402

# m0 acc=2/3、m1 acc=1/3；oracle=1.0 → headroom=1/3。
TABLE_A = {
    "p0": {"m0": True, "m1": False},
    "p1": {"m0": True, "m1": False},
    "p2": {"m0": False, "m1": True},
}

# 两模型完全一致 → headroom=0。
TABLE_B = {
    "p0": {"m0": True, "m1": True},
    "p1": {"m0": False, "m1": False},
}

# headroom 精确 = 0.25（0.75 − 0.50），用于阈值边界断言。
TABLE_HEAD = {
    "p0": {"m0": True, "m1": False},
    "p1": {"m0": True, "m1": False},
    "p2": {"m0": False, "m1": True},
    "p3": {"m0": False, "m1": False},
}


# ---- to_evals（answer_table 归一）--------------------------------------------

def test_to_evals_bare_bool():
    evals = R.to_evals(TABLE_A)
    assert len(evals) == 3
    assert evals[0] == {"m0": 1, "m1": 0}
    assert evals[2] == {"m0": 0, "m1": 1}


def test_to_evals_cell_dict():
    table = {"p0": {"m0": {"correct": True, "tokens": 10}, "m1": {"correct": False}}}
    assert R.to_evals(table) == [{"m0": 1, "m1": 0}]


def test_to_evals_quant_flatten():
    table = {
        "p0": {"m0": {"int8": {"correct": True}, "fp16": {"correct": False}}},
        "p1": {"m0": {"int8": {"correct": False}, "fp16": {"correct": True}}},
    }
    evals = R.to_evals(table)
    assert evals[0] == {"m0@int8": 1, "m0@fp16": 0}
    assert evals[1] == {"m0@int8": 0, "m0@fp16": 1}


def test_to_evals_none_not_correct():
    table = {"p0": {"m0": True, "m1": None}}
    assert R.to_evals(table) == [{"m0": 1, "m1": 0}]


# ---- audit（headroom + 判决）-------------------------------------------------

def test_audit_headroom_and_routeable():
    r = R.audit(R.to_evals(TABLE_A), headroom_threshold=0.05)
    assert r.n_prefixes == 3
    assert r.columns == ["m0", "m1"]
    assert r.single_best_column == "m0"
    assert r.single_best_acc == pytest.approx(2 / 3)
    assert r.oracle_acc == pytest.approx(1.0)
    assert r.beta == pytest.approx(0.0)
    assert r.headroom == pytest.approx(1 / 3)
    assert r.verdict == "routeable"


def test_audit_no_headroom_not_routeable():
    r = R.audit(R.to_evals(TABLE_B), headroom_threshold=0.05)
    assert r.single_best_acc == pytest.approx(0.5)
    assert r.oracle_acc == pytest.approx(0.5)
    assert r.headroom == pytest.approx(0.0)
    assert r.verdict == "not-routeable"


def test_audit_threshold_boundary():
    # headroom 精确 = 0.25：==阈值 判 routeable（≥），略高于阈值 判 not-routeable。
    assert R.audit(R.to_evals(TABLE_HEAD), 0.25).verdict == "routeable"
    assert R.audit(R.to_evals(TABLE_HEAD), 0.25 + 1e-6).verdict == "not-routeable"


def test_audit_single_best_tie_breaks_lexicographic():
    # 两列正确率相同 → single_best 取字典序最小列（确定性）。
    r = R.audit(R.to_evals(TABLE_B))
    assert r.single_best_column == "m0"


def test_audit_answer_table_wrapper():
    r = R.audit_answer_table(TABLE_A, 0.05)
    assert r.verdict == "routeable"
    assert r.headroom == pytest.approx(1 / 3)


def test_audit_empty_raises():
    with pytest.raises(ValueError):
        R.audit([])
    with pytest.raises(ValueError):
        R.audit([{}])  # 有 prefix 但无任何列


# ---- should_deploy（MARC margin）---------------------------------------------

def test_should_deploy_margin():
    assert R.should_deploy(0.10, 0.05, 0.0) is True
    assert R.should_deploy(0.10, 0.05, 0.06) is False
    assert R.should_deploy(0.11, 0.05, 0.06) is True  # 恰好 ≥ threshold+margin


# ---- report_dict（序列化）----------------------------------------------------

def test_report_dict_serializes():
    d = R.report_dict(TABLE_A, 0.05)
    assert d["verdict"] == "routeable"
    assert {"n_prefixes", "columns", "single_best_column", "single_best_acc",
            "oracle_acc", "beta", "headroom", "verdict"} <= set(d)


# ---- load_answer_table / select_split（离线文件 {meta, table}）------------------

def test_load_answer_table_wrapped(tmp_path):
    f = tmp_path / "at.json"
    f.write_text(json.dumps({"meta": {"split": {"test": ["p2"]}}, "table": {"p2": {"m0": True}}}),
                 encoding="utf-8")
    table, meta = R.load_answer_table(f)
    assert table == {"p2": {"m0": True}}
    assert meta == {"split": {"test": ["p2"]}}


def test_load_answer_table_bare(tmp_path):
    f = tmp_path / "at.json"
    f.write_text(json.dumps({"p0": {"m0": True}}), encoding="utf-8")
    table, meta = R.load_answer_table(f)
    assert table == {"p0": {"m0": True}}
    assert meta is None


def test_select_split_filters_test():
    table = {"p0": {"m0": True}, "p1": {"m1": False}, "p2": {"m2": True}}
    meta = {"split": {"test": ["p2"], "train": ["p0", "p1"]}}
    assert R.select_split(table, meta, "test") == {"p2": {"m2": True}}
    assert R.select_split(table, meta, "train") == {"p0": {"m0": True}, "p1": {"m1": False}}
    assert R.select_split(table, meta, "all") == table


def test_select_split_no_meta_or_missing_split_returns_all():
    table = {"p0": {"m0": True}}
    assert R.select_split(table, None, "test") == table
    assert R.select_split(table, {"split": {}}, "test") == table
