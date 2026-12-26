#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""per-query 组结构级对齐：4 算法在同一 338 prefix 质量矩阵上出结构级 RowPass/路由正确率。

落地 issue #48（T12 的 per-query 部分）：per-query 组 4 个算法（Hybrid-LLM / Self-REF /
ConsRoute / HybridInfer）在 T1 的 338 prefix ``answer_table`` 上做**结构级**对齐，最小
闭环。核心是「决策语义子类 → 统一质量/成本轴」的折算（``docs/横向可比性审视.md`` §3.1）：

- **pick-one（Hybrid-LLM cascade 阈值门 / ConsRoute / HybridInfer 三层 tier）**：每 query
  落一个 (device, model) 端点；cloud tier 无端点 → ``is_cloud=true``，其选中模型折算为
  强档 m0（:func:`selected_model_of`）。
- **pick-one + abstain（Self-REF 三态）**：abstain（拒答）不是 pick-one 端点，质量轴无
  矩阵判定 → ``correct`` 恒 None（不猜），refusal 率作诊断轴（:func:`refusal_metrics`），
  折算进二值 correct 轴 = 拒答步不进质量分母（``docs/横向可比性审视.md`` §3.1/C2）。

数据流（最小闭环）：各算法 adapter 产出的 ``device_bank`` 行 → :func:`join_answer_table`
把每步选中模型的 ``correct`` 从**同一份** answer_table 回填（结构级统一 judge）→ 复用
``harness.runner.run`` 出「routeability 门禁 → 分单元表头（两行成本）→ 组内帕累托 +
L-DCG」→ 附 baseline 对照。

质量轴：``correct`` 已回填（T8），RowPass/路由正确率 = 真实值；门禁 headroom 按真实数据
计算。成本轴已补全（P0-2）：云价 ``price_usd_per_mtok_in/out`` 为真实官方价（m0=DeepSeek-V4.1-Flash；
m1/m2=Qwen2.5 已下架→null）、端侧 ``amort_usd_per_s``/``wh_per_s`` 为可配置假设；云步 model_cost
用 answer_table tokens × 云价折算，端侧步 seconds 仍占位（0）→ 端侧成本≈0、如实标 assumption。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import zlib
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import cost_model  # noqa: E402
import routeability as R  # noqa: E402
import router_overhead as ROH  # noqa: E402
from harness import runner  # noqa: E402

# answer_table 候选列当前只有 fp16（int8/int4 预留）；join 默认取 fp16 列。
DEFAULT_QUANT = "fp16"

# cloud tier（无 (device, model) 端点）折算到统一质量轴的强档模型（m0）。
CLOUD_MODEL = "m0"

# 4 个 per-query 算法固定顺序（与 harness.units 的 per-query 成员一致）。
PERQUERY_KEYS = ("hybrid-llm", "self-ref", "consroute", "hybridinfer")


# ---------------------------------------------------------------------------
# 决策语义子类 → 统一质量/成本轴（纯函数，零硬编码，可单测）
# ---------------------------------------------------------------------------

def is_abstain_step(row: Mapping[str, Any]) -> bool:
    """是否为 abstain（拒答）步（Self-REF 三态）：``decision=="abstain"`` 或 ``abstained`` 真值。"""
    if row.get("decision") == "abstain":
        return True
    return row.get("abstained") is True


def selected_model_of(row: Mapping[str, Any]) -> str | None:
    """统一「选中模型」折算（per-query 决策语义子类 → 选中模型 id）。

    - abstain（Self-REF 拒答）→ None（质量轴无矩阵判定，refusal 率作诊断轴）；
    - cloud tier（is_cloud / decision=="cloud"）→ :func:`CLOUD_MODEL`（m0 强档）；
    - pick-one tier（默认）→ ``row["model_id"]``。
    """
    if is_abstain_step(row):
        return None
    if row.get("is_cloud") or row.get("decision") == "cloud":
        return CLOUD_MODEL
    return row.get("model_id")


def prefix_key_of(row: Mapping[str, Any]) -> str | None:
    """answer_table 的 prefix 键：优先 ``instance_id``；回退 ``id`` 的 ``@`` 前缀。"""
    iid = row.get("instance_id")
    if iid:
        return str(iid)
    rid = str(row.get("id") or "")
    return rid.split("@")[0] if rid else None


def answer_correct(
    answer_table: Mapping[str, Any] | None,
    prefix: str | None,
    model: str | None,
    quant: str = DEFAULT_QUANT,
) -> bool | None:
    """读 ``answer_table[prefix][model][quant].correct``；任一缺失 → None（不猜）。"""
    if answer_table is None or not prefix or not model:
        return None
    cells = answer_table.get(prefix)
    if not isinstance(cells, Mapping):
        return None
    cell = cells.get(model)
    if isinstance(cell, Mapping) and "correct" not in cell:
        cell = cell.get(quant)
    if isinstance(cell, Mapping):
        return cell.get("correct")
    if cell is True or cell is False or cell is None:
        return cell
    return None


def answer_cell(
    answer_table: Mapping[str, Any] | None,
    prefix: str | None,
    model: str | None,
    quant: str = DEFAULT_QUANT,
) -> Mapping[str, Any] | None:
    """读 ``answer_table[prefix][model][quant]`` 完整单元格 ``{correct, tokens_in, tokens_out}``。

    兼容三种形态（与 :func:`answer_correct` 同构）；任一缺失 → None（不猜）。
    """
    if answer_table is None or not prefix or not model:
        return None
    cells = answer_table.get(prefix)
    if not isinstance(cells, Mapping):
        return None
    cell = cells.get(model)
    if isinstance(cell, Mapping) and "correct" not in cell:
        cell = cell.get(quant)
    if isinstance(cell, Mapping):
        return cell
    if cell is True or cell is False or cell is None:
        return {"correct": cell}
    return None


def join_answer_table(
    rows: list[dict],
    answer_table: Mapping[str, Any] | None,
    quant: str = DEFAULT_QUANT,
    cm: dict | None = None,
) -> list[dict]:
    """结构级对齐：把每步选中模型的 ``correct`` + ``tokens_in/out`` 从 answer_table 回填。

    无论各算法 adapter 自身带了什么观测 correct，此处一律用**同一份** answer_table 的
    judge 结果覆盖；abstain 步 selected_model 为 None → 恒 None（拒答无判定）。回填字段：

    - ``correct``：选中模型 judge 结果（``answer_correct``）；
    - ``selected_model_id`` / ``tokens_in`` / ``tokens_out``：选中模型的抽象 id + token
      （供成本轴 ``model_cost_usd`` / CostSave 用）；
    - ``target_model_id`` / ``target_tokens_in`` / ``target_tokens_out``：该 prefix 的
      「最便宜且 correct」模型及其 token（``cost_model.cheapest_correct_model``）。

    原地修改并返回 ``rows``（便于链式调用后直接喂 harness）。
    """
    for r in rows:
        model = selected_model_of(r)
        prefix = prefix_key_of(r)
        r["correct"] = answer_correct(answer_table, prefix, model, quant)
        cell = answer_cell(answer_table, prefix, model, quant)
        r["selected_model_id"] = model
        r["tokens_in"] = (cell or {}).get("tokens_in")
        r["tokens_out"] = (cell or {}).get("tokens_out")
        tgt = cost_model.cheapest_correct_model(answer_table.get(prefix) if answer_table else None, cm, quant)
        if tgt is None:
            r["target_model_id"] = None
            r["target_tokens_in"] = None
            r["target_tokens_out"] = None
        else:
            r["target_model_id"], r["target_tokens_in"], r["target_tokens_out"] = tgt
    return rows


def routing_accuracy(rows: list[dict]) -> float | None:
    """路由正确率 = 选中模型正确率（abstain 折算后的 RowPass）。

    已判定步中 ``correct is True`` 的占比；无已判定步 → None（缺失）。abstain 步
    ``correct is None`` 不进分母。
    """
    judged = [r for r in rows if r.get("correct") is not None]
    if not judged:
        return None
    return sum(1 for r in judged if r.get("correct") is True) / len(judged)


def refusal_metrics(rows: list[dict]) -> dict:
    """Self-REF abstain 折算诊断轴：拒答步数 + refusal 率（abstain / 全部步）。"""
    n_abstain = sum(1 for r in rows if is_abstain_step(r))
    total = len(rows)
    return {
        "n_abstain": n_abstain,
        "refusal_rate": (n_abstain / total) if total else None,
    }


# ---------------------------------------------------------------------------
# 合成信号替身（确定性；把 4 算法铺到 338 prefix 上，correct 由 join 回填）
# ---------------------------------------------------------------------------

def _stable_idx(key: str, seed: int, n: int) -> int:
    """确定性下标（跨进程稳定）：crc32(seed:key) mod n。"""
    return zlib.crc32(f"{seed}:{key}".encode("utf-8")) % n


def synthetic_perquery_rows(
    prefix_ids: Iterable[str],
    seed: int = 0,
) -> dict[str, list[dict]]:
    """为每个 prefix 生成 4 个 per-query 算法的合成决策 → ``device_bank`` 行。

    「合成信号替身」：真实轨迹未采集前，用确定性（seed + prefix）合成每 query 决策，演示
    4 算法的决策语义子类在**同一份** answer_table 上对齐（``correct`` 由
    :func:`join_answer_table` 回填）。返回 ``{算法 key: [rows]}``。

    - Hybrid-LLM（pick-one cascade 阈值门）：small → (d8, m1)、large → (d8, m0)。
    - Self-REF（pick-one + abstain）：local → (d9, m1)、cloud → is_cloud、abstain → (d9, m1) + abstained。
    - ConsRoute（pick-one tier）：on-device → (d10, m1)、edge → (d10, m2)、cloud → is_cloud。
    - HybridInfer（pick-one tier）：on-device → (d11, m1)、edge → (d11, m2)、cloud → is_cloud。
    """
    rows_by_key: dict[str, list[dict]] = {k: [] for k in PERQUERY_KEYS}

    for pid in prefix_ids:
        pid = str(pid)
        benchmark = "mtrag" if pid.startswith("mtrag") else ("qmsum" if pid.startswith("qmsum") else "twin")
        base = {
            "instance_id": pid,
            "step_index": 0,
            "total_steps": 1,
            "benchmark": benchmark,
            "messages": [{"role": "user", "content": ""}],
            "role": "user",
            "turn": 1,
            "target_model_id": None,
            "scheduledOn": "",
            "seconds": 0.0,
            "t0": 0.0,
            "correct": None,
            "output": None,
            "latency_kind": "wall_s",
            "latency_measured": False,
        }

        # Hybrid-LLM：small/large 阈值门（pick-one）。
        hll_large = _stable_idx(pid, seed, 2) == 1
        rows_by_key["hybrid-llm"].append({
            **base,
            "id": f"{pid}@0",
            "scenario_id": "s7",
            "device_id": "d8",
            "model_id": "m0" if hll_large else "m1",
            "is_cloud": False,
            "is_composite": False,
            "decision": "large" if hll_large else "small",
            "signals": {"quality_score": 0.3 if hll_large else 0.9, "threshold": 0.5},
        })

        # Self-REF：local/cloud/abstain 三态（pick-one + abstain）。
        ref_roll = _stable_idx(pid, seed, 3)
        if ref_roll == 0:
            rows_by_key["self-ref"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s8",
                "device_id": "d9",
                "model_id": "m1",
                "is_cloud": False,
                "is_composite": False,
                "decision": "local",
                "abstained": False,
                "signals": {"confidence": 0.85},
            })
        elif ref_roll == 1:
            rows_by_key["self-ref"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s8",
                "device_id": None,
                "model_id": None,
                "is_cloud": True,
                "is_composite": False,
                "decision": "cloud",
                "abstained": False,
                "signals": {"confidence": 0.4},
            })
        else:
            rows_by_key["self-ref"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s8",
                "device_id": "d9",
                "model_id": "m1",
                "is_cloud": False,
                "is_composite": False,
                "decision": "abstain",
                "abstained": True,
                "signals": {"confidence": 0.1},
            })

        # ConsRoute：on-device/edge/cloud 三层 pick-one tier。
        cr_roll = _stable_idx(pid, seed, 3)
        if cr_roll == 2:
            rows_by_key["consroute"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s9",
                "device_id": None,
                "model_id": None,
                "is_cloud": True,
                "is_composite": False,
                "decision": "cloud",
                "signals": {"consistency": 0.5, "cluster": 3},
            })
        else:
            rows_by_key["consroute"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s9",
                "device_id": "d10",
                "model_id": "m2" if cr_roll == 1 else "m1",
                "is_cloud": False,
                "is_composite": False,
                "decision": "edge" if cr_roll == 1 else "on-device",
                "signals": {"consistency": 0.7 if cr_roll == 1 else 0.9, "cluster": cr_roll + 1},
            })

        # HybridInfer：on-device/edge/cloud 三层 pick-one tier。
        hi_roll = _stable_idx(pid, seed, 3)
        if hi_roll == 2:
            rows_by_key["hybridinfer"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s10",
                "device_id": None,
                "model_id": None,
                "is_cloud": True,
                "is_composite": False,
                "decision": "cloud",
                "signals": {"quality": 0.9, "latency": 2.0, "cost": 0.05, "thermal_headroom": 0.0},
            })
        else:
            rows_by_key["hybridinfer"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s10",
                "device_id": "d11",
                "model_id": "m2" if hi_roll == 1 else "m1",
                "is_cloud": False,
                "is_composite": False,
                "decision": "edge" if hi_roll == 1 else "on-device",
                "signals": {"quality": 0.8, "latency": 0.1, "cost": 0.0, "thermal_headroom": 20.0},
            })

    return rows_by_key


# ---------------------------------------------------------------------------
# 对齐 driver + 报告
# ---------------------------------------------------------------------------

def _normalize_table(answer_table: Any, split: str) -> dict | None:
    """归一 answer_table（路径 / ``{meta, table}`` / 裸表）并按 split 过滤。"""
    if answer_table is None:
        return None
    if isinstance(answer_table, (str, pathlib.Path)):
        table, meta = R.load_answer_table(answer_table)
    elif isinstance(answer_table, dict) and isinstance(answer_table.get("table"), dict) and isinstance(answer_table.get("meta"), dict):
        table, meta = answer_table["table"], answer_table["meta"]
    else:
        table, meta = answer_table, None
    return R.select_split(table, meta, split)


def align_perquery(
    algorithms_rows: Mapping[str, list[dict]],
    *,
    answer_table: Any = None,
    split: str = "test",
    headroom_threshold: float = 0.05,
    margin: float = 0.0,
    quant: str = DEFAULT_QUANT,
    cm: dict | None = None,
) -> dict:
    """per-query 组结构级对齐主入口：join → 折算 → harness → 报告。

    参数：
      ``algorithms_rows`` = ``{算法 key: [device_bank 行]}``（adapter 或合成替身产出）；
      ``answer_table`` = 路径 / ``{meta, table}`` / 裸表（T1 质量矩阵，结构级共同 judge）。

    返回：
      {
        "routeability": {...},            # 门禁 + baseline 集（vs SBS 增益）
        "per-query": {                    # per-query 组：4 算法结构级对齐
          "members": [...],
          "algorithms": [ {key, decision_semantics, quality{RowPass/路由正确率/refusal},
                           cost{两行}, l_dcg, ...} ],
          "pareto": {...},
        },
        "notes": ["correct 已回填 → RowPass/路由正确率 = 真实值；Self-REF abstain 折算落地；成本轴已回填真实云价 + 端侧假设"],
      }
    """
    table = _normalize_table(answer_table, split)

    joined: dict[str, list[dict]] = {}
    for key, rows in algorithms_rows.items():
        joined[key] = join_answer_table(list(rows), table, quant, cm=cm)

    # 复用 harness：routeability 门禁 + baseline 集 + 组内帕累托 + L-DCG。
    report = runner.run(
        {key: runner.AlgorithmInput("per-query", joined[key]) for key in joined},
        answer_table=table,
        split=split,
        headroom_threshold=headroom_threshold,
        margin=margin,
        cm=cm,
    )

    perquery = report["units"]["per-query"]
    for alg in perquery["algorithms"]:
        rows = joined[alg["key"]]
        alg["quality"]["routing_accuracy"] = routing_accuracy(rows)
        alg["quality"]["refusal"] = refusal_metrics(rows)
        if alg["quality"]["n_judged"] == 0:
            alg["verdict"] = "参考（结构级：correct 未判定，无质量结论）"

    # 统一质量矩阵的判定覆盖（供 notes 如实说明）。
    judged = unjudged = 0
    for p in (table or {}).values():
        for m in ("m0", "m1", "m2"):
            cell = (p.get(m) or {}).get(quant)
            if cell is None:
                continue
            if cell.get("correct") is None:
                unjudged += 1
            else:
                judged += 1

    gate = (report["routeability"] or {}).get("routeability") or {}
    headroom = gate.get("headroom")
    verdict = gate.get("verdict")
    quality_real = judged > 0

    notes = [
        f"质量矩阵判定覆盖：judged {judged} / unjudged {unjudged}"
        + ("（correct 已回填，None 保留不猜）" if quality_real else "（correct 全 None，占位）"),
        (
            f"RowPass/路由正确率 = 真实值；routeability 门禁 headroom={headroom} → {verdict}"
            if quality_real
            else "RowPass/路由正确率 = 缺失（未判定），不声称质量结论"
        ),
        "Self-REF abstain 折算落地：abstain 步 correct 恒 None（拒答无判定）、refusal 率作诊断轴，不进质量分母",
        "cloud tier 折算落地：Hybrid-LLM large / ConsRoute cloud / HybridInfer cloud / Self-REF cloud 均折算为强档 m0",
        "router_overhead 实际记账（P0-3）：决策时间/token/调用已登记（AgentRouter 公开 0.095–0.134ms，per-query 组均 unknown 不编造）；折算 $ 单价未定价 → overhead $ 暂缺",
        "成本轴已回填真实云价（m0=DeepSeek-V4.1-Flash $0.15/$0.6 per M；m1/m2=Qwen2.5 已下架→null）+ 端侧摊销/电费假设；云步 model_cost 用 answer_table tokens 折算，端侧步 seconds 仍占位（0）→ 端侧成本≈0、如实标 assumption",
        "CostSave 仅 m0 有真实价（m1/m2 已下架）→ gross 为 0/缺失（target 也是 m0，无可比的更便宜替代）；net 需先扣 router_overhead（overhead $ 暂缺）→ 暂缺失，不夸大「路由省钱」",
    ]

    return {
        "routeability": report["routeability"],
        "per-query": perquery,
        "notes": notes,
    }


def _fmt(v: Any, nd: int = 4) -> str:
    return "缺失" if v is None else f"{v:.{nd}g}"


def _render_markdown(result: dict) -> str:
    """把 :func:`align_perquery` 结果渲染成 markdown 报告（顺序：门禁 → 一张表 → 帕累托）。"""
    lines: list[str] = []
    gate = (result.get("routeability") or {}).get("routeability") or {}
    baselines = (result.get("routeability") or {}).get("baselines") or {}

    lines.append("# per-query 组结构级对齐（T12）")
    lines.append("")
    lines.append("## 1. routeability 门禁（先报，横比前必过）")
    lines.append("")
    lines.append(
        f"- headroom={gate.get('headroom')}，判决={gate.get('verdict')}；"
        f"单模型最优={gate.get('single_best_acc')}，oracle={gate.get('oracle_acc')}"
    )
    lines.append("- baseline 集（vs SBS 增益）：" + "；".join(
        f"{k}={((baselines.get(k) or {}).get('acc'))}" for k in baselines
    ))
    lines.append("")

    lines.append("## 2. per-query 组一张表（两行成本：模型成本 / router_overhead / net + abstain refusal）")
    lines.append("")
    lines.append("| 算法 | 决策语义 | RowPass | 路由正确率 | refusal(n/率) | 模型成本 | router_overhead | net | L-DCG | 判决 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    perquery = result.get("per-query") or {}
    for alg in perquery.get("algorithms", []):
        q = alg.get("quality") or {}
        c = alg.get("cost") or {}
        refusal = q.get("refusal") or {}
        lw = alg.get("l_dcg") or {}

        lines.append(
            f"| {alg.get('name')} | {alg.get('decision_semantics')} | "
            f"{_fmt(q.get('rowpass_rate'))} | {_fmt(q.get('routing_accuracy'))} | "
            f"{refusal.get('n_abstain')}/{_fmt(refusal.get('refusal_rate'))} | "
            f"{_fmt(c.get('model_cost_mean'))} | {ROH.format_overhead(alg.get('overhead'))} | "
            f"{_fmt(c.get('net_cost_mean'))} | "
            f"{_fmt(lw.get('score'))} | {alg.get('verdict')} |"
        )
    lines.append("")

    lines.append("## 3. 组内帕累托（+ L-DCG，见第 2 列表）")
    lines.append("")
    pareto = perquery.get("pareto") or {}
    if pareto.get("points"):
        for p in pareto["points"]:
            mark = "（前沿）" if p.get("on_frontier") else ""
            lines.append(f"- {p['algorithm']}: quality={p['quality']}, cost={p['cost']}{mark}")
        lines.append(f"- AIQ={pareto.get('aiq')}，hypervolume={pareto.get('hypervolume')}")
    else:
        lines.append("- 无可用点（成本轴缺失：无已定价的云步 token 成本 → 帕累托暂缺，结构级如实标注）")
    lines.append("")

    lines.append("## 4. CostSave 扣与不扣（contrast：gross → net）")
    lines.append("")
    lines.append("| 算法 | gross CostSave（未扣） | router_overhead | net CostSave（已扣） |")
    lines.append("|---|---|---|---|")
    for alg in perquery.get("algorithms", []):
        c = alg.get("cost") or {}
        lines.append(
            f"| {alg.get('name')} | {_fmt(c.get('cost_save_gross_mean'))} | "
            f"{ROH.format_overhead(alg.get('overhead'))} | {_fmt(c.get('cost_save_net_mean'))} |"
        )
    lines.append("")

    for note in result.get("notes", []):
        lines.append(f"> {note}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m perquery_align",
        description="per-query 组 4 算法结构级对齐（T12）：join answer_table → 折算 → 门禁/表/帕累托。",
    )
    ap.add_argument("--answer-table", default=str(BASE / "data" / "answertable" / "answer_table.json"),
                    help="T1 answer_table JSON（默认 data/answertable/answer_table.json）")
    ap.add_argument("--split", choices=["test", "train", "all"], default="test")
    ap.add_argument("--threshold", type=float, default=0.05, help="headroom 门禁阈值")
    ap.add_argument("--margin", type=float, default=0.0, help="MARC 部署边际")
    ap.add_argument("--seed", type=int, default=0, help="合成信号替身的 seed")
    ap.add_argument("--out", default=str(BASE / "results" / "perquery_align.json"),
                    help="结构化报告 JSON 输出路径")
    ap.add_argument("--report", default=str(BASE / "results" / "perquery_align.md"),
                    help="markdown 报告输出路径")
    args = ap.parse_args()

    table, meta = R.load_answer_table(args.answer_table)
    table = R.select_split(table, meta, args.split)
    prefix_ids = list(table.keys())

    rows_by_key = synthetic_perquery_rows(prefix_ids, seed=args.seed)
    result = align_perquery(
        rows_by_key,
        answer_table=table,
        split=args.split,
        headroom_threshold=args.threshold,
        margin=args.margin,
    )

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")

    report_path = pathlib.Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_render_markdown(result), encoding="utf-8")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
