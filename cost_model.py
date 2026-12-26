#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成本模型：统一折算 + 两行记账（模型成本 vs router_overhead）。

落地 T4（issue #40）与 ``docs/LLMRouterBench经验-端侧统一评测.md`` C.2(4) 的成本契约：

    cost(step) = is_cloud
      ? tokens_in/1M × price_usd_per_mtok_in + tokens_out/1M × price_usd_per_mtok_out   # 上云步：API $（输入/输出分开）
      : amort_usd_per_s × seconds + wh_per_s × seconds                                    # 端侧步：设备摊销 + 电费

两行记账（``docs/对话查漏补缺-2026-12-25.md`` P0 之一）：
    net_cost(step) = model_cost(step) + router_overhead(step)

  - ``model_cost``      = 模型回答本身的成本（上云 = API $；端侧 = 摊销 + 电费）。
  - ``router_overhead`` = 路由决策自身开销（决策的 token / 延迟 / 算力），必须从
                          CostSave 里扣除，否则「路由优势」虚高（Eval-Escalation 的
                          5 种自欺之一）。

8 种成本口径（``docs/评估12算法-缺口审视.md`` G8）的 $ 折算判定：
  - 可直接进 $ 主轴：``$-token`` / ``USD-query``；
  - 有 GPU 租赁价可折算（需补单价）：``GPU-hours`` / ``GPU-seconds``；
  - 无法折算 $，如实标「相对值」不入主前沿：``占比`` / ``云调用次数`` /
    ``激活参数×token`` / ``κ``。

纯函数、零硬编码：单价/摊销/电费全走配置（``models.json`` / ``devices.json``），
调用方可显式传 ``cost_model`` 覆盖（便于测试与「可配置计算」）。P0-2 后：云价
``price_usd_per_mtok_in/out`` 为真实官方价（m0=DeepSeek-V4.1-Flash；m1/m2=Qwen2.5
系列已下架→null）；端侧 ``amort_usd_per_s``/``wh_per_s`` 为可配置假设（标 assumption）。
未定价 → None，不编造。
"""
from __future__ import annotations

import pathlib
import sys
from collections.abc import Mapping

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402

# price_usd_per_mtok_in / price_usd_per_mtok_out 的计价单位都是「美元 / 百万 token」。
TOKENS_PER_MTOK = 1_000_000.0


# ---------------------------------------------------------------------------
# 8 种成本口径 → 能否折算进 $ 主轴
# ---------------------------------------------------------------------------

COST_DIMENSIONS: tuple[dict, ...] = (
    {
        "key": "ratio",
        "name": "占比",
        "unit": "无量纲",
        "dollar_convertible": False,
        "note": "路由到小模型/某端的占比（Hybrid-LLM），相对值，不入主前沿",
    },
    {
        "key": "gpu_hours",
        "name": "GPU-hours",
        "unit": "GPU·h",
        "dollar_convertible": True,
        "note": "有 GPU 租赁价（$/h）可折算 $（需补单价）",
    },
    {
        "key": "cloud_calls",
        "name": "云调用次数",
        "unit": "次",
        "dollar_convertible": False,
        "note": "计数语义（Hera RL 成本），相对值，不入主前沿",
    },
    {
        "key": "activated_params_x_token",
        "name": "激活参数×token",
        "unit": "param·token",
        "dollar_convertible": False,
        "note": "算力（FLOPs 近似，ConsRoute），非货币，相对值",
    },
    {
        "key": "gpu_seconds",
        "name": "GPU-seconds",
        "unit": "GPU·s",
        "dollar_convertible": True,
        "note": "有 GPU 租赁价（$/s）可折算 $（BABR 的 A10 按 $0.203/h 折算，需补单价）",
    },
    {
        "key": "usd_per_token",
        "name": "$-token",
        "unit": "USD/token",
        "dollar_convertible": True,
        "note": "货币主轴，直接折算（本仓 price_usd_per_mtok_in/out）",
    },
    {
        "key": "usd_per_query",
        "name": "USD-query",
        "unit": "USD/query",
        "dollar_convertible": True,
        "note": "货币主轴，直接折算（HybridInfer）",
    },
    {
        "key": "kappa",
        "name": "κ",
        "unit": "无量纲",
        "dollar_convertible": False,
        "note": "抽象边际成本（Feasibility-Condition 可行性 gate 参数），相对值",
    },
)


def dollar_convertible_dimensions() -> list[str]:
    """可直接（或补 GPU 单价后）折算进 $ 主轴的 8 种口径名。"""
    return [d["name"] for d in COST_DIMENSIONS if d["dollar_convertible"]]


def relative_dimensions() -> list[str]:
    """无法折算 $、必须标「相对值」不入主前沿的 8 种口径名。"""
    return [d["name"] for d in COST_DIMENSIONS if not d["dollar_convertible"]]


# ---------------------------------------------------------------------------
# cost_model 视图（model_id | device_id → 成本参数）
# ---------------------------------------------------------------------------

def load_cost_model() -> dict:
    """``cost_model[model_id|device_id] = { price_usd_per_mtok_in/out | amort_usd_per_s, wh_per_s }``。

    从 ``models.json``（云侧单价，输入/输出分开）与 ``devices.json``（端侧摊销/电费）派生。
    key 用 ``model_id``（云）或 ``device_id``（端）；二者命名空间不重叠（``m?``/``d?``），
    故可放同一 dict。值为 ``None`` 表示「未定价/已下架」，无法折算 $（标相对值，不编造）。
    """
    cm: dict = {}
    for m in C.load_models():
        cm[m["model_id"]] = {
            "price_usd_per_mtok_in": m.get("price_usd_per_mtok_in"),
            "price_usd_per_mtok_out": m.get("price_usd_per_mtok_out"),
        }
    for d in C.load_devices():
        cm[d["device_id"]] = {
            "amort_usd_per_s": d.get("amort_usd_per_s"),
            "wh_per_s": d.get("wh_per_s"),
        }
    return cm


# ---------------------------------------------------------------------------
# 统一折算公式
# ---------------------------------------------------------------------------

def _num(v):
    """非 bool 的数值 → 自身，否则 None（bool 是 int 子类，排除掉）。"""
    if isinstance(v, bool):
        return None
    return v if isinstance(v, (int, float)) else None


def cloud_cost_usd(tokens_in, tokens_out, price_usd_per_mtok_in, price_usd_per_mtok_out) -> float | None:
    """上云步 API $ = ``tokens_in/1M × price_in + tokens_out/1M × price_out``（输入/输出分开）。

    计价单位：``price_usd_per_mtok_in`` / ``price_usd_per_mtok_out`` 均为「美元 / 百万 token」。
    任一缺失/未定价 → None（无法折算，不编造）。
    """
    tin = _num(tokens_in)
    tout = _num(tokens_out)
    pin = _num(price_usd_per_mtok_in)
    pout = _num(price_usd_per_mtok_out)
    if tin is None or tout is None or pin is None or pout is None:
        return None
    return pin * (tin / TOKENS_PER_MTOK) + pout * (tout / TOKENS_PER_MTOK)


def device_cost_usd(seconds, amort_usd_per_s, wh_per_s) -> float | None:
    """端侧步 $ = 设备摊销 + 电费 = ``(amort_usd_per_s + wh_per_s) × seconds``。

    任一缺失/未定价（null）→ None（无法折算，如实标「相对值」）。
    """
    seconds = _num(seconds)
    amort = _num(amort_usd_per_s)
    wh = _num(wh_per_s)
    if seconds is None or amort is None or wh is None:
        return None
    return (amort + wh) * seconds


def amort_usd_per_s(device_cost_usd, lifespan_years, utilization) -> float | None:
    """设备摊销单价（$/s）= ``device_cost_usd / (lifespan_years × 365.25 × 24 × 3600 × utilization)``。

    P0-2 端侧成本假设公式（devices.json ``_assumptions.formulas.amort_usd_per_s``）。
    任一参数缺失/非数值 → None（不编造）。
    """
    cost = _num(device_cost_usd)
    years = _num(lifespan_years)
    util = _num(utilization)
    if cost is None or years is None or util is None or years <= 0 or util <= 0:
        return None
    seconds = years * 365.25 * 24 * 3600
    return cost / (seconds * util)


def wh_per_s(power_w, electricity_usd_per_kwh) -> float | None:
    """电费单价（$/s）= ``power_w / 1000 × electricity_usd_per_kwh / 3600``。

    P0-2 端侧成本假设公式（devices.json ``_assumptions.formulas.wh_per_s``）。
    任一参数缺失/非数值 → None（不编造）。
    """
    power = _num(power_w)
    price = _num(electricity_usd_per_kwh)
    if power is None or price is None:
        return None
    return (power / 1000.0) * price / 3600.0


def model_cost_usd(
    step: dict,
    cm: dict | None = None,
    *,
    tokens_in=None,
    tokens_out=None,
    cloud_price_usd_per_mtok_in=None,
    cloud_price_usd_per_mtok_out=None,
) -> float | None:
    """两行记账之「模型成本」：模型回答本身的 $（不含路由自身开销）。

    ``step`` 至少含 ``is_cloud`` / ``device_id`` / ``seconds``。

    - 上云步（``is_cloud`` 为真）：``tokens_in/1M × price_in + tokens_out/1M × price_out``
      （输入/输出分开）。tokens 优先取显式 ``tokens_in``/``tokens_out``，否则读
      ``step["tokens_in"]``/``step["tokens_out"]``（answer_table join 回填）；单价优先取
      显式 ``cloud_price_usd_per_mtok_in/out``，否则按 ``step["model_id"]``（或云步折算的
      ``step["selected_model_id"]``）从 ``cm`` 取。任一未定价（null）→ None。
    - 端侧步：``amort_usd_per_s × seconds + wh_per_s × seconds``，摊销/电费从
      ``cm[device_id]`` 取。

    任一成本未知/未定价 → None（无法折算 $）。
    """
    cm = load_cost_model() if cm is None else cm
    if step.get("is_cloud"):
        tin = _num(tokens_in) if tokens_in is not None else _num(step.get("tokens_in"))
        tout = _num(tokens_out) if tokens_out is not None else _num(step.get("tokens_out"))
        pin = _num(cloud_price_usd_per_mtok_in)
        pout = _num(cloud_price_usd_per_mtok_out)
        if pin is None or pout is None:
            m = step.get("model_id") or step.get("selected_model_id")
            entry = cm.get(m) if m else None
            if entry is not None:
                if pin is None:
                    pin = _num(entry.get("price_usd_per_mtok_in"))
                if pout is None:
                    pout = _num(entry.get("price_usd_per_mtok_out"))
        return cloud_cost_usd(tin, tout, pin, pout)
    d = step.get("device_id")
    entry = cm.get(d) if d else None
    if entry is None:
        return None
    return device_cost_usd(
        step.get("seconds"), entry.get("amort_usd_per_s"), entry.get("wh_per_s")
    )


def model_token_cost_usd(model_id, tokens_in, tokens_out, cm: dict | None = None) -> float | None:
    """某云模型跑 ``tokens_in``/``tokens_out`` 的 API 成本（$）——CostSave target/actual 两侧通用。

    ``model_id`` 缺失 / 未定价（如 m1/m2 已下架标 null）→ None（不编造）。
    这是「用 answer_table tokens 折算云模型成本」的最小算子，供 harness CostSave 用。
    """
    cm = load_cost_model() if cm is None else cm
    if not model_id:
        return None
    entry = cm.get(model_id)
    if entry is None:
        return None
    return cloud_cost_usd(
        tokens_in, tokens_out,
        entry.get("price_usd_per_mtok_in"), entry.get("price_usd_per_mtok_out"),
    )


def cheapest_correct_model(
    cells: dict | None,
    cm: dict | None = None,
    quant: str = "fp16",
) -> tuple[str, int, int] | None:
    """从 answer_table 某 prefix 的单元格里选「最便宜且 correct==True」的云模型。

    ``cells`` = ``{model_id: {correct, tokens_in, tokens_out}}`` 或带 quant 维度
    ``{model_id: {quant_id: {correct, tokens_in, tokens_out}}}``。候选 = correct is True
    且云价非 null（已下架/未定价跳过，不编造）；按 token 成本取最低者（并列取 model_id
    字典序最小，确定性）。返回 ``(model_id, tokens_in, tokens_out)``；无候选 → None。

    这是 CostSave 的 target（最便宜且够用）在真实 token 成本下的选择算子，供
    :mod:`perstep_align` / :mod:`perquery_align` / :mod:`persubtask_align` 的 join 用。
    """
    cm = load_cost_model() if cm is None else cm
    best: tuple[float, str, int, int] | None = None
    for model_id, cell in (cells or {}).items():
        c = cell
        if isinstance(c, Mapping) and "correct" not in c:
            c = c.get(quant)
        if not isinstance(c, Mapping):
            continue
        if c.get("correct") is not True:
            continue
        cost = model_token_cost_usd(model_id, c.get("tokens_in"), c.get("tokens_out"), cm)
        if cost is None:
            continue
        cand = (cost, str(model_id), c.get("tokens_in"), c.get("tokens_out"))
        if best is None or (cand[0], cand[1]) < (best[0], best[1]):
            best = cand
    if best is None:
        return None
    return (best[1], best[2], best[3])


# ---------------------------------------------------------------------------
# 两行记账 + 净 CostSave
# ---------------------------------------------------------------------------

def router_overhead_usd(step: dict) -> float | None:
    """两行记账之「router_overhead」：路由决策自身开销（$）。

    落地 answer_table 契约新增的 ``router_overhead`` 落位字段（单位 $）。优先读
    ``step["router_overhead_usd"]``；也接受 dict 形态 ``step["router_overhead"]["usd"]``
    （该 dict 可附带 ``tokens``/``seconds``/``compute`` 作诊断）。未记录 → None
    （调用方如实标「未记」，不假设为 0，避免把「没扣开销」当「省了」）。
    """
    v = step.get("router_overhead_usd")
    if v is None and isinstance(step.get("router_overhead"), dict):
        v = step["router_overhead"].get("usd")
    return _num(v)


def net_cost_usd(
    step: dict,
    cm: dict | None = None,
    *,
    tokens_in=None,
    tokens_out=None,
    cloud_price_usd_per_mtok_in=None,
    cloud_price_usd_per_mtok_out=None,
) -> float | None:
    """一步净成本（$）= 模型成本 + router_overhead（两行记账合计）。

    模型成本或 router_overhead 任一未知 → None（不猜；router_overhead 未记录时
    本函数不会悄悄按 0 计，调用方应如实标注「未记」）。
    """
    mc = model_cost_usd(
        step, cm,
        tokens_in=tokens_in, tokens_out=tokens_out,
        cloud_price_usd_per_mtok_in=cloud_price_usd_per_mtok_in,
        cloud_price_usd_per_mtok_out=cloud_price_usd_per_mtok_out,
    )
    if mc is None:
        return None
    oh = router_overhead_usd(step)
    if oh is None:
        return None
    return mc + oh


def cost_save_net(gross_model_saving, router_overhead) -> float | None:
    """净 CostSave = 模型成本节约 − router_overhead（$）。

    两行记账的落点：CostSave 必须**先扣路由自身开销**再判「省没省」，否则「路由优势」
    虚高（Eval-Escalation 的 5 种自欺之一）。这是 T5 画帕累托前沿前必须套用的算子。

    - ``gross_model_saving`` = ``成本(target) − 成本(actual)``（``score.cost_save`` 的
      模型成本差，或统一折算后的模型成本差）。
    - ``router_overhead`` = ``router_overhead_usd(step)``（$）。

    任一为 None → None（不猜、不算，避免把「没扣开销」当「省了」）。
    """
    g = _num(gross_model_saving)
    oh = _num(router_overhead)
    if g is None or oh is None:
        return None
    return g - oh
