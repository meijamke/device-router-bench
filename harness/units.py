#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测单元（决策单元）登记：14 算法 → 7 单元 + 范式 / 决策语义 / 判决档。

依据 ``docs/横向可比性审视.md`` §0.2（7 单元 + 14 算法归类总表）、§1.1（逐算法
决策语义子类）、§4 C0（组内真比 / 参考 / gate 分档）：

- **第一级分类 = 评测单元（决策单元）**：per-query / per-step / per-request /
  per-subtask / per-patch / service / 理论。跨单元不做总排名，只定性描述。
- **singleton 组**（per-request / per-patch / service / 理论）不产 leaderboard，
  只出「描述 + 对 oracle 比 / gate」单页。
- **判决档（verdict）**：``真比``（组内可直接同轴比）、``参考``（需折算/对 oracle 比
  后作对照）、``gate``（只作可行性门禁，不进排名）。

本模块是「评测单元分类」的登记表（数据层），与解耦红线无关——不含任何具体
设备名/型号名，只含 12 篇 baseline 论文的算法名与评测单元归类（``docs/`` 事实）。
"""
from __future__ import annotations

from dataclasses import dataclass

# 7 个评测单元（决策单元）的固定顺序（分单元表头按此顺序出表）。
UNITS: tuple[str, ...] = (
    "per-query",
    "per-step",
    "per-request",
    "per-subtask",
    "per-patch",
    "service",
    "theory",
)

# singleton 组：组内只有 1 个成员或只有 gate，不产 leaderboard。
SINGLETON_UNITS: frozenset[str] = frozenset(
    {"per-request", "per-patch", "service", "theory"}
)

# 判决档枚举（组内真比 / 参考 / gate）。
VERDICT_COMPARABLE = "真比"
VERDICT_REFERENCE = "参考"
VERDICT_GATE = "gate"


@dataclass(frozen=True, slots=True)
class AlgorithmProfile:
    """一个路由算法的评测单元归类（决策单元 + 范式 + 决策语义子类 + 判决档）。

    ``key`` = 小写 adapter 名（如 ``agentrouter``/``edgerouter``），供 harness 的
    ``algorithms`` 配置键对齐；``name`` = 论文规范名（表头展示）；``unit`` ∈
    ``UNITS``；``paradigm`` = 路由范式（pick-one / ranking / 委派 / cascade / gate）；
    ``decision_semantics`` = 组内决策语义子类（如 ranking、cascade + defer-human）；
    ``verdict`` ∈ {真比, 参考, gate}；``note`` = 折算/对齐说明（如实标注缺项）。
    """

    key: str
    name: str
    unit: str
    paradigm: str
    decision_semantics: str
    verdict: str
    note: str = ""


# 14 算法归类（docs/横向可比性审视.md §0.2 + §1.1 + C0）。
ALGORITHMS: tuple[AlgorithmProfile, ...] = (
    # ---- per-query（4）--------------------------------------------------------
    AlgorithmProfile(
        "hybrid-llm", "Hybrid-LLM", "per-query", "pick-one",
        "pick-one（cascade 阈值门）", VERDICT_COMPARABLE,
        "补数据/口径后同轴比（质量 BART score、成本无量纲占比待折算 $）",
    ),
    AlgorithmProfile(
        "self-ref", "Self-REF", "per-query", "pick-one + abstain",
        "pick-one + abstain", VERDICT_REFERENCE,
        "abstain 三态需折算进二值 correct 轴后作对照",
    ),
    AlgorithmProfile(
        "consroute", "ConsRoute", "per-query", "pick-one",
        "pick-one", VERDICT_COMPARABLE,
        "成本 = 激活参数×token（相对值，不入主前沿）",
    ),
    AlgorithmProfile(
        "hybridinfer", "HybridInfer", "per-query", "pick-one",
        "pick-one", VERDICT_COMPARABLE,
        "成本 USD-query 可直接进 $ 主轴",
    ),
    # ---- per-step（4）---------------------------------------------------------
    AlgorithmProfile(
        "hera", "Hera", "per-step", "pick-one",
        "pick-one（二值 device/cloud）", VERDICT_COMPARABLE,
        "二值是「多设备多模型矩阵」的退化，需扩展为多端点输出",
    ),
    AlgorithmProfile(
        "agentrouter", "AgentRouter", "per-step", "ranking",
        "ranking（两层排序）", VERDICT_REFERENCE,
        "ranking 需折算成「选中模型正确率」后同轴比",
    ),
    AlgorithmProfile(
        "edgerouter", "EdgeRouter", "per-step", "pick-one",
        "pick-one（+fallback）", VERDICT_COMPARABLE,
        "同模型 ⇒ 第 2 层退化；上云率是唯一落地成本语义",
    ),
    AlgorithmProfile(
        "babr", "BABR", "per-step", "cascade + defer-human",
        "cascade + defer-human", VERDICT_REFERENCE,
        "defer-human 需定 defer 成本 h 后同轴比",
    ),
    # ---- per-request（1，singleton）--------------------------------------------
    AlgorithmProfile(
        "pro-router", "Pro-Router", "per-request", "cascade",
        "cascade（升级）+ pick-one tier", VERDICT_REFERENCE,
        "singleton：只描述 + 对 oracle 比，不进排名",
    ),
    # ---- per-subtask（2）--------------------------------------------------------
    AlgorithmProfile(
        "rsi-router", "RSI-Router", "per-subtask", "pick-one",
        "pick-one（子任务粒度）", VERDICT_COMPARABLE,
        "注入规则跑能力上限对照",
    ),
    AlgorithmProfile(
        "delegent", "Delegent", "per-subtask", "委派",
        "委派（确定性角色映射）", VERDICT_REFERENCE,
        "harness 非 learned，无路由信号可评",
    ),
    # ---- per-patch（1，singleton）-----------------------------------------------
    AlgorithmProfile(
        "structure-aware-uncertainty", "Structure-Aware-Uncertainty", "per-patch",
        "pick-one", "pick-one（风险 gate）", VERDICT_REFERENCE,
        "singleton：只描述 + 对 oracle 比，不进排名",
    ),
    # ---- service（1，singleton）-------------------------------------------------
    AlgorithmProfile(
        "pace", "PACE", "service", "cascade",
        "cascade（服务级：cache/检索/LLM）", VERDICT_REFERENCE,
        "singleton：只描述（延迟轴代表性对照），不进排名",
    ),
    # ---- theory（1，singleton，gate）---------------------------------------------
    AlgorithmProfile(
        "feasibility-condition", "Feasibility-Condition", "theory", "gate",
        "可行性 gate（κ < 1 − e_q）", VERDICT_GATE,
        "position paper，无实现/数据，只作可行性 gate 对照",
    ),
)


def profile_by_key(key: str) -> AlgorithmProfile | None:
    """按小写 adapter 名查归类（``agentrouter`` → AgentRouter profile）。"""
    key = (key or "").strip().lower()
    for p in ALGORITHMS:
        if p.key == key:
            return p
    return None


def profiles_by_unit(unit: str) -> tuple[AlgorithmProfile, ...]:
    """某评测单元的全部成员（按登记顺序）。"""
    return tuple(p for p in ALGORITHMS if p.unit == unit)


def unit_names() -> tuple[str, ...]:
    """评测单元固定顺序（分单元表头按此出表）。"""
    return UNITS
