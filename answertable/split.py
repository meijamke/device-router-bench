#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""train/test 切分（防泄漏）：``split_by_dataset_then_prompt``。

LLMRouterBench ``split_by_dataset_then_prompt`` 的端侧移植（issue #37 验收标准 3）：

- **按 dataset 分组**：mtrag / qmsum 各为一个 dataset；
- **组内按 binding key 切分**：同一上下文（conversation / meeting）的多条 prefix
  共享历史 / transcript，必须同进 train 或 test，防泄漏；切分单位是 binding key
  而非单条 prefix；
- **同一 prefix 的全模型评估绑一起**：answer_table 以 ``prefix_id`` 为键，同一
  prefix 的所有 (model, quant) 单元天然在同一 split（本函数返回 prefix 级划分）。

确定性：相同 ``seed`` + 相同记录集 → 相同划分（``random.Random(seed)`` 对排序后的
分组键做 seeded shuffle，跨进程/跨次运行稳定）。
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

from .workload import prefix_id

BindingKey = Callable[[Mapping[str, Any]], str]


def default_binding_key(record: Mapping[str, Any]) -> str:
    """同一上下文绑一起的键（防泄漏）。

    - mtrag：``instance_id = <conversation_hash>_turn_<N>`` → conversation hash；
    - qmsum：``instance_id = <meeting_id>_<kind>_<index>`` → meeting id；
    - 其它：回退 ``instance_id`` / ``id``。
    """
    benchmark = str(record.get("benchmark"))
    iid = str(record.get("instance_id") or prefix_id(record) or "")
    if benchmark == "mtrag":
        m = re.match(r"^(.*)_turn_\d+$", iid)
        return m.group(1) if m else iid
    if benchmark == "qmsum":
        m = re.match(r"^([A-Za-z]+\d+[a-z]?)", iid)
        return m.group(1) if m else iid
    return iid


@dataclass(frozen=True, slots=True)
class SplitResult:
    """切分结果：train/test 各一组 prefix_id（排序后），含 seed/比例。"""

    train: tuple[str, ...]
    test: tuple[str, ...]
    seed: int
    train_frac: float

    def split_of(self) -> dict[str, str]:
        """prefix_id → ``"train"``/``"test"`` 映射。"""
        out = {pid: "train" for pid in self.train}
        out.update({pid: "test" for pid in self.test})
        return out


def split_by_dataset_then_prompt(
    records: Iterable[Mapping[str, Any]],
    *,
    seed: int = 0,
    train_frac: float = 0.8,
    binding_key: BindingKey = default_binding_key,
) -> SplitResult:
    """按 dataset 分组 → 组内按 binding key 切分（防泄漏）。

    ``records``：workload 记录（含 ``benchmark``/``instance_id``/``id``）。
    返回 ``SplitResult``；train/test 内是 ``prefix_id`` 的排序列表。
    """
    if not 0.0 <= train_frac <= 1.0:
        raise ValueError(f"train_frac 需在 [0,1]：{train_frac!r}")

    groups: dict[tuple[str, str], list[str]] = {}
    for r in records:
        benchmark = str(r.get("benchmark") or "?")
        gk = binding_key(r)
        groups.setdefault((benchmark, gk), []).append(prefix_id(r))

    # 分组键排序 → seeded shuffle（确定性）；按 dataset 分层。
    sorted_group_keys = sorted(groups)
    rng = random.Random(seed)
    train: list[str] = []
    test: list[str] = []
    for benchmark in sorted({b for b, _ in sorted_group_keys}):
        ds_groups = [gk for gk in sorted_group_keys if gk[0] == benchmark]
        rng.shuffle(ds_groups)
        # 向下取整：train 组数 = floor(|groups| × train_frac)，保证 test 至少含剩余组
        # （小分组时 round 会把 1.6 进到 2、把 test 挤空）。clamp 到 [0, |groups|]。
        n_train = max(0, min(len(ds_groups), int(len(ds_groups) * train_frac)))
        for gk in ds_groups[:n_train]:
            train.extend(groups[gk])
        for gk in ds_groups[n_train:]:
            test.extend(groups[gk])

    return SplitResult(train=tuple(sorted(train)), test=tuple(sorted(test)),
                       seed=seed, train_frac=train_frac)
