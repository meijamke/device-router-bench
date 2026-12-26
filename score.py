#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 层：capability 打分（异模型时叠加，同模型退化不输出）。

三个指标的定义见 docs/审视-对比口径具体化与第2层打分.md §2：

  - RowPass  单步行「选中的 model_id 判为正确」：correct == True（与 target 无关，
              评「选对没选对」）。
  - TrajPass 一个 instance 内所有步 RowPass 的乘积（全部通过才算通过）。
  - CostSave 每步 成本(target_model_id) − 成本(model_id)（省了多少；正 = 更省）。
              成本用 models.json 的输入/输出云价（price_usd_per_mtok_in/out）的
              代表性标量（constants.price_map()）；真实 $ 成本走 cost_model × token。
              未定价（如已下架的 m1/m2）→ None，不编造。

生效条件：模型之间有差异（异模型）。同模型时本层退化不输出——score() 返回 None，
不把同模型数据当 capability 打分。

纯函数、零硬编码：成本默认走 constants.price_map()，调用方也可显式传 prices 覆盖
（便于测试与「可配置计算」）。correct is None（未判定）不猜：既不算通过，也不进
target 候选。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from collections import defaultdict

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402


def _prices(prices=None) -> dict[str, float | None]:
    """成本表；未显式传入时用 models.json 的输入/输出云价代表性标量（constants.price_map()）。"""
    return C.price_map() if prices is None else prices


def label_target_model(candidates, prices=None) -> str | None:
    """从候选模型里选「最便宜且够用」的 target_model_id。

    candidates: [{model_id, correct}, ...]，即某一步（prefix）各候选模型的观测。
      correct is None（未判定）不进 target 候选；只有 correct is True 的模型能当 target。
    返回 correct==True 且成本最低的 model_id；空集 / 无 correct==True 候选时返回 None。
    成本未知（None/未定价）的模型按「无穷贵」处理（仍够用，但排在已知成本者之后）；
    成本并列时按 model_id 字典序取最前者，保证确定性。
    """
    price = _prices(prices)

    def _cost(mid):
        v = price.get(mid)
        return float("inf") if v is None else v

    viable = [
        (_cost(c["model_id"]), c["model_id"])
        for c in candidates
        if c.get("correct") is True
    ]
    if not viable:
        return None
    return min(viable, key=lambda t: (t[0], t[1]))[1]


def row_pass(row) -> bool:
    """单步 RowPass：选中的模型判为正确（correct is True）。None/False 均为未通过。"""
    return row.get("correct") is True


def traj_pass(steps) -> bool:
    """一个 instance 内所有步 RowPass 的乘积；空轨迹不算通过。"""
    steps = list(steps)
    return bool(steps) and all(row_pass(s) for s in steps)


def cost_save(row, prices=None) -> float | None:
    """单步 CostSave = 成本(target_model_id) − 成本(model_id)。

    model_id / target_model_id 缺失，或任一成本未知时返回 None（不参与聚合）。
    """
    price = _prices(prices)
    target = row.get("target_model_id")
    actual = row.get("model_id")
    if not target or not actual:
        return None
    c_target = price.get(target)
    c_actual = price.get(actual)
    if c_target is None or c_actual is None:
        return None
    return c_target - c_actual


def prefix_key(row) -> str:
    """step 行的 prefix 键：``instance_id@step_index``（与 adapter 行的 ``id`` 同格式）。"""
    return f"{row.get('instance_id')}@{row.get('step_index')}"


def fill_target_model(rows, candidates_by_prefix, prices=None):
    """按 prefix 回填 ``target_model_id``（降级验证）。

    ``candidates_by_prefix``: ``{"instance_id@step_index": [{model_id, correct}, ...]}``
    —— 中性候选文件，由各算法自己的 exporter 产出（score 不依赖任何算法内部文件）。
    每个 prefix 的 target = :func:`label_target_model`（最便宜且 ``correct is True``
    的候选）。无候选、或候选里没有 ``correct is True`` 时该 prefix 的 ``target_model_id``
    保持 ``None``（不猜）。原地修改 ``rows`` 并返回（便于链式调用后直接喂 ``score``）。
    """
    target_by_prefix = {
        prefix: label_target_model(cands, prices)
        for prefix, cands in candidates_by_prefix.items()
    }
    for r in rows:
        prefix = prefix_key(r)
        if prefix in target_by_prefix:
            r["target_model_id"] = target_by_prefix[prefix]
    return rows


def score(rows, prices=None):
    """对 step 行做第 2 层打分；同模型（唯一 model）时返回 None（退化不输出）。

    rows: step-level 行，至少含 model_id / correct；TrajPass 需要 instance_id；
      CostSave 需要 target_model_id（缺失 / 为 null 的步不参与 CostSave 聚合）。
    同模型判定：数据里出现的 model_id 与 target_model_id 合并后只有唯一一种模型。

    返回 dict（异模型时）：
      {
        "RowPass":  {"pass": int, "total": int, "rate": float},
        "TrajPass": {"pass": int, "total": int, "rate": float},  # total = instance 数
        "CostSave": {"total": float, "n": int, "mean": float},
      }
    或 None（同模型退化）。rate/mean 无样本时为 None。
    """
    rows = list(rows)
    price = _prices(prices)

    model_ids = {r["model_id"] for r in rows if r.get("model_id") is not None}
    target_ids = {r["target_model_id"] for r in rows if r.get("target_model_id") is not None}
    if len(model_ids | target_ids) <= 1:
        return None  # 同模型退化：不把同模型数据当 capability 打分

    n_steps = len(rows)
    rowpass_pass = sum(1 for r in rows if row_pass(r))

    by_instance = defaultdict(list)
    for r in rows:
        iid = r.get("instance_id")
        if iid is not None:
            by_instance[iid].append(r)
    trajpass_pass = sum(1 for steps in by_instance.values() if traj_pass(steps))
    n_instances = len(by_instance)

    savings = [s for s in (cost_save(r, price) for r in rows) if s is not None]
    n_cost = len(savings)
    cost_total = sum(savings)

    return {
        "RowPass": {
            "pass": rowpass_pass,
            "total": n_steps,
            "rate": round(rowpass_pass / n_steps, 4) if n_steps else None,
        },
        "TrajPass": {
            "pass": trajpass_pass,
            "total": n_instances,
            "rate": round(trajpass_pass / n_instances, 4) if n_instances else None,
        },
        "CostSave": {
            "total": round(cost_total, 6) if n_cost else None,
            "n": n_cost,
            "mean": round(cost_total / n_cost, 6) if n_cost else None,
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default=str(BASE / "device_bank.jsonl"))
    ap.add_argument("--candidates", default=None,
                    help='可选中性候选文件 JSON：{"instance@step": [{model_id, correct}, ...]}')
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.bank, encoding="utf-8") if l.strip()]
    if not C.is_quality_loop_eligible(args.bank):
        print(
            "⚠️ 该 bank 已在 data/provenance.json 中降级为「设备观测底账」（ledger），"
            "不作质量-成本-延迟闭环依据；第 2 层 capability 打分不适用。"
            "质量闭环请用 quality_loop 角色数据（T11 新采多模型 + correct + 真延迟）。"
        )
    if args.candidates:
        candidates = json.loads(pathlib.Path(args.candidates).read_text(encoding="utf-8"))
        fill_target_model(rows, candidates)
    result = score(rows)
    if result is None:
        print("同模型（唯一 model），第 2 层 capability 打分退化，不输出。")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
