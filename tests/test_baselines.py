"""无学习 baseline 集（SBS/Random/always-cloud/always-edge/Oracle）+ 报告顺序。

运行方式（仓库根目录）：
    pytest tests/test_baselines.py
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import baselines as B  # noqa: E402
import routeability as R  # noqa: E402

# m0 acc=2/3、m1 acc=1/3；oracle=1.0。
TABLE_A = {
    "p0": {"m0": True, "m1": False},
    "p1": {"m0": True, "m1": False},
    "p2": {"m0": False, "m1": True},
}


def _evals():
    return R.to_evals(TABLE_A)


# ---- baseline 集固化 ---------------------------------------------------------

def test_baseline_set_frozen():
    assert B.BASELINE_SET == ("SBS", "Random", "always-cloud", "always-edge", "Oracle")
    assert len(set(B.BASELINE_SET)) == 5  # 五个缺一不可、无重复


# ---- 各 baseline 正确率 -------------------------------------------------------

def test_single_best_random_oracle():
    evals = _evals()
    assert B.sbs_column(evals) == "m0"
    assert B.single_best_acc(evals) == pytest.approx(2 / 3)
    assert B.random_acc(evals) == pytest.approx((2 / 3 + 1 / 3) / 2)
    assert B.oracle_acc(evals) == pytest.approx(1.0)


def test_always_cloud_edge_explicit():
    evals = _evals()
    assert B.always_cloud_acc(evals, cloud="m0") == pytest.approx(2 / 3)
    assert B.always_edge_acc(evals, edge="m1") == pytest.approx(1 / 3)


def test_cloud_edge_model_from_config():
    # models.json capability：m0=3、m1=1、m2=2、m3=3 → cloud=m0（并列取最小）、edge=m1。
    assert B.cloud_model() == "m0"
    assert B.edge_model() == "m1"


def test_always_cloud_edge_default_from_capability():
    evals = _evals()
    assert B.always_cloud_acc(evals) == pytest.approx(2 / 3)  # 默认 cloud=m0
    assert B.always_edge_acc(evals) == pytest.approx(1 / 3)   # 默认 edge=m1


def test_always_column_acc_not_in_pool_returns_none():
    evals = _evals()
    # 指定列不在 answer_table 池里 → 如实「不可评估」，不猜成 0。
    assert B.always_cloud_acc(evals, cloud="m9") is None


def test_always_column_acc_present_but_all_none_counts_zero():
    # 列在池里但 correct 全 None（未判定）→ 从未观测到正确 → 0。
    evals = R.to_evals({"p0": {"m0": None}, "p1": {"m0": None}})
    assert B.always_cloud_acc(evals, cloud="m0") == pytest.approx(0.0)


# ---- baseline_accs / evaluate（报告顺序）--------------------------------------

def test_baseline_accs_order_and_keys():
    accs = B.baseline_accs(_evals())
    assert list(accs.keys()) == list(B.BASELINE_SET)


def test_evaluate_reports_gate_first_then_baselines():
    result = B.evaluate(TABLE_A, headroom_threshold=0.05)
    # 顺序固定：先 routeability 门禁，再 baselines。
    assert list(result.keys()) == ["routeability", "baselines"]
    assert result["routeability"]["verdict"] == "routeable"
    assert result["routeability"]["headroom"] == pytest.approx(round(1 / 3, 6))
    # MARC：margin=0 → deploy == routeable。
    assert result["routeability"]["deploy"] is True

    b = result["baselines"]
    assert list(b.keys()) == list(B.BASELINE_SET)
    assert b["SBS"]["acc"] == pytest.approx(round(2 / 3, 6))
    assert b["SBS"]["gain_vs_sbs"] == pytest.approx(0.0)
    assert b["Random"]["acc"] == pytest.approx(round(0.5, 6))
    # Oracle 的 gain = headroom（路由能拿到的最大增益）。
    assert b["Oracle"]["acc"] == pytest.approx(1.0)
    assert b["Oracle"]["gain_vs_sbs"] == pytest.approx(round(1 / 3, 6))


def test_evaluate_not_routeable_still_reports_baselines():
    # 即使 not-routeable，也照常给 baseline 集（门禁只是「停在此处不横比」，对照仍可算）。
    table = {"p0": {"m0": True, "m1": True}, "p1": {"m0": False, "m1": False}}
    result = B.evaluate(table, headroom_threshold=0.05)
    assert result["routeability"]["verdict"] == "not-routeable"
    assert set(result["baselines"]) == set(B.BASELINE_SET)


def test_evaluate_marc_margin_gates_deploy():
    # headroom=1/3≈0.333：threshold 0.05 + margin 0.40 → routeable 但不部署。
    result = B.evaluate(TABLE_A, headroom_threshold=0.05, margin=0.40)
    assert result["routeability"]["verdict"] == "routeable"
    assert result["routeability"]["deploy"] is False
    # margin=0 → 部署。
    assert B.evaluate(TABLE_A, headroom_threshold=0.05, margin=0.0)["routeability"]["deploy"] is True


# ---- CLI ----------------------------------------------------------------------

def test_main_cli_reports_gate_first(tmp_path, capsys, monkeypatch):
    at = tmp_path / "answer_table.json"
    at.write_text(json.dumps(TABLE_A), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["baselines.py", "--answer-table", str(at)])
    B.main()
    out = json.loads(capsys.readouterr().out)
    assert list(out.keys()) == ["routeability", "baselines"]
    assert out["routeability"]["verdict"] == "routeable"
