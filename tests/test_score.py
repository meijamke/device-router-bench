"""第 2 层 capability 打分：label_target_model / RowPass / TrajPass / CostSave + 边界。

运行方式（仓库根目录）：
    pytest tests/test_score.py
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import constants as C  # noqa: E402
import score as S  # noqa: E402


PRICES = {"m0": 1.0, "m1": 0.2, "m2": 0.05}


# ---- label_target_model -----------------------------------------------------

def test_label_target_model_cheapest_correct():
    # m0/m1 都正确，取更便宜的 m1；m2 虽最便宜但 correct=False，不进候选。
    candidates = [
        {"model_id": "m0", "correct": True},
        {"model_id": "m1", "correct": True},
        {"model_id": "m2", "correct": False},
    ]
    assert S.label_target_model(candidates, PRICES) == "m1"


def test_label_target_model_correct_none_excluded():
    # m1 更便宜但 correct=None（未判定），不得当 target；退回 m0。
    candidates = [
        {"model_id": "m0", "correct": True},
        {"model_id": "m1", "correct": None},
    ]
    assert S.label_target_model(candidates, PRICES) == "m0"


def test_label_target_model_empty_and_no_correct_return_none():
    assert S.label_target_model([], PRICES) is None
    assert S.label_target_model([{"model_id": "m0", "correct": None}], PRICES) is None
    assert S.label_target_model([{"model_id": "m0", "correct": False}], PRICES) is None


def test_label_target_model_default_price_map():
    # 不传 prices：默认走 constants.price_map()。m0 有真实云价（0.204 代表性标量）、
    # m1/m2 已下架 → None（按无穷贵处理）→ target 取 m0。
    candidates = [
        {"model_id": "m0", "correct": True},
        {"model_id": "m1", "correct": True},
    ]
    assert S.label_target_model(candidates) == "m0"


def test_label_target_model_unknown_price_fallback():
    # 正确但成本未知的模型仍可当 target（排在已知成本者之后）。
    candidates = [{"model_id": "mx", "correct": True}]
    assert S.label_target_model(candidates, PRICES) == "mx"


# ---- RowPass / TrajPass -----------------------------------------------------

def test_row_pass():
    assert S.row_pass({"correct": True}) is True
    assert S.row_pass({"correct": False}) is False
    assert S.row_pass({"correct": None}) is False
    assert S.row_pass({}) is False


def test_traj_pass():
    assert S.traj_pass([{"correct": True}, {"correct": True}]) is True
    assert S.traj_pass([{"correct": True}, {"correct": None}]) is False
    assert S.traj_pass([{"correct": False}]) is False
    assert S.traj_pass([]) is False


# ---- CostSave ---------------------------------------------------------------

def test_cost_save():
    # 实际用 m1（0.2）替代 target m0（1.0）→ 省了 0.8。
    assert S.cost_save({"model_id": "m1", "target_model_id": "m0"}, PRICES) == pytest.approx(0.8)
    # 反向：实际用 m0 而 target 是 m1 → 超支 -0.8。
    assert S.cost_save({"model_id": "m0", "target_model_id": "m1"}, PRICES) == pytest.approx(-0.8)
    # target 与 actual 相同 → 0。
    assert S.cost_save({"model_id": "m1", "target_model_id": "m1"}, PRICES) == pytest.approx(0.0)


def test_cost_save_missing_or_unknown():
    # 缺 target / 缺 actual / 成本未知 → None，不崩。
    assert S.cost_save({"model_id": "m0"}, PRICES) is None
    assert S.cost_save({"model_id": "m0", "target_model_id": None}, PRICES) is None
    assert S.cost_save({"model_id": "mx", "target_model_id": "m0"}, PRICES) is None


# ---- score（聚合 + 同模型退化）-----------------------------------------------

def test_score_hetero_model_three_metrics():
    rows = [
        {"instance_id": "i0", "model_id": "m0", "correct": True, "target_model_id": "m1"},
        {"instance_id": "i0", "model_id": "m1", "correct": True, "target_model_id": "m1"},
        {"instance_id": "i1", "model_id": "m0", "correct": False, "target_model_id": "m1"},
        {"instance_id": "i1", "model_id": "m1", "correct": None, "target_model_id": "m1"},
    ]
    r = S.score(rows, PRICES)

    # RowPass：2/4 步 correct==True。
    assert r["RowPass"]["pass"] == 2
    assert r["RowPass"]["total"] == 4
    assert r["RowPass"]["rate"] == pytest.approx(0.5)

    # TrajPass：i0 全对（pass），i1 含 False/None（不 pass）→ 1/2。
    assert r["TrajPass"]["pass"] == 1
    assert r["TrajPass"]["total"] == 2
    assert r["TrajPass"]["rate"] == pytest.approx(0.5)

    # CostSave：4 步 target 均为 m1(0.2)；actual m0(1.0) 超支 -0.8，actual m1 省 0。
    # 合计 -0.8 + 0.0 - 0.8 + 0.0 = -1.6，n=4。
    assert r["CostSave"]["n"] == 4
    assert r["CostSave"]["total"] == pytest.approx(-1.6)
    assert r["CostSave"]["mean"] == pytest.approx(-0.4)


def test_score_same_model_degenerates():
    # 只有唯一 model → 不输出第 2 层。
    rows = [
        {"instance_id": "i0", "model_id": "m0", "correct": True, "target_model_id": None},
        {"instance_id": "i1", "model_id": "m0", "correct": False, "target_model_id": None},
    ]
    assert S.score(rows, PRICES) is None
    # 单行也退化。
    assert S.score([{"instance_id": "i0", "model_id": "m0", "correct": True}], PRICES) is None
    # 空集退化（不崩）。
    assert S.score([], PRICES) is None


def test_score_single_selected_model_with_distinct_target_not_degenerate():
    # 实际始终选 m0，但 target 是 m1：模型维度有差异，CostSave 有意义，不退化。
    rows = [
        {"instance_id": "i0", "model_id": "m0", "correct": True, "target_model_id": "m1"},
        {"instance_id": "i0", "model_id": "m0", "correct": True, "target_model_id": "m1"},
    ]
    r = S.score(rows, PRICES)
    assert r is not None
    assert r["CostSave"]["total"] == pytest.approx(-1.6)  # 2 × (0.2 - 1.0)


def test_score_missing_target_skipped_in_cost_save():
    # 异模型（m0/m1 都有），但部分步缺 target → 只参与 RowPass，不参与 CostSave。
    rows = [
        {"instance_id": "i0", "model_id": "m0", "correct": True, "target_model_id": "m1"},
        {"instance_id": "i0", "model_id": "m1", "correct": True, "target_model_id": None},
    ]
    r = S.score(rows, PRICES)
    assert r is not None
    assert r["RowPass"]["pass"] == 2
    assert r["CostSave"]["n"] == 1  # 只有第一行有 target
    assert r["CostSave"]["total"] == pytest.approx(-0.8)


def test_score_no_instance_id_trajpass_empty():
    # 无 instance_id 时 TrajPass 无样本（rate=None），不崩。
    rows = [
        {"model_id": "m0", "correct": True, "target_model_id": "m1"},
        {"model_id": "m1", "correct": True, "target_model_id": "m1"},
    ]
    r = S.score(rows, PRICES)
    assert r["TrajPass"]["total"] == 0
    assert r["TrajPass"]["rate"] is None


# ---- fill_target_model（W5 端到端回填）----------------------------------------

def test_fill_target_model_cheapest_correct_per_prefix():
    rows = [
        {"instance_id": "i0", "step_index": 0, "model_id": "m0", "target_model_id": None},
        {"instance_id": "i0", "step_index": 1, "model_id": "m0", "target_model_id": None},
        {"instance_id": "i1", "step_index": 0, "model_id": "m0", "target_model_id": None},
    ]
    candidates = {
        "i0@0": [{"model_id": "m0", "correct": True}, {"model_id": "m1", "correct": True}],
        "i0@1": [{"model_id": "m0", "correct": True}, {"model_id": "m1", "correct": False}],
        "i1@0": [{"model_id": "m0", "correct": True}, {"model_id": "m1", "correct": False}],
    }
    S.fill_target_model(rows, candidates, PRICES)
    # i0@0：m1 更便宜且正确 → m1；i0@1：只有 m0 正确 → m0（同一 instance 的不同 prefix 可以不同）。
    assert rows[0]["target_model_id"] == "m1"
    assert rows[1]["target_model_id"] == "m0"
    assert rows[2]["target_model_id"] == "m0"


def test_fill_target_model_no_correct_candidate_keeps_none():
    rows = [{"instance_id": "i0", "step_index": 0, "model_id": "m0", "target_model_id": None}]
    S.fill_target_model(rows, {"i0@0": [{"model_id": "m0", "correct": None}]}, PRICES)
    assert rows[0]["target_model_id"] is None
    # 未知 prefix 不影响，也不崩。
    S.fill_target_model(rows, {"i9@0": [{"model_id": "m0", "correct": True}]}, PRICES)
    assert rows[0]["target_model_id"] is None


def test_fill_target_model_returns_same_list():
    rows = [{"instance_id": "i0", "step_index": 0, "model_id": "m0", "target_model_id": None}]
    assert S.fill_target_model(rows, {}) is rows


def test_score_cli_candidates_fills_targets(tmp_path, capsys, monkeypatch):
    rows = [
        {"instance_id": "i0", "step_index": 0, "model_id": "m0", "correct": True, "target_model_id": None},
        {"instance_id": "i0", "step_index": 1, "model_id": "m0", "correct": True, "target_model_id": None},
        {"instance_id": "i1", "step_index": 0, "model_id": "m1", "correct": False, "target_model_id": None},
    ]
    bank = tmp_path / "bank.jsonl"
    bank.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    cand = tmp_path / "candidates.json"
    cand.write_text(json.dumps({
        "i0@0": [{"model_id": "m2", "correct": True}],
        "i0@1": [{"model_id": "m2", "correct": True}],
        "i1@0": [{"model_id": "m2", "correct": True}],
    }), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["score.py", "--bank", str(bank), "--candidates", str(cand)])
    # 默认 price_map 仅 m0 有真实价（m1/m2 已下架 → null），故 CLI 场景注入显式价表，
    # 保持原「三行都回填 target=m2」的降级验证路径（m0=1.0 m1=0.2 m2=0.5）。
    monkeypatch.setattr(C, "price_map", lambda: {"m0": 1.0, "m1": 0.2, "m2": 0.5})
    S.main()
    out = json.loads(capsys.readouterr().out)
    # 三行都回填 target=m2 → (0.5-1.0)+(0.5-1.0)+(0.5-0.2) = -0.7
    assert out["CostSave"]["n"] == 3
    assert out["CostSave"]["total"] == pytest.approx(-0.7)


# ---- constants 端点查询 helper ----------------------------------------------

def test_endpoint_by_device_model():
    # 同模型端点（d0 → e0/m0）。
    assert C.endpoint_by_device_model("d0", "m0")["endpoint_id"] == "e0"
    # 不存在的 (device, model) 组合 → None。
    assert C.endpoint_by_device_model("d0", "m1") is None
    assert C.endpoint_by_device_model("d99", "m0") is None
    # 现有函数未被破坏。
    assert C.endpoint_by_device("d0")["endpoint_id"] == "e0"
    assert C.endpoint_by_device("d99") is None
