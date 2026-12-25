#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""answer_table 数据契约与类型（T1 地基）。

端侧统一评测的质量矩阵：``answer_table[prefix_id][model_id][quant_id] =
{ correct, tokens_in, tokens_out }``。

- ``prefix_id``：router-visible 前缀的键（TwinRouterBench 记录 ``id``）；
- ``model_id``：模型抽象档位（与 ``models.json`` 的 m0/m1/m2 一致）；
- ``quant_id``：量化档（量化会改变正确率，是 T1 相对 AgentRouter answer_table
  把「列」从 model 细化为 (model, quant) 的新增维度）；
- ``correct``：``True/False`` 已判定，``None`` 尚未判定（采集占位，不猜）；
- ``tokens_in/tokens_out``：模型输入/输出 token 数（API ``usage``，供成本估算）。

离线文件落地格式见 :mod:`answertable.build` 与 ``data/answertable/``。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# 离线 answer_table 文件的 schema 版本（meta 里记录，向后兼容用）。
ANSWER_TABLE_SCHEMA_VERSION = "answer_table.v1"


@dataclass(frozen=True, slots=True)
class AnswerEntry:
    """某 ``(prefix, model, quant)`` 的一步跑分结果。

    ``correct`` 为 ``None`` 表示「尚未判定」，是采集管道（模型跑分 + judge 前）
    写出的占位值；judge 回填后才是 ``True``/``False``（超时/失败按约定填 ``False``，
    见 :mod:`answertable.judge`）。不猜：``None`` 一律不进质量对比。
    """

    correct: bool | None = None
    tokens_in: int = 0
    tokens_out: int = 0

    def __post_init__(self) -> None:
        if self.tokens_in < 0 or self.tokens_out < 0:
            raise ValueError("tokens_in / tokens_out 不能为负")

    def to_dict(self) -> dict[str, Any]:
        return {
            "correct": self.correct,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "AnswerEntry":
        return cls(
            correct=d.get("correct"),
            tokens_in=int(d.get("tokens_in", 0) or 0),
            tokens_out=int(d.get("tokens_out", 0) or 0),
        )


@dataclass(frozen=True, slots=True)
class QuantSpec:
    """量化档（配置层，见 ``candidates.json``）。"""

    quant_id: str
    label: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class CandidateSpec:
    """候选 ``(model, quant)`` 列（配置层：``api_model`` 具体模型名只在这里出现）。"""

    model_id: str
    quant_id: str
    tier: str = ""
    api_model: str = ""
    note: str = ""

    @property
    def column_key(self) -> str:
        """唯一列键：``model_id@quant_id``。"""
        return f"{self.model_id}@{self.quant_id}"


# answer_table[prefix_id][model_id][quant_id] = AnswerEntry
AnswerTable = dict[str, dict[str, dict[str, AnswerEntry]]]


def new_answer_table() -> AnswerTable:
    """返回一张空的离线答案表。"""
    return {}
