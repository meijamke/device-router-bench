#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成本模型：统一折算 + 两行记账（模型成本 vs router_overhead）。

落地 T4（issue #40）与 ``docs/LLMRouterBench经验-端侧统一评测.md`` C.2(4) 的成本契约：

    cost(step) = is_cloud
      ? price_usd_per_mtok × tokens                      # 上云步：API $（云端模型价）
      : amort_usd_per_s × seconds + wh_per_s × seconds   # 端侧步：设备摊销 + 电费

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
调用方可显式传 ``cost_model`` 覆盖（便于测试与「可配置计算」）。**当前所有现值为
占位**（``price_usd_per_mtok`` 是占位相对值、``amort_usd_per_s``/``wh_per_s`` 为
null=未定价），不假装已定价——见各配置 ``_comment`` 与本模块 docstring。
"""
from __future__ import annotations

import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402

# price_usd_per_mtok 的计价单位是「美元 / 百万 token」。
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
        "note": "货币主轴，直接折算（本仓 price_usd_per_mtok）",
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
    """``cost_model[model_id|device_id] = { price_usd_per_mtok | amort_usd_per_s, wh_per_s }``。

    从 ``models.json``（云侧单价）与 ``devices.json``（端侧摊销/电费）派生。
    key 用 ``model_id``（云）或 ``device_id``（端）；二者命名空间不重叠（``m?``/``d?``），
    故可放同一 dict。值为 ``None`` 表示「未定价占位」，无法折算 $（标相对值）。
    """
    cm: dict = {}
    for m in C.load_models():
        cm[m["model_id"]] = {"price_usd_per_mtok": m.get("price_usd_per_mtok")}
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


def cloud_cost_usd(tokens, price_usd_per_mtok) -> float | None:
    """上云步 API $ = ``price_usd_per_mtok × tokens``。

    ``tokens`` 以单个 token 计（in+out 合计）；``price_usd_per_mtok`` 按每百万 token
    计价。任一缺失/未定价 → None（无法折算）。
    """
    tokens = _num(tokens)
    price = _num(price_usd_per_mtok)
    if tokens is None or price is None:
        return None
    return price * (tokens / TOKENS_PER_MTOK)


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


def model_cost_usd(
    step: dict,
    cm: dict | None = None,
    *,
    tokens=None,
    cloud_price_usd_per_mtok=None,
) -> float | None:
    """两行记账之「模型成本」：模型回答本身的 $（不含路由自身开销）。

    ``step`` 至少含 ``is_cloud`` / ``device_id`` / ``seconds``。

    - 上云步（``is_cloud`` 为真）：``price_usd_per_mtok × tokens``。云步
      ``device_id``/``model_id`` 为 null（``device_schema.json`` allOf），云模型单价用
      ``cloud_price_usd_per_mtok`` 显式给出；若 ``step`` 带 ``model_id``（扩展 schema），
      则从 ``cm`` 取该模型单价。
    - 端侧步：``amort_usd_per_s × seconds + wh_per_s × seconds``，摊销/电费从
      ``cm[device_id]`` 取。

    任一成本未知/未定价 → None（无法折算 $）。
    """
    cm = load_cost_model() if cm is None else cm
    if step.get("is_cloud"):
        price = _num(cloud_price_usd_per_mtok)
        if price is None:
            m = step.get("model_id")
            entry = cm.get(m) if m else None
            price = _num(entry.get("price_usd_per_mtok")) if entry else None
        return cloud_cost_usd(tokens, price)
    d = step.get("device_id")
    entry = cm.get(d) if d else None
    if entry is None:
        return None
    return device_cost_usd(
        step.get("seconds"), entry.get("amort_usd_per_s"), entry.get("wh_per_s")
    )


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
    tokens=None,
    cloud_price_usd_per_mtok=None,
) -> float | None:
    """一步净成本（$）= 模型成本 + router_overhead（两行记账合计）。

    模型成本或 router_overhead 任一未知 → None（不猜；router_overhead 未记录时
    本函数不会悄悄按 0 计，调用方应如实标注「未记」）。
    """
    mc = model_cost_usd(
        step, cm, tokens=tokens, cloud_price_usd_per_mtok=cloud_price_usd_per_mtok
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
