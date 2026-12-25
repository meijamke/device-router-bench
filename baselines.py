#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""无学习 baseline 集（每单元必含，缺一不可）+ 报告顺序（先门禁、后增益）。

落地 T6 的「baseline 集固化」：**SBS + 随机路由 + always-cloud + always-edge +
Oracle** 五个无学习对照，任何评测单元都不允许缺其一（R5「统一」过度承诺的兜底，
`docs/对话查漏补缺-2026-12-25.md` P1：商业路由器打不过「两个好模型随机路由」，
没有随机路由/always-X 对照，任何「路由有增益」的结论都不可信）。

五个 baseline 都在 answer_table（质量矩阵）上离线可算，不依赖任何路由算法：

- **SBS**（single best source）：永远选平均正确率最高的单一模型列。
- **Random**：均匀随机路由的期望正确率 = 各列正确率均值。
- **always-cloud**：永远选「最强档」（cloud）模型。
- **always-edge**：永远选「最弱档」（edge）模型。
- **Oracle**：每个 prefix 只要有任一模型对即算对（质量上界）。

cloud/edge 的档位取自 T1 的 ``answertable/candidates.json`` 的 ``tier``
（weak/medium/strong）：cloud = strong 档、edge = weak 档（并列取字典序最小者，保证
确定性；无 candidates 时回退 ``models.json`` 的 ``capability`` 最强/最弱档）。这是
质量矩阵语境下的「最强/最弱」代理；真正的部署层 cloud/edge 折算（成本/延迟轴）在
T4 cost_model 与 T5 harness 落地，本模块只固化质量对照。

报告顺序固定（`docs/横向可比性审视.md` §C4）：**先报 routeability 门禁
（headroom）→ 再报 baseline 集增益（vs SBS）**，见 :func:`evaluate`。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402
import routeability as R  # noqa: E402

# 每单元必含的无学习对照（固化顺序：先报 SBS/Random，再 always-X，最后 Oracle）。
BASELINE_SET = ("SBS", "Random", "always-cloud", "always-edge", "Oracle")


def _columns(evals: list[dict[str, int]]) -> list[str]:
    return sorted({col for e in evals for col in e})


def _mean_acc(evals: list[dict[str, int]], column: str) -> float:
    n = len(evals)
    return sum(e.get(column, 0) for e in evals) / n if n else 0.0


def sbs_column(evals: list[dict[str, int]]) -> str | None:
    """平均正确率最高的单一列（并列取字典序最小者，确定性）；无列返回 None。"""
    cols = _columns(evals)
    if not cols:
        return None
    return max(cols, key=lambda c: sum(e.get(c, 0) for e in evals))


def single_best_acc(evals: list[dict[str, int]]) -> float | None:
    col = sbs_column(evals)
    return None if col is None else _mean_acc(evals, col)


def random_acc(evals: list[dict[str, int]]) -> float | None:
    """均匀随机路由的期望正确率 = 各列正确率均值；无列返回 None。"""
    cols = _columns(evals)
    if not cols:
        return None
    return sum(_mean_acc(evals, c) for c in cols) / len(cols)


def oracle_acc(evals: list[dict[str, int]]) -> float | None:
    """质量上界：任一模型列对即算对的 prefix 占比；无 prefix 返回 None。"""
    n = len(evals)
    if not n:
        return None
    return sum(1 for e in evals if any(v == 1 for v in e.values())) / n


def _tier_column_from_candidates(tier: str) -> str | None:
    """从 T1 的 ``answertable/candidates.json`` 取某 tier 的列键（``model@quant``）。

    候选清单里每个 ``(model, quant)`` 列带 ``tier``（weak/medium/strong）；cloud=strong、
    edge=weak。并列取字典序最小者（确定性）。读不到（无 answertable 或该 tier 无列）
    返回 None。
    """
    try:
        from answertable.candidates import load_candidates  # noqa: F401
    except Exception:
        return None
    cols = sorted(c.column_key for c in load_candidates() if c.tier == tier)
    return cols[0] if cols else None


def _tier_column_from_capability(tier: str) -> str | None:
    """回退：按 ``models.json`` 的 capability 取档（``strong``=最强、``weak``=最弱）。"""
    cap = C.capability_map()
    if not cap:
        return None
    values = sorted(set(cap.values()))
    target = max(values) if tier == "strong" else min(values)
    models = sorted(m for m, c in cap.items() if c == target)
    return models[0] if models else None


def cloud_column() -> str | None:
    """always-cloud 的默认列：candidates.json 的 strong 档（``model@quant``）；
    无 candidates 时回退 models.json 最强档（裸 ``model_id``）。"""
    return _tier_column_from_candidates("strong") or _tier_column_from_capability("strong")


def edge_column() -> str | None:
    """always-edge 的默认列：candidates.json 的 weak 档（``model@quant``）；
    无 candidates 时回退 models.json 最弱档（裸 ``model_id``）。"""
    return _tier_column_from_candidates("weak") or _tier_column_from_capability("weak")


def _always_column_acc(evals: list[dict[str, int]], model: str | None) -> float | None:
    """永远选同一列的正确率。

    ``model`` 是 answer_table 的**列 id**（无 quant 时即 ``model_id``，带 quant 时是
    ``model_id@quant_id``，与 ``to_evals`` 展开一致）。``model`` 为 None，或该列不在
    evals 池里（answer_table 未含该模型的观测）→ 返回 None（如实「不可评估」，不猜成
    0）；该列存在但 correct 全 None → 按 0 计（从未观测到正确）。
    """
    if model is None or model not in _columns(evals):
        return None
    return _mean_acc(evals, model)


def always_cloud_acc(evals: list[dict[str, int]], cloud: str | None = None) -> float | None:
    """永远选 cloud（strong 档）列。``cloud`` 未显式给定时用 :func:`cloud_column`。"""
    return _always_column_acc(evals, cloud_column() if cloud is None else cloud)


def always_edge_acc(evals: list[dict[str, int]], edge: str | None = None) -> float | None:
    """永远选 edge（weak 档）列。``edge`` 未显式给定时用 :func:`edge_column`。"""
    return _always_column_acc(evals, edge_column() if edge is None else edge)


def baseline_accs(evals: list[dict[str, int]], cloud: str | None = None, edge: str | None = None) -> dict[str, float | None]:
    """五个 baseline 的正确率，按 ``BASELINE_SET`` 固定顺序返回（缺一不可）。"""
    return {
        "SBS": single_best_acc(evals),
        "Random": random_acc(evals),
        "always-cloud": always_cloud_acc(evals, cloud),
        "always-edge": always_edge_acc(evals, edge),
        "Oracle": oracle_acc(evals),
    }


def evaluate(
    answer_table: dict,
    headroom_threshold: float = 0.05,
    margin: float = 0.0,
    cloud: str | None = None,
    edge: str | None = None,
) -> dict:
    """报告顺序固定：**先报 routeability 门禁（headroom）→ 再报 baseline 集增益**。

    返回：
      {
        "routeability": {n_prefixes, columns, single_best_column, single_best_acc,
                         oracle_acc, beta, headroom, verdict, deploy},
        "baselines": {SBS/Random/always-cloud/always-edge/Oracle:
                         {"acc": ..., "gain_vs_sbs": ...}},
      }

    ``verdict`` 是门禁判决（``headroom < threshold`` → not-routeable，横比停在此处）；
    ``deploy`` 是部署承诺（MARC：``headroom ≥ threshold + margin`` 才部署，见
    :func:`routeability.should_deploy`）。``gain_vs_sbs`` = 该 baseline 相对 SBS 的
    增益（Oracle 的 gain = headroom，即路由能拿到的最大增益）。acc/gain 四舍五入到
    6 位（便于展示），纯函数 :func:`baseline_accs` 保留原始 float。
    """
    evals = R.to_evals(answer_table)
    gate = R.audit(evals, headroom_threshold)
    sbs = gate.single_best_acc

    def _cell(acc: float | None) -> dict:
        gain = (acc - sbs) if (acc is not None and sbs is not None) else None
        return {
            "acc": round(acc, 6) if acc is not None else None,
            "gain_vs_sbs": round(gain, 6) if gain is not None else None,
        }

    return {
        "routeability": {
            "n_prefixes": gate.n_prefixes,
            "columns": gate.columns,
            "single_best_column": gate.single_best_column,
            "single_best_acc": round(gate.single_best_acc, 6),
            "oracle_acc": round(gate.oracle_acc, 6),
            "beta": round(gate.beta, 6),
            "headroom": round(gate.headroom, 6),
            "verdict": gate.verdict,
            "deploy": R.should_deploy(gate.headroom, headroom_threshold, margin),
        },
        "baselines": {k: _cell(v) for k, v in baseline_accs(evals, cloud, edge).items()},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answer-table", required=True,
                    help='answer_table JSON：T1 离线文件 {meta, table} 或裸 {prefix: {列: ...}}')
    ap.add_argument("--split", choices=["test", "train", "all"], default="test",
                    help="评测 split（默认 test，对齐 C1「全部在 test 上评测」；裸表无 meta 时自动退回 all）")
    ap.add_argument("--threshold", type=float, default=0.05, help="headroom 门禁阈值（默认 0.05）")
    ap.add_argument("--margin", type=float, default=0.0, help="MARC 部署边际（默认 0）")
    ap.add_argument("--cloud", default=None, help="覆盖 cloud 列（默认取 candidates strong 档）")
    ap.add_argument("--edge", default=None, help="覆盖 edge 列（默认取 candidates weak 档）")
    args = ap.parse_args()

    table, meta = R.load_answer_table(args.answer_table)
    table = R.select_split(table, meta, args.split)
    result = evaluate(table, args.threshold, args.margin, args.cloud, args.edge)
    # 顺序已在 evaluate 里固定：先 routeability，再 baselines。
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
