#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一评测 harness 的纯函数度量（零依赖、零硬编码）。

落地 ``docs/横向可比性审视.md`` §C4 与 ``docs/LLMRouterBench经验-端侧统一评测.md`` C.3
的指标口径：

- **组内帕累托前沿**（非支配点集）：``pareto_front``。
- **AIQ**（质量-成本归一化前沿下面积，RouterBench §3.3 / CodeRouteBench）：
  ``aiq``，``AIQ(R_θ) = 1/(c_max − c_min) · ∫ q̃ dc``，``q̃`` = 前沿上包络
  （step function：随成本递增取「迄今最高质量」）。
- **hypervolume**（多目标支配体积，VidRouteBench §7 / PISA）：``hypervolume`` /
  ``hypervolume_nd``，Lebesgue 测度 = 被至少一个点支配的区域体积（相对参考点）。
- **L-DCG / Acc@1-L**（延迟加权指标，RouterWorld Eq.3 的 ``ℓ_min/ℓ_m*`` 加权）：
  ``latency_ratio`` / ``acc_at_1_l`` / ``l_dcg``。
- **bootstrap 置信区间**（``docs/评测纪律-可复现性与显著性.md`` §4）：``bootstrap_ci``。

全部是纯函数：不读文件、不碰配置、不硬编码设备/模型名，调用方显式传点集/参考点/
最大化方向（便于单测与「可配置计算」）。``correct is None``（未判定）不猜：不当作正确。
"""
from __future__ import annotations

import math
import random
from typing import Iterable, Sequence

# 质量/正确率取值都归一化到 [0,1]；AIQ/hypervolume 默认在此区间内。
_QUALITY_MIN = 0.0
_QUALITY_MAX = 1.0


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _dominates(a: Sequence[float], b: Sequence[float], maximize: Sequence[bool]) -> bool:
    """``a`` 是否支配 ``b``（所有目标不劣于、且至少一个严格优于）。"""
    strictly = False
    for i, mx in enumerate(maximize):
        if mx:
            if a[i] < b[i]:
                return False
            if a[i] > b[i]:
                strictly = True
        else:
            if a[i] > b[i]:
                return False
            if a[i] < b[i]:
                strictly = True
    return strictly


def pareto_front(
    points: Sequence[Sequence[float]],
    maximize: Sequence[bool],
) -> list[tuple[int, Sequence[float]]]:
    """返回非支配点集：``[(原始下标, 点), ...]``（保留输入顺序）。

    ``points`` = 同长浮点元组列表；``maximize`` = 与点等长的 bool 元组（``True`` =
    该目标越大越好，``False`` = 越小越好）。O(n²)，组内点集规模（≤ 数十）足够。
    """
    pts = list(points)
    n = len(pts)
    out: list[tuple[int, Sequence[float]]] = []
    for i in range(n):
        dominated = any(
            j != i and _dominates(pts[j], pts[i], maximize) for j in range(n)
        )
        if not dominated:
            out.append((i, pts[i]))
    return out


def aiq(points: Sequence[Sequence[float]]) -> float | None:
    """质量-成本归一化前沿下面积（AIQ，RouterBench §3.3）。

    ``points`` = ``[(quality, cost), ...]``：quality 最大化、cost 最小化（两组数值均需
    非 None）。返回值 ∈ [0,1]（quality 已归一化到 [0,1] 时）。

    口径：按 cost 升序取「迄今最高 quality」的上包络 step function，在
    ``[cost_min, cost_max]`` 上积分再除以 cost 跨度。退化情形：

    - 空集 / 全部 None → ``None``；
    - 所有点 cost 相同（无跨度）→ 返回这些点的最高 quality（无权衡可量，等价单点）。

    例：``[(0.5, 1), (1.0, 2)]`` → ``0.5``（cost 跨度 1，quality 在 [1,2] 上恒 0.5）。
    """
    pts = [(float(q), float(c)) for q, c in points if _is_number(q) and _is_number(c)]
    if not pts:
        return None
    pts.sort(key=lambda p: p[1])
    cmin = pts[0][1]
    cmax = pts[-1][1]
    span = cmax - cmin
    if span <= 0.0:
        return float(max(q for q, _ in pts))
    area = 0.0
    running = pts[0][0]
    for i in range(len(pts) - 1):
        running = max(running, pts[i][0])
        area += running * (pts[i + 1][1] - pts[i][1])
    return area / span


def _hv_measure(pts: list[tuple[float, ...]], dim: int) -> float:
    """Lebesgue 测度：``[0, p]``（原点锚定）盒子的并集体积。

    递归切片算法（等价 HSO）：按最后一维升序切片，每层高 × 低维超体积。所有坐标
    需 ≥ 0（已相对参考点平移）。O(n^d) 最坏，组内点集规模足够。
    """
    if dim == 0 or not pts:
        return 0.0
    if dim == 1:
        return float(max(p[0] for p in pts))
    ordered = sorted(pts, key=lambda p: p[dim - 1])
    volume = 0.0
    prev = 0.0
    for i, p in enumerate(ordered):
        h = p[dim - 1]
        if h > prev:
            proj = [q[: dim - 1] for q in ordered[i:]]
            volume += (h - prev) * _hv_measure(proj, dim - 1)
            prev = h
    return volume


def hypervolume_nd(
    points: Sequence[Sequence[float]],
    reference: Sequence[float],
    maximize: Sequence[bool],
) -> float:
    """多目标支配体积（相对参考点 ``reference``）。

    ``points`` = 同长点集；``reference`` = 与点等长的「最差参考点」；``maximize`` =
    各目标最大化方向。把每个目标平移/翻转成「最大化 + 参考点=原点」后，算被至少一个
    点支配区域的 Lebesgue 体积。落在参考框外的维度按 0 截断（不贡献负体积）。

    例：``hypervolume_nd([(0.5, 1), (1.0, 2)], (0, 3), (True, False))`` = ``1.5``。
    """
    d = len(reference)
    transformed: list[tuple[float, ...]] = []
    for p in points:
        vals = []
        for i, mx in enumerate(maximize):
            val = (p[i] - reference[i]) if mx else (reference[i] - p[i])
            vals.append(max(float(val), 0.0))
        transformed.append(tuple(vals))
    return _hv_measure(transformed, d)


def hypervolume(points: Sequence[Sequence[float]], reference: Sequence[float]) -> float:
    """二维质量-成本支配体积（quality 最大化、cost 最小化）的便捷入口。

    ``points`` = ``[(quality, cost), ...]``；``reference`` = ``(ref_quality, ref_cost)``
    （最差质量、最贵成本）。返回被支配区域面积（quality·cost 单位）。
    """
    return hypervolume_nd(points, reference, (True, False))


def latency_ratio(
    selected_latency: float | None,
    candidate_latencies: Sequence[float | None],
) -> float | None:
    """RouterWorld ``ℓ_min / ℓ_m*`` 延迟加权比（∈ [0,1]，越小越慢）。

    ``selected_latency`` = 被选端点的延迟；``candidate_latencies`` = 全部候选延迟。
    无候选数据 → 1.0（不折扣，如实说明）；选中延迟无效（None/≤0）→ None（不参与聚合）。
    """
    if not _is_number(selected_latency):
        return None
    sel = float(selected_latency)
    if sel <= 0.0:
        return None
    cands = [float(c) for c in candidate_latencies if _is_number(c)]
    if not cands:
        return 1.0
    lmin = min(cands)
    if lmin < 0.0:
        return None
    return max(0.0, min(1.0, lmin / sel))


def dcg_discount(rank: int) -> float:
    """DCG 位次折扣 ``1/log2(rank+1)``（rank 1-based，至少为 1）。"""
    return 1.0 / math.log2(max(1, int(rank)) + 1)


def acc_at_1_l(decisions: Sequence[Sequence[object]]) -> tuple[float | None, int]:
    """延迟加权 top-1 正确率（Acc@1-L）。

    ``decisions`` = ``[(correct, latency_ratio), ...]``：``correct`` 为 ``True`` 计 1，
    ``False``/``None`` 计 0（未判定不猜）；``latency_ratio`` 为 ``None`` 的决策跳过。

    返回 ``(score, n)``：score = Σ correct·ratio / n（n = 有有效 ratio 的决策数）。
    无有效决策 → ``(None, 0)``。
    """
    num = 0.0
    n = 0
    for correct, ratio in decisions:
        if not _is_number(ratio):
            continue
        num += (1.0 if correct is True else 0.0) * float(ratio)
        n += 1
    return (num / n, n) if n else (None, 0)


def l_dcg(decisions: Sequence[Sequence[object]]) -> tuple[float | None, int]:
    """延迟加权 DCG（L-DCG，RouterWorld Eq.3）。

    ``decisions`` = ``[(correct, latency_ratio, rank), ...]``；每决策贡献
    ``correct · ratio · 1/log2(rank+1)``。pick-one（rank=1）时折扣 = 1，L-DCG 退化为
    Acc@1-L。返回 ``(score, n)``，语义同 :func:`acc_at_1_l`。
    """
    num = 0.0
    n = 0
    for correct, ratio, rank in decisions:
        if not _is_number(ratio):
            continue
        num += (1.0 if correct is True else 0.0) * float(ratio) * dcg_discount(int(rank))
        n += 1
    return (num / n, n) if n else (None, 0)


def bootstrap_ci(
    values: Sequence[float | None],
    *,
    n_boot: int = 2000,
    seed: int = 0,
    alpha: float = 0.05,
) -> tuple[float, float] | None:
    """bootstrap 分位 95% CI（``docs/评测纪律-可复现性与显著性.md`` §4）。

    ``values`` = 数值序列（``None`` 丢弃）；``n_boot`` 自助重采样次数、``seed`` 固定
    保证可复现。返回 ``(lo, hi)`` 均值分位区间；无有效值 → ``None``。
    """
    vals = [float(v) for v in values if _is_number(v)]
    n = len(vals)
    if n == 0:
        return None
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        means.append(sum(vals[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    lo_i = min(max(int(alpha / 2 * n_boot), 0), n_boot - 1)
    hi_i = min(max(int((1 - alpha / 2) * n_boot), 0), n_boot - 1)
    return means[lo_i], means[hi_i]
