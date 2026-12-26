"""routeability_audit：切片 / bootstrap CI / 阈值敏感性 / 汇总渲染。

运行方式（仓库根目录）：
    pytest tests/test_routeability_audit.py
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import routeability as R  # noqa: E402
import routeability_audit as A  # noqa: E402

ANSWER_TABLE = ROOT / "data" / "answertable" / "answer_table.json"

# ---- 切片 ------------------------------------------------------------------

# 裸标签 + 三档：m0 强（几乎全对）、m1 弱、m2 中；headroom 全由「m0 错、他人对」贡献。
TABLE = {
    "mtrag_a": {"m0": {"fp16": {"correct": True}}, "m1": {"fp16": {"correct": False}},
                "m2": {"fp16": {"correct": True}}},
    "mtrag_b": {"m0": {"fp16": {"correct": True}}, "m1": {"fp16": {"correct": True}},
                "m2": {"fp16": {"correct": False}}},
    "mtrag_c": {"m0": {"fp16": {"correct": False}}, "m1": {"fp16": {"correct": True}},
                "m2": {"fp16": {"correct": True}}},
    "mtrag_d": {"m0": {"fp16": {"correct": False}}, "m1": {"fp16": {"correct": False}},
                "m2": {"fp16": {"correct": False}}},
    "qmsum_e": {"m0": {"fp16": {"correct": True}}, "m1": {"fp16": {"correct": False}},
                "m2": {"fp16": {"correct": False}}},
    "qmsum_f": {"m0": {"fp16": {"correct": False}}, "m1": {"fp16": {"correct": True}},
                "m2": {"fp16": {"correct": False}}},
}


def test_slice_by_dataset():
    mtrag = A.slice_by_dataset(TABLE, "mtrag")
    qmsum = A.slice_by_dataset(TABLE, "qmsum")
    assert len(mtrag) == 4 and len(qmsum) == 2
    assert all(p.startswith("mtrag_") for p in mtrag)


def test_slice_by_pool():
    sub = A.slice_by_pool(TABLE, ("m0", "m1"))
    assert set(sub) == set(TABLE)
    assert set(sub["mtrag_a"]) == {"m0", "m1"}


def test_slice_by_split():
    meta = {"split": {"test": ["mtrag_c", "qmsum_f"], "train": list(TABLE)[:4]}}
    assert set(A.slice_by_split(TABLE, meta, "test")) == {"mtrag_c", "qmsum_f"}
    assert A.slice_by_split(TABLE, meta, "all") == TABLE


# ---- 点估计 / bootstrap / 敏感性 ----------------------------------------------

def test_headroom_point_matches_routeability():
    evals = R.to_evals(TABLE)
    gate = R.audit(evals)
    point = A.headroom_point(evals)
    assert point["headroom"] == pytest.approx(gate.headroom)
    assert point["single_best_acc"] == pytest.approx(gate.single_best_acc)
    assert point["oracle_acc"] == pytest.approx(gate.oracle_acc)
    assert point["beta"] == pytest.approx(gate.beta)
    # ceiling = 1 - SBS
    assert point["headroom_ceiling"] == pytest.approx(1 - gate.single_best_acc)


def test_bootstrap_deterministic_and_ci_contains_point():
    evals = R.to_evals(TABLE)
    b1 = A.bootstrap_headrooms(evals, n_boot=200, seed=7)
    b2 = A.bootstrap_headrooms(evals, n_boot=200, seed=7)
    assert b1 == b2
    lo, hi = A.percentile_ci(b1)
    point = A.headroom_point(evals)["headroom"]
    assert lo <= point <= hi


def test_threshold_sensitivity_boundary():
    boot = [0.0, 0.04, 0.05, 0.06]
    sens = A.threshold_sensitivity(0.05, boot)
    assert sens["0.05"]["verdict"] == "routeable"  # >= 阈值
    assert sens["0.06"]["verdict"] == "not-routeable"
    assert sens["0.05"]["p_headroom_ge_threshold"] == pytest.approx(0.5)  # 0.05、0.06 两个 >=


# ---- 汇总 / 渲染 -------------------------------------------------------------

def test_run_structure():
    report = A.run(ANSWER_TABLE, n_boot=100, seed=42)
    assert set(report) == {"meta", "split", "dataset", "model_pool"}
    assert [s["label"] for s in report["split"]] == ["train", "test", "all"]
    assert {s["label"] for s in report["dataset"]} == {"mtrag", "qmsum"}
    assert report["model_pool"][-1]["pool"] == ["m0", "m1", "m2"]


def test_run_reproduces_lead_numbers():
    # 复现 issue #64 lead 粗算的 5 个 headroom（数据不变则恒等）。
    report = A.run(ANSWER_TABLE, n_boot=100, seed=42)
    by_split = {s["label"]: s for s in report["split"]}
    by_ds = {s["label"]: s for s in report["dataset"]}
    assert by_split["test"]["headroom"] == pytest.approx(0.042254, abs=1e-6)
    assert by_split["train"]["headroom"] == pytest.approx(0.029963, abs=1e-6)
    assert by_split["all"]["headroom"] == pytest.approx(0.032544, abs=1e-6)
    assert by_ds["mtrag"]["headroom"] == pytest.approx(0.005181, abs=1e-6)
    assert by_ds["qmsum"]["headroom"] == pytest.approx(0.068966, abs=1e-6)


def test_run_full_pool_equals_test_split():
    report = A.run(ANSWER_TABLE, n_boot=100, seed=42)
    test = next(s for s in report["split"] if s["label"] == "test")
    full = next(p for p in report["model_pool"] if p["pool"] == ["m0", "m1", "m2"])
    assert full["headroom"] == pytest.approx(test["headroom"], abs=1e-12)


def test_render_md_contains_key_sections():
    report = A.run(ANSWER_TABLE, n_boot=100, seed=42)
    md = A.render_md(report)
    for needle in ("## 1. 复现 T8 门禁 + 三轴切片", "## 2. 阈值敏感性", "## 3. 结论",
                   "qmsum", "ceiling", "not-routeable"):
        assert needle in md
