#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""routeability 门禁（横比前必过）：headroom = oracle_acc − single_best_acc。

落地 `docs/横向可比性审视.md` §C6 与 §5.4 工单 ⑤（T6）：在组内共同评测集
（T1 的 ``answer_table``）上先算 ``oracle_acc``（每 prefix 任一模型对）与
``single_best_acc``（最强单模型），``headroom = oracle_acc − single_best_acc``；
``headroom < 阈值`` → 该数据集/模型集**不值得路由**，横比停在这里（G15）。

实现参考 `meijamke/edge-router/src/routeability.py`（audit / should_deploy），
并按本仓的 answer_table 契约适配：

- 输入是 ``answer_table``（T1 产出，形状见 :func:`to_evals`），不是 edge-router
  的 ``evals=[{model_id: 0/1}]`` 原始列表；``to_evals`` 把 answer_table 归一成
  edge-router 的 evals 后再交给 :func:`audit`。
- ``correct ∈ {True, False, None}``：只有 ``True`` 算「对」；``None``（未判定）
  不猜，按「未通过」处理（与 ``score.py`` 的 RowPass 语义一致，不把未判定当正确）。
- 部署承诺（MARC，2611.20417）：只在 ``headroom ≥ 阈值 + margin`` 时部署
  （:func:`should_deploy`），不在审计边界上部署（edge-router L45-L47）。

纯函数、零硬编码：阈值/margin 由调用方显式传入；模型强弱档（供 always-cloud /
always-edge 用）不在本模块，见 ``baselines.py``。
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import asdict, dataclass


@dataclass
class RouteabilityReport:
    """routeability 判决（对齐 edge-router 的 RouteabilityReport，字段名按本仓
    answer_table 语义：prefix 而非 query、column 而非 model——column 可以是
    ``model_id`` 或展开后的 ``model_id@quant_id``）。"""

    n_prefixes: int
    columns: list[str]              # 参与门禁的列（model 或 model@quant）
    single_best_column: str | None  # 平均正确率最高的单一列
    single_best_acc: float          # 最强单模型正确率
    oracle_acc: float               # 每 prefix 任一模型对（=1−β）
    beta: float                     # 共同失败率
    headroom: float                 # oracle − single_best（可被路由拿到的最大增益）
    verdict: str                    # routeable / not-routeable


def _cell_correct(cell) -> bool | None:
    """读一个 answer_table 单元格的 ``correct``。

    单元格两种形态：裸 ``True/False/None``，或完整单元格 dict ``{"correct": ...}``；
    也兼容带 ``.correct`` 属性的对象（如 ``answertable.types.AnswerEntry``）。
    其它无法识别的值一律返回 None（不猜）。
    """
    if isinstance(cell, dict):
        return cell.get("correct")
    if hasattr(cell, "correct") and not isinstance(cell, (bool, int, float, str, type(None))):
        return cell.correct
    if cell is True or cell is False or cell is None:
        return cell
    return None


def _normalize_cells(cells: dict) -> dict[str, bool | None]:
    """把某 prefix 下 ``{列 → 单元格}`` 归一成 ``{列 → correct}``。

    支持三种 answer_table 单元格形态（对齐 C1 与 T1 的契约）：

    - 裸标签：``{model_id: True}``；
    - 完整单元格：``{model_id: {"correct": True, "tokens": ...}}``；
    - 带 quant 维度：``{model_id: {quant_id: {"correct": True, ...}}}``，
      此时列名展开为 ``model_id@quant_id``。

    无法识别的中间形态按「未判定」跳过（不猜）。
    """
    out: dict[str, bool | None] = {}
    for key, cell in cells.items():
        # dict 且不带 "correct" 键：视为 quant 维度（值里每个是单元格）。
        if isinstance(cell, dict) and "correct" not in cell:
            for quant, qcell in cell.items():
                out[f"{key}@{quant}"] = _cell_correct(qcell)
        else:
            out[key] = _cell_correct(cell)
    return out


def to_evals(answer_table: dict) -> list[dict[str, int]]:
    """answer_table → edge-router 的 ``evals=[{列: 0/1}]``。

    ``answer_table`` = ``{prefix_id: {列 → 单元格}}``（见 :func:`_normalize_cells`）。
    ``correct is True`` → 1；``False`` / ``None``（未判定）→ 0。每个 prefix 出一行，
    行序即 ``dict`` 迭代序（无序、不参与结果，只参与列名确定性排序）。
    """
    return [
        {col: (1 if corr is True else 0) for col, corr in _normalize_cells(cells).items()}
        for cells in answer_table.values()
    ]


def audit(evals: list[dict[str, int]], headroom_threshold: float = 0.05) -> RouteabilityReport:
    """对 evals（``[{列: 0/1}]``）算 headroom 并判 routeable/not-routeable。

    ``single_best_acc`` = 平均正确率最高的单一列；``oracle_acc`` = 任一列为 1 的
    prefix 占比；``headroom = oracle_acc − single_best_acc``；低于阈值判
    ``not-routeable``（横比停在此处）。

    列名按字典序排序后再取 max（并列时取字典序最小者，保证确定性）。空 evals 或
    无任何列的 evals 无法算 headroom → 抛 ValueError（调用方应避免喂空表）。
    """
    if not evals:
        raise ValueError("空 answer_table 无法算 headroom（无任何 prefix）")
    columns = sorted({col for e in evals for col in e})
    if not columns:
        raise ValueError("answer_table 无任何模型列（无任何可判定的 correct）")

    n = len(evals)
    best = max(columns, key=lambda c: sum(e.get(c, 0) for e in evals))
    single_best_acc = sum(e.get(best, 0) for e in evals) / n

    oracle_correct = sum(1 for e in evals if any(v == 1 for v in e.values()))
    oracle_acc = oracle_correct / n
    beta = 1.0 - oracle_acc
    headroom = oracle_acc - single_best_acc
    verdict = "routeable" if headroom >= headroom_threshold else "not-routeable"

    return RouteabilityReport(
        n_prefixes=n,
        columns=columns,
        single_best_column=best,
        single_best_acc=single_best_acc,
        oracle_acc=oracle_acc,
        beta=beta,
        headroom=headroom,
        verdict=verdict,
    )


def audit_answer_table(answer_table: dict, headroom_threshold: float = 0.05) -> RouteabilityReport:
    """直接吃 answer_table 的 :func:`audit` 便捷入口（先 :func:`to_evals` 归一）。"""
    return audit(to_evals(answer_table), headroom_threshold)


def should_deploy(headroom: float, threshold: float, margin: float) -> bool:
    """部署承诺（MARC）：只在 ``headroom ≥ threshold + margin`` 时部署，不在审计
    边界上部署（edge-router ``should_deploy`` L45-L47）。"""
    return headroom >= threshold + margin


def report_dict(answer_table: dict, headroom_threshold: float = 0.05) -> dict:
    """把判决序列化成 dict（CLI/下游用）。"""
    return asdict(audit_answer_table(answer_table, headroom_threshold))


def load_answer_table(path: str | pathlib.Path) -> tuple[dict, dict | None]:
    """读离线 answer_table 文件，返回 ``(table, meta)``。

    兼容两种形态：T1 的离线文件 ``{"meta": {...}, "table": {...}}``（返回其
    ``table`` 与 ``meta``），或裸 table ``{prefix: {...}}``（meta 返回 None）。
    JSON 用 ``utf-8-sig`` 读（容忍 Windows BOM）。
    """
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and isinstance(data.get("table"), dict) and isinstance(data.get("meta"), dict):
        return data["table"], data["meta"]
    return data, None


def select_split(table: dict, meta: dict | None, split: str = "test") -> dict:
    """按 ``meta["split"][split]`` 过滤 answer_table 的 prefix。

    C1：学得式算法只在 train 标定、**全部在 test 上评测**，故默认 ``test``。
    ``split == "all"``、无 meta、或 meta 缺该 split 时原样返回整张表（不截断）。
    """
    if split == "all" or not meta:
        return table
    prefixes = (meta.get("split") or {}).get(split)
    if not prefixes:
        return table
    keep = set(prefixes)
    return {pid: cells for pid, cells in table.items() if pid in keep}
