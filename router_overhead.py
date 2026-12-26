#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""router_overhead 实际记账：登记 / 折算 / 摘要（P0-3，issue #66）。

落地「路由决策自身开销」的唯一登记处（``router_overhead.json``）与折算算子：

- **登记**：每个路由算法（per-step / per-query / per-subtask 共 10 个）登记决策时间
  （ms）/ 决策 token / 调用次数 + ``status``（``public`` 公开实测 / ``measured`` 本机
  benchmark 实测 / ``unknown`` 无实测不编造）+ ``source`` 来源。
- **折算 $**：``overhead_usd`` = ``compute_price_usd_per_s × (decision_time_ms/1000) ×
  calls + decision_price_usd_per_mtok × decision_tokens/1e6``。单价（
  ``compute_price_usd_per_s`` / ``decision_price_usd_per_mtok``）当前为 null 占位 →
  折算结果为 ``None``（如实标「未定价」，不假装已定价），待真实单价回填后进 $ 主轴。
- **CostSave 先扣**：``harness.runner.cost_metrics`` 用本模块的 per-decision $ 做
  ``cost_model.cost_save_net(gross, overhead)``，先扣 router 自身开销再判「省没省」。

纯函数、零硬编码：决策时间/token/调用/单价全走配置（``router_overhead.json``），
调用方可显式传单价覆盖（便于测试与「可配置计算」）。**当前所有单价为占位 null**
（不假装已定价）。

与 ``cost_model.py`` 的分工：``cost_model.router_overhead_usd(step)`` 读 step 行上已
落位的 ``router_overhead_usd``/``router_overhead``（answer_table 契约，per-step 粒度）；
本模块负责「per-algorithm 决策开销」的登记与折算（per-decision 粒度），供 harness 在
per-decision 粒度上扣进 CostSave（per-step/per-query/per-subtask 单元里一次决策 = 一步
= 一 query = 一 subtask，粒度一致）。
"""
from __future__ import annotations

import json
import pathlib
import sys
from functools import lru_cache
from typing import Any, Mapping

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

TOKENS_PER_MTOK = 1_000_000.0

# status 枚举：public（公开论文实测，注明来源）/ measured（本机 benchmark 实测）/ unknown。
STATUS_PUBLIC = "public"
STATUS_MEASURED = "measured"
STATUS_UNKNOWN = "unknown"
STATUSES = (STATUS_PUBLIC, STATUS_MEASURED, STATUS_UNKNOWN)

_STATUS_TAG = {STATUS_PUBLIC: "公开", STATUS_MEASURED: "实测", STATUS_UNKNOWN: "unknown"}


def _num(v) -> float | None:
    """非 bool 的数值 → float，否则 None（bool 是 int 子类，排除掉）。"""
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) else None


@lru_cache(maxsize=1)
def load_config() -> dict:
    """加载 ``router_overhead.json`` 全量配置。"""
    with open(BASE / "router_overhead.json", "r", encoding="utf-8") as f:
        return json.load(f)


def profile(key: str, cfg: dict | None = None) -> dict | None:
    """按算法 key（与 ``harness.units`` 一致，如 ``agentrouter``）查决策开销登记；未知 → None。"""
    cfg = load_config() if cfg is None else cfg
    return (cfg.get("algorithms") or {}).get((key or "").strip().lower())


def compute_price_usd_per_s(cfg: dict | None = None) -> float | None:
    """决策算力单价（$ / 秒）；null = 未定价占位。"""
    cfg = load_config() if cfg is None else cfg
    return _num(cfg.get("compute_price_usd_per_s"))


def decision_price_usd_per_mtok(cfg: dict | None = None) -> float | None:
    """决策用 LLM 的 token 单价（$ / 百万 token）；null = 未定价占位。"""
    cfg = load_config() if cfg is None else cfg
    return _num(cfg.get("decision_price_usd_per_mtok"))


def decision_time_ms(profile: dict | None) -> tuple[float, float] | None:
    """决策时间的 ``(lo, hi)`` 区间（单点值时 lo==hi）；null/缺失 → None（unknown）。"""
    if not profile:
        return None
    v = profile.get("decision_time_ms")
    lo = _num(v) if not isinstance(v, Mapping) else _num(v.get("lo"))
    hi = _num(v) if not isinstance(v, Mapping) else _num(v.get("hi"))
    if lo is None or hi is None or lo < 0 or hi < lo:
        return None
    return (lo, hi)


def decision_tokens(profile: dict | None) -> float | None:
    """单次决策消耗的 token；null/缺失 → None。"""
    return _num(profile.get("decision_tokens")) if profile else None


def calls(profile: dict | None) -> int | None:
    """一次路由决策内部的子判定次数；null/缺失 → None（阶段数可变、未量化）。"""
    if not profile:
        return None
    v = profile.get("calls")
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def status_of(profile: dict | None) -> str:
    """决策开销的登记状态；缺省 ``unknown``（不编造）。"""
    if not profile:
        return STATUS_UNKNOWN
    s = str(profile.get("status") or STATUS_UNKNOWN).strip().lower()
    return s if s in STATUSES else STATUS_UNKNOWN


def source_of(profile: dict | None) -> str:
    """数字来源说明（unknown 时注明「无公开数字，不编造」）。"""
    return str((profile or {}).get("source") or "无公开/实测数字，不编造")


def overhead_usd(
    profile: dict | None,
    *,
    compute_price_usd_per_s: float | None = None,
    decision_price_usd_per_mtok: float | None = None,
    cfg: dict | None = None,
) -> float | None:
    """单次路由决策自身开销折算 $（per-decision）。

    = ``compute_price_usd_per_s × (decision_time_ms/1000) × calls``
      + ``decision_price_usd_per_mtok × decision_tokens/1e6``。

    - 决策时间为区间（lo<hi）时不折叠成单点 → 返回 None（不假装精确，区间用
      :func:`overhead_usd_range`）。
    - 只有「时间项可得且单价可得」才折算时间项；token 项同理。全部项都无法折算 →
      None（如实标「未定价/unknown」，不假设为 0 以免把「没扣开销」当「省了」）。
    """
    cfg = load_config() if cfg is None else cfg
    if compute_price_usd_per_s is None:
        compute_price_usd_per_s = _num(cfg.get("compute_price_usd_per_s"))
    if decision_price_usd_per_mtok is None:
        decision_price_usd_per_mtok = _num(cfg.get("decision_price_usd_per_mtok"))

    t = decision_time_ms(profile)
    if t is not None and t[0] == t[1]:
        price = _num(compute_price_usd_per_s)
        c = calls(profile) if calls(profile) is not None else 1
        time_usd = price * (t[0] / 1000.0) * c if price is not None else None
    else:
        time_usd = None  # 区间/未知不折叠成单点

    n = decision_tokens(profile)
    tok_price = _num(decision_price_usd_per_mtok)
    token_usd = tok_price * (n / TOKENS_PER_MTOK) if (n is not None and tok_price is not None) else None

    if time_usd is None and token_usd is None:
        return None
    return (time_usd or 0.0) + (token_usd or 0.0)


def overhead_usd_range(
    profile: dict | None,
    *,
    compute_price_usd_per_s: float | None = None,
    cfg: dict | None = None,
) -> tuple[float, float] | None:
    """决策开销 $ 的 ``(lo, hi)`` 区间（决策时间为公开区间时给出敏感区间）。

    仅当「决策时间区间 + 决策算力单价」均可得时返回；token 项未知/未定价不计。
    否则 None（不编造）。
    """
    cfg = load_config() if cfg is None else cfg
    if compute_price_usd_per_s is None:
        compute_price_usd_per_s = _num(cfg.get("compute_price_usd_per_s"))
    price = _num(compute_price_usd_per_s)
    t = decision_time_ms(profile)
    if price is None or t is None:
        return None
    c = calls(profile) if calls(profile) is not None else 1
    return (price * (t[0] / 1000.0) * c, price * (t[1] / 1000.0) * c)


def summary(
    profile: dict | None,
    *,
    compute_price_usd_per_s: float | None = None,
    decision_price_usd_per_mtok: float | None = None,
    cfg: dict | None = None,
) -> dict:
    """per-algorithm 决策开销摘要（供 harness 结果与报告渲染）。"""
    t = decision_time_ms(profile)
    t_val = None
    if t is not None:
        t_val = t[0] if t[0] == t[1] else {"lo": t[0], "hi": t[1]}
    return {
        "decision_time_ms": t_val,
        "decision_tokens": decision_tokens(profile),
        "calls": calls(profile),
        "status": status_of(profile),
        "source": source_of(profile),
        "usd": overhead_usd(
            profile,
            compute_price_usd_per_s=compute_price_usd_per_s,
            decision_price_usd_per_mtok=decision_price_usd_per_mtok,
            cfg=cfg,
        ),
        "usd_range": overhead_usd_range(
            profile, compute_price_usd_per_s=compute_price_usd_per_s, cfg=cfg
        ),
    }


def format_overhead(summary: Mapping[str, Any] | None) -> str:
    """把摘要渲染成报告单元格的紧凑字符串（decision_time_ms + status + $ 若已定价）。"""
    if not summary:
        return "unknown"
    t = summary.get("decision_time_ms")
    status = summary.get("status")
    usd = summary.get("usd")
    usd_range = summary.get("usd_range")

    if isinstance(t, Mapping):
        t_s = f"{t['lo']:g}–{t['hi']:g}ms"
    elif t is not None:
        t_s = f"{t:g}ms"
    else:
        t_s = "unknown"

    parts = [t_s]
    tag = _STATUS_TAG.get(status, status)
    if tag != "unknown":
        parts.append(tag)
    if usd is not None:
        parts.append(f"${usd:g}")
    elif usd_range is not None:
        parts.append(f"${usd_range[0]:g}–${usd_range[1]:g}")
    else:
        parts.append("未定价")
    return " / ".join(parts)


if __name__ == "__main__":  # pragma: no cover - 便于人工核对登记表
    cfg = load_config()
    for key, p in (cfg.get("algorithms") or {}).items():
        print(f"{key:12s} {format_overhead(summary(p, cfg=cfg))}")
