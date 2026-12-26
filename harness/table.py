#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分单元表头（C5）渲染：per-query / per-step / … 各自一张表，不做跨单元总排名。

依据 ``docs/横向可比性审视.md`` §C5 的固定列：

    algorithm / paradigm / 决策语义 / dataset / quality / cost / latency /
    routeability / verdict

- 任何缺项如实写「缺失 / 相对值 / N/A」，不猜、不跨单元排名。
- singleton 组（per-request / per-patch / service / theory）不产 leaderboard，
  只出「描述 + 对 oracle 比 / gate」单页（§5.3）。
- ``routeability``（headroom + 判决）是组内共同 workload 的共享性质，随表头一起报
  （先门禁、后增益，见 :mod:`harness.runner`），不属于任何一个具体算法。

渲染器零硬编码：单元名/列名/判决档全部走 :mod:`harness.units` 登记表；数值只在
显示层格式化，原始数值保留在 runner 返回的结构化 dict 里。
"""
from __future__ import annotations

import pathlib
import sys
from typing import Any, Mapping

BASE = pathlib.Path(__file__).resolve().parent
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import router_overhead  # noqa: E402

from harness import units


def _fmt(v: Any, nd: int = 4, missing: str = "缺失") -> str:
    """数值/None 的显示格式化：None → ``missing``；float → 保留 ``nd`` 位有效数字。"""
    if v is None:
        return missing
    if isinstance(v, float):
        return f"{v:.{nd}g}"
    if isinstance(v, bool):
        return "实测" if v else "估算"
    return str(v)


def _quality_cell(result: Mapping[str, Any] | None) -> str:
    if result is None:
        return "缺失"
    q = result.get("quality") or {}
    rp = q.get("rowpass_rate")
    tp = q.get("trajpass_rate")
    if rp is None:
        return "缺失（未判定）"
    rp_s = f"{rp:.4g}"
    tp_s = f"{tp:.4g}" if tp is not None else "N/A"
    return f"{rp_s} / {tp_s}"


def _overhead_cell(result: Mapping[str, Any] | None) -> str:
    """router_overhead 单元格：决策时间(ms)/status/$（若已定价），P0-3 登记摘要。"""
    if result is None:
        return "缺失"
    return router_overhead.format_overhead(result.get("overhead"))


def _cost_cell(result: Mapping[str, Any] | None) -> str:
    """成本单元格：模型成本 / router_overhead / net（三行/三列）+ gross→net CostSave。

    两行记账（T4/P0-3）：``net = 模型成本 + router_overhead``；CostSave 先扣
    ``router_overhead`` 再判（gross → net 的 contrast）。当前占位价 → 无法折算 $ 的
    如实标「相对值/未定价」，不假装已定价。
    """
    if result is None:
        return "缺失"
    c = result.get("cost") or {}
    model = c.get("model_cost_mean")
    oh = c.get("router_overhead_mean")
    net = c.get("net_cost_mean")
    gross_save = c.get("cost_save_gross_mean")
    net_save = c.get("cost_save_net_mean")
    if net is None:
        return "相对值/未定价"
    parts = [f"模型 {_fmt(model)}", f"overhead {_fmt(oh)}", f"net {_fmt(net)}"]
    if gross_save is not None or net_save is not None:
        parts.append(f"CostSave {_fmt(gross_save)}→{_fmt(net_save)}")
    return " / ".join(parts)


def _latency_cell(result: Mapping[str, Any] | None) -> str:
    if result is None:
        return "缺失"
    lat = result.get("latency") or {}
    mean = lat.get("mean_seconds")
    if mean is None:
        return "缺失"
    measured = "实测" if lat.get("latency_measured_any") else "估算"
    return f"{mean:.4g}s（{measured}）"


def _l_dcg_cell(result: Mapping[str, Any] | None) -> str:
    if result is None:
        return "缺失"
    lw = result.get("l_dcg") or {}
    score = lw.get("score")
    return "N/A" if score is None else f"{score:.4g}"


def table_rows(
    unit: str,
    unit_report: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """某单元的结构化表行（机器消费）：每个成员一行，缺项保留 ``None``（不猜）。"""
    result_by_key = {r["key"]: r for r in unit_report.get("algorithms", [])}
    rows: list[dict[str, Any]] = []
    for profile in units.profiles_by_unit(unit):
        res = result_by_key.get(profile.key)
        q = (res or {}).get("quality") or {}
        c = (res or {}).get("cost") or {}
        lat = (res or {}).get("latency") or {}
        lw = (res or {}).get("l_dcg") or {}
        rows.append({
            "algorithm": profile.name,
            "key": profile.key,
            "paradigm": profile.paradigm,
            "decision_semantics": profile.decision_semantics,
            "verdict": profile.verdict,
            "rowpass_rate": q.get("rowpass_rate"),
            "trajpass_rate": q.get("trajpass_rate"),
            "n_judged": q.get("n_judged"),
            "n_steps": res.get("n_steps") if res else None,
            "model_cost_mean": c.get("model_cost_mean"),
            "net_cost_mean": c.get("net_cost_mean"),
            "router_overhead": (res or {}).get("overhead"),
            "cost_save_gross_mean": c.get("cost_save_gross_mean"),
            "cost_save_net_mean": c.get("cost_save_net_mean"),
            "mean_seconds": lat.get("mean_seconds"),
            "latency_measured_any": lat.get("latency_measured_any"),
            "l_dcg": lw.get("score"),
            "note": profile.note,
        })
    return rows


def _gate(routeability: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """从 :func:`baselines.evaluate` 的返回里取「routeability」子对象（headroom/verdict）。"""
    if not routeability:
        return {}
    return routeability.get("routeability") or {}


def render_unit_table(
    unit: str,
    unit_report: Mapping[str, Any],
    *,
    routeability: Mapping[str, Any] | None = None,
    dataset: str = "共同 workload（answer_table）",
) -> str:
    """渲染一个单元的分单元表头（markdown）。singleton 组不产 leaderboard，只出单页。"""
    members = units.profiles_by_unit(unit)
    result_by_key = {r["key"]: r for r in unit_report.get("algorithms", [])}
    gate = _gate(routeability)

    lines: list[str] = []
    lines.append(f"### 单元 {unit}（成员 {len(members)}）")
    if gate:
        lines.append(
            f"> 门禁（组内共同 workload）：headroom={_fmt(gate.get('headroom'))}，"
            f"判决={gate.get('verdict')}。"
        )

    if unit in units.SINGLETON_UNITS:
        for p in members:
            lines.append(
                f"- **{p.name}**（{p.paradigm}，{p.decision_semantics}）：{p.verdict}。{p.note}"
            )
        lines.append("")
        return "\n".join(lines)

    lines.append("")
    lines.append(
        "| 算法 | 范式 | 决策语义 | dataset | 质量 RowPass/TrajPass | "
        "成本 $/步(净) | 延迟(墙钟) | L-DCG | 判决 |"
    )
    lines.append(
        "|---|---|---|---|---|---|---|---|---|"
    )
    for p in members:
        res = result_by_key.get(p.key)
        lines.append(
            f"| {p.name} | {p.paradigm} | {p.decision_semantics} | {dataset} | "
            f"{_quality_cell(res)} | {_cost_cell(res)} | {_latency_cell(res)} | "
            f"{_l_dcg_cell(res)} | {p.verdict} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_report(
    report: Mapping[str, Any],
    *,
    dataset: str = "共同 workload（answer_table）",
) -> str:
    """渲染完整分单元报告（markdown）：7 个单元各一张表，不做跨单元总排名。"""
    lines: list[str] = []
    routeability = report.get("routeability")
    if routeability is not None:
        gate = _gate(routeability)
        lines.append("## routeability 门禁（先报，横比前必过）")
        lines.append("")
        lines.append(f"- headroom={_fmt(gate.get('headroom'))}，判决={gate.get('verdict')}")
        baselines_ = routeability.get("baselines") or {}
        lines.append("- baseline 集（vs SBS 增益）：" + "；".join(
            f"{k}={_fmt((baselines_.get(k) or {}).get('acc'))}" for k in baselines_
        ))
        lines.append("")
    lines.append("## 分单元表头（跨单元不排名）")
    lines.append("")
    for unit in units.UNITS:
        lines.append(render_unit_table(unit, report.get("units", {}).get(unit, {}),
                                       routeability=routeability, dataset=dataset))
    return "\n".join(lines)
