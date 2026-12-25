#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 采样预算：上限常量 + 预算对象 + 超限校验（防 R1 维度灾难/采集成本失控）。

「采样预算有上限」是工单验收标准之一：采集量随 ``(prefix × model × device)`` 笛卡尔积
爆炸前，必须有一个**硬上限**兜底。本模块定义两层上限：

- 硬上限（模块级常量，任何配置/调用都不得突破）：
  ``MAX_PREFIXES`` = 338（TwinRouterBench per-step 组全量 workload，T1 地基），
  ``MAX_STEPS_PER_PREFIX`` = 6（每个 ``(device, model)`` 端点最多一步，共 6 端点），
  ``MAX_TOTAL_STEPS`` = 2028（= 338 × 6）。
- 运行预算（``SamplingBudget``）：默认远小于硬上限，可下调不可上调；构造时校验
  不超硬上限，超限抛 ``ValueError``（配置错误，就地失败，不静默放大采集量）。

采集 runner 按运行预算**截断**（``run_capture``），保证实际产出 ≤ 预算；
``BudgetExceeded`` 仅用于「显式请求超过硬上限」的调用方错误，不用于正常截断。
"""
from __future__ import annotations

from dataclasses import dataclass

# 硬上限（常量，防 R1 失控）。
MAX_PREFIXES = 338          # T1 地基：TwinRouterBench per-step 组全量 338 prefix
MAX_STEPS_PER_PREFIX = 6    # 每个 (device, model) 端点最多一步（endpoints.json 共 6 端点）
MAX_TOTAL_STEPS = MAX_PREFIXES * MAX_STEPS_PER_PREFIX  # = 2028


class BudgetExceeded(Exception):
    """采集量请求超过硬上限（调用方错误，不是正常截断）。"""


@dataclass(frozen=True)
class SamplingBudget:
    """一次采集的运行预算（可下调、不可上调；默认远小于硬上限）。

    字段：
    - ``max_prefixes``：最多采集的前缀数（≤ ``MAX_PREFIXES``）。
    - ``max_steps_per_prefix``：每个前缀最多产出几步（≤ ``MAX_STEPS_PER_PREFIX``）。
    - ``max_total_steps``：全程最多 step 行数（≤ ``MAX_TOTAL_STEPS``）。
    - ``seed``：前缀/端点顺序打乱的可复现种子（随机采样用）。
    """

    max_prefixes: int = 50
    max_steps_per_prefix: int = 3
    max_total_steps: int = 150
    seed: int = 0

    def __post_init__(self) -> None:
        if self.max_prefixes > MAX_PREFIXES:
            raise ValueError(
                f"max_prefixes={self.max_prefixes} 超硬上限 {MAX_PREFIXES}"
            )
        if self.max_steps_per_prefix > MAX_STEPS_PER_PREFIX:
            raise ValueError(
                f"max_steps_per_prefix={self.max_steps_per_prefix} 超硬上限 {MAX_STEPS_PER_PREFIX}"
            )
        if self.max_total_steps > MAX_TOTAL_STEPS:
            raise ValueError(
                f"max_total_steps={self.max_total_steps} 超硬上限 {MAX_TOTAL_STEPS}"
            )
