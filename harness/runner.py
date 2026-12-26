#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一 runner：一键「跑任意算法 → device_bank → 第 1/2 层 → 组内帕累托 + 单值度量」。

这是 issue #41 的「一键横评」执行体：对每个算法（一份 ``device_bank.jsonl`` step 行）
依次跑第 1 层（:mod:`analyze`）、第 2 层（:mod:`score`）、成本（:mod:`cost_model`，
CostSave **先扣 ``router_overhead``** 再画前沿）、延迟加权质量（L-DCG/Acc@1-L），再按
评测单元分组（:mod:`harness.units`），对每组画**组内**帕累托 + AIQ/hypervolume。

输入契约（``docs/横向可比性审视.md`` §C1/C3/C4）：

- ``algorithms``：``{算法 key: {unit, rows}}``——``rows`` 是 adapter 产出的 device_bank
  step 行（过 ``device_schema.json``）；「写 adapter + 产出一份 device_bank 行」即可入榜。
- ``answer_table``：T1 质量矩阵（可选；用于 routeability 门禁 + baseline 集，组内共同
  workload 上离线可算，不依赖任何算法）。
- ``cm`` / ``cost_kind``：成本折算模型（默认读 ``models.json``/``devices.json``；当前
  均为占位 → ``cost_kind="placeholder"``，如实标「相对值」不入真实 $ 主前沿）。

输出契约：``{routeability, units: {unit: {members, algorithms, pareto}}}`；分单元表头
渲染见 :mod:`harness.table`。**不做跨单元总排名**（跨单元只在表外定性描述）。
"""
from __future__ import annotations

import pathlib
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import analyze  # noqa: E402
import baselines  # noqa: E402
import cost_model  # noqa: E402
import routeability  # noqa: E402
import router_overhead  # noqa: E402
import score  # noqa: E402
from harness import metrics  # noqa: E402
from harness import units  # noqa: E402


@dataclass
class AlgorithmInput:
    """一个待入榜算法的输入：评测单元 + device_bank step 行（已加载）。"""

    unit: str
    rows: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 逐算法指标（纯函数，零硬编码）
# ---------------------------------------------------------------------------

def quality_metrics(rows: list[dict]) -> dict:
    """质量轴：RowPass / TrajPass（``correct is True``，``None`` 未判定不猜、不进分母）。

    RowPass = 单步 ``correct==True`` 占**已判定**步的比例；TrajPass = 一个 instance 内
    所有已判定步都通过的 instance 占比。报告 ``n_judged``/``n_total``（未判定如实标注）。
    无已判定步 → 各 rate 为 ``None``（缺失）。
    """
    n_total = len(rows)
    judged = [r for r in rows if r.get("correct") is not None]
    n_judged = len(judged)
    if n_judged == 0:
        return {
            "rowpass_rate": None, "rowpass_pass": 0, "rowpass_total": 0,
            "trajpass_rate": None, "trajpass_pass": 0, "trajpass_total": 0,
            "n_judged": 0, "n_total": n_total, "ci95": None,
        }
    rowpass_pass = sum(1 for r in judged if r.get("correct") is True)
    by_instance: dict[str, list[dict]] = defaultdict(list)
    for r in judged:
        iid = r.get("instance_id")
        if iid is not None:
            by_instance[iid].append(r)
    trajpass_pass = sum(
        1 for steps in by_instance.values()
        if all(s.get("correct") is True for s in steps)
    )
    trajpass_total = len(by_instance)
    ci95 = metrics.bootstrap_ci(
        [1.0 if r.get("correct") is True else 0.0 for r in judged]
    )
    return {
        "rowpass_rate": rowpass_pass / n_judged,
        "rowpass_pass": rowpass_pass,
        "rowpass_total": n_judged,
        "trajpass_rate": (trajpass_pass / trajpass_total) if trajpass_total else None,
        "trajpass_pass": trajpass_pass,
        "trajpass_total": trajpass_total,
        "n_judged": n_judged,
        "n_total": n_total,
        "ci95": ci95,
    }


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def cost_metrics(
    rows: list[dict],
    cm: dict | None = None,
    *,
    overhead_usd: float | None = None,
) -> dict:
    """成本轴（两行记账）：模型成本 / 净成本（+router_overhead）/ 净 CostSave。

    - ``overhead_usd`` = per-decision 决策自身开销 $（由 :mod:`router_overhead` 登记表
      折算，P0-3）。当 step 行自身带 ``router_overhead_usd``/``router_overhead``（
      answer_table 契约，per-step 粒度）时优先读它；否则回退到 ``overhead_usd``
      （per-decision 粒度，per-step/per-query/per-subtask 单元里一次决策 = 一步）。
    - ``net_cost_mean`` = 前沿成本轴 = 模型成本 + router_overhead（**未记 router_overhead
      的步按 0 计**，并用 ``router_overhead_recorded`` 计数如实标注「overhead 未记」，
      不把「没扣开销」冒充「省了」）；``net_cost_strict_mean`` = 仅统计「模型成本 +
      overhead 均可得」的步（低层 :func:`cost_model.net_cost_usd` 的严格口径）。
    - ``cost_save_gross_mean`` = gross CostSave（**未扣** router_overhead）。P0-2 起用
      真实 token 成本：``token_cost(target) − token_cost(actual)``（answer_table tokens ×
      云价，:func:`cost_model.model_token_cost_usd`），取代占位标量 ``score.cost_save``；
      target/actual 任一未定价 → 不计。**注**：仅 m0 有真实价（m1/m2 已下架）→ 该值多为
      0 或 None（无可比的更便宜替代，如实说明，不夸大为「路由省钱」）。
    - ``cost_save_net_mean`` = **先扣 router_overhead**（``cost_model.cost_save_net``）再入账。
      两者并列 = 「扣 vs 不扣」的 contrast，否则「路由优势」虚高（``docs/对话查漏补缺-2026-12-25.md`` P0）。
    - ``cm=None`` 时读默认成本模型（真实云价 + 端侧摊销/电费假设）。
    """
    cm = cost_model.load_cost_model() if cm is None else cm
    model_costs: list[float] = []
    overheads: list[float] = []
    net_strict: list[float] = []
    frontier_costs: list[float] = []
    gross_saves: list[float] = []
    cost_saves: list[float] = []
    overhead_recorded = 0
    for r in rows:
        mc = cost_model.model_cost_usd(r, cm)
        oh = cost_model.router_overhead_usd(r)
        if oh is None:
            oh = overhead_usd  # per-decision 登记表回退（per-step 行未落位时）
        if mc is not None:
            model_costs.append(mc)
        if oh is not None:
            overheads.append(oh)
            overhead_recorded += 1
        if mc is not None and oh is not None:
            net_strict.append(mc + oh)
        if mc is not None:
            frontier_costs.append(mc + (oh if oh is not None else 0.0))
        # 真实 token 成本 gross CostSave：target/actual 都用 answer_table tokens × 云价。
        actual = cost_model.model_token_cost_usd(
            r.get("selected_model_id") or r.get("model_id"),
            r.get("tokens_in"), r.get("tokens_out"), cm,
        )
        target = cost_model.model_token_cost_usd(
            r.get("target_model_id"), r.get("target_tokens_in"), r.get("target_tokens_out"), cm,
        )
        gross = (target - actual) if (target is not None and actual is not None) else None
        if gross is not None:
            gross_saves.append(gross)
        cs = cost_model.cost_save_net(gross, oh) if (gross is not None and oh is not None) else None
        if cs is not None:
            cost_saves.append(cs)
    return {
        "model_cost_mean": _mean(model_costs),
        "net_cost_mean": _mean(frontier_costs),
        "net_cost_strict_mean": _mean(net_strict),
        "cost_save_gross_mean": _mean(gross_saves),
        "cost_save_net_mean": _mean(cost_saves),
        "router_overhead_mean": _mean(overheads),
        "router_overhead_recorded": overhead_recorded,
        "n_model_cost": len(model_costs),
        "n_net_cost": len(frontier_costs),
        "n_cost_save_gross": len(gross_saves),
        "n_cost_save_net": len(cost_saves),
    }


def latency_metrics(rows: list[dict]) -> dict:
    """延迟轴：端到端墙钟 ``seconds``（口径 + 实测/估算标记，``docs/三轴对比-质量成本延迟.md`` §3）。

    只报可得的裸 ``seconds`` 均值 + 实测步数；标称 Eq.1 延迟（静态谱）由调用方按需查
    ``constants.nominal_latency_ms``（当前占位 → None）。
    """
    all_seconds = [float(r["seconds"]) for r in rows if r.get("seconds") is not None]
    measured = [
        float(r["seconds"]) for r in rows
        if r.get("latency_measured") is True and r.get("seconds") is not None
    ]
    return {
        "mean_seconds": _mean(all_seconds),
        "mean_measured_seconds": _mean(measured),
        "n_latency": len(all_seconds),
        "n_measured": len(measured),
        "latency_measured_any": any(bool(r.get("latency_measured")) for r in rows),
    }


def latency_weighted_metrics(
    rows: list[dict],
    scenario_latencies: Mapping[str, Iterable[float | None]] | None = None,
) -> dict:
    """延迟加权质量：L-DCG / Acc@1-L（RouterWorld Eq.3 的 ``ℓ_min/ℓ_m*`` 加权）。

    每步是一个路由决策：``selected_latency`` = 该步 ``seconds``（仅实测步），
    ``candidate_latencies`` = 该步 scenario 的全部候选延迟（可选注入 ``scenario_latencies``；
    缺省无候选数据 → ``latency_ratio=1``，不折扣，如实说明）。``rank`` 取 step 行的可选
    ``rank`` 字段（pick-one 默认 1）。
    """
    scenario_latencies = scenario_latencies or {}
    decisions: list[tuple[Any, Any, Any]] = []
    for r in rows:
        correct = r.get("correct")
        sel = float(r["seconds"]) if (r.get("latency_measured") is True and r.get("seconds") is not None) else None
        cands = list(scenario_latencies.get(r.get("scenario_id"), []))
        ratio = metrics.latency_ratio(sel, cands) if sel is not None else None
        rank = r.get("rank") if isinstance(r.get("rank"), int) and r.get("rank") >= 1 else 1
        decisions.append((correct, ratio, rank))
    l_dcg_score, l_dcg_n = metrics.l_dcg(decisions)
    acc_score, acc_n = metrics.acc_at_1_l([(c, r) for c, r, _ in decisions])
    return {
        "l_dcg": {"score": l_dcg_score, "n": l_dcg_n},
        "acc_at_1_l": {"score": acc_score, "n": acc_n},
    }


def evaluate_algorithm(
    key: str,
    unit: str,
    rows: list[dict],
    *,
    cm: dict | None = None,
    scenario_latencies: Mapping[str, Iterable[float | None]] | None = None,
    overhead: dict | None = None,
) -> dict:
    """一个算法 → 第 1/2 层 + 质量/成本/延迟 + L-DCG 的完整打分。

    返回 dict：``key/name/unit/paradigm/decision_semantics/verdict/note``（来自
    :mod:`harness.units` 归类）+ ``n_steps/n_instances`` + ``layer1/layer2`` +
    ``quality/cost/latency/l_dcg/acc_at_1_l`` + ``overhead``（决策自身开销登记摘要，
    P0-3，:mod:`router_overhead`）。

    ``overhead`` 参数：per-decision 决策开销登记 dict（覆盖 ``router_overhead.json``
    登记表）；``None`` 时按 ``key`` 从登记表读取（未知 key → unknown，不编造）。
    """
    profile = units.profile_by_key(key)
    oh_profile = overhead if overhead is not None else router_overhead.profile(key)
    oh_summary = router_overhead.summary(oh_profile)
    layer2 = score.score(rows)  # 同模型退化 → None（如实标注）
    lw = latency_weighted_metrics(rows, scenario_latencies)
    return {
        "key": key,
        "name": profile.name if profile else key,
        "unit": unit,
        "paradigm": profile.paradigm if profile else "?",
        "decision_semantics": profile.decision_semantics if profile else "?",
        "verdict": profile.verdict if profile else units.VERDICT_REFERENCE,
        "note": profile.note if profile else "",
        "n_steps": len(rows),
        "n_instances": len({r.get("instance_id") for r in rows if r.get("instance_id") is not None}),
        "layer1": analyze.analyze(rows),
        "layer2": layer2,
        "quality": quality_metrics(rows),
        "cost": cost_metrics(rows, cm, overhead_usd=oh_summary["usd"]),
        "latency": latency_metrics(rows),
        "l_dcg": lw["l_dcg"],
        "acc_at_1_l": lw["acc_at_1_l"],
        "overhead": oh_summary,
    }


# ---------------------------------------------------------------------------
# 组内帕累托 + 单值度量
# ---------------------------------------------------------------------------

def _pareto(unit_results: list[dict]) -> dict:
    """组内帕累托：非支配点集 + AIQ + hypervolume（仅对「质量、成本均可得」的点）。"""
    pts: list[dict] = []
    for res in unit_results:
        q = res["quality"]["rowpass_rate"]
        c = res["cost"]["net_cost_mean"]
        if q is not None and c is not None:
            pts.append({"algorithm": res["key"], "quality": q, "cost": c})
    if not pts:
        return {
            "points": [], "frontier": [], "aiq": None,
            "hypervolume": None, "hypervolume_reference": None,
        }
    coords = [(p["quality"], p["cost"]) for p in pts]
    front_idx = {i for i, _ in metrics.pareto_front(coords, (True, False))}
    for i, p in enumerate(pts):
        p["on_frontier"] = i in front_idx
    max_cost = max(p["cost"] for p in pts)
    return {
        "points": pts,
        "frontier": [p for i, p in enumerate(pts) if i in front_idx],
        "aiq": metrics.aiq(coords),
        "hypervolume": metrics.hypervolume(coords, (0.0, max_cost)),
        "hypervolume_reference": [0.0, max_cost],
    }


def _normalize_answer_table(answer_table: Any, split: str) -> dict | None:
    """读/归一 answer_table（文件路径 / ``{meta, table}`` / 裸表）并按 split 过滤。"""
    if answer_table is None:
        return None
    if isinstance(answer_table, (str, pathlib.Path)):
        table, meta = routeability.load_answer_table(answer_table)
    elif (
        isinstance(answer_table, dict)
        and isinstance(answer_table.get("table"), dict)
        and isinstance(answer_table.get("meta"), dict)
    ):
        table, meta = answer_table["table"], answer_table["meta"]
    else:
        table, meta = answer_table, None
    return routeability.select_split(table, meta, split)


def run(
    algorithms: Mapping[str, AlgorithmInput],
    *,
    answer_table: Any = None,
    split: str = "test",
    headroom_threshold: float = 0.05,
    margin: float = 0.0,
    cm: dict | None = None,
    scenario_latencies: Mapping[str, Iterable[float | None]] | None = None,
) -> dict:
    """一键横评：逐算法打分 → 按单元分组 → 组内帕累托 + routeability 门禁。

    返回：
      {
        "routeability": {...} | None,   # 组内共同 workload 的门禁 + baseline 集（若给 answer_table）
        "units": {unit: {"members": [...], "algorithms": [...], "pareto": {...}}},
      }

    ``routeability`` 报告顺序固定：先门禁（headroom）→ 再 baseline 集增益（vs SBS），
    见 :func:`baselines.evaluate`。**不产跨单元总排名**。
    """
    results = {
        key: evaluate_algorithm(key, spec.unit, spec.rows, cm=cm, scenario_latencies=scenario_latencies)
        for key, spec in algorithms.items()
    }

    gate = None
    table = _normalize_answer_table(answer_table, split)
    if table is not None:
        gate = baselines.evaluate(table, headroom_threshold, margin)

    grouped: dict[str, list[dict]] = defaultdict(list)
    for res in results.values():
        grouped[res["unit"]].append(res)

    units_report: dict[str, dict] = {}
    for unit in units.UNITS:
        members = units.profiles_by_unit(unit)
        unit_results = grouped.get(unit, [])
        units_report[unit] = {
            "members": [m.name for m in members],
            "algorithms": unit_results,
            "pareto": _pareto(unit_results),
        }

    return {"routeability": gate, "units": units_report}
