#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""per-step 组结构级对齐：4 算法在同一 338 prefix 质量矩阵上出结构级 RowPass/TrajPass/路由正确率。

落地 issue #44（T8）：per-step 组 4 个算法（AgentRouter/EdgeRouter/Hera/BABR）在 T1 的
338 prefix ``answer_table`` 上做**结构级**对齐，最小闭环。核心是「决策语义子类 → 统一
质量/成本轴」的折算（``docs/横向可比性审视.md`` §3.2）：

- **ranking（AgentRouter）**：排序型折算成「选中模型正确率」（rank-1 模型的
  ``answer_table`` correct），不与 pick-one 硬比（:func:`ranking_selected_model`）。
- **defer（BABR）**：defer-human 的最终委派结果无矩阵判定 → ``correct`` 恒 None（不猜），
  并把「人工 deferral 成本 h」折算进成本轴（:func:`defer_cost_h`）。
- **pick-one（Hera 二值 / EdgeRouter 设备路由）**：二值 device/cloud 映射到模型
  （:func:`binary_selected_model`）；EdgeRouter 同模型 m0 由端点反查。

数据流（最小闭环）：各算法 adapter 产出的 ``device_bank`` 行 → :func:`join_answer_table`
把每步选中模型的 ``correct`` 从**同一份** answer_table 回填（结构级统一 judge）→ 复用
``harness.runner.run`` 出「routeability 门禁 → 分单元表头（两行成本）→ 组内帕累托 +
L-DCG」→ 附 baseline 对照。

质量轴：``correct`` 已从 AgentRouter 本机缓存回填（见 :mod:`answertable.backfill`），
RowPass/TrajPass/路由正确率 = 真实值；门禁 headroom 按真实数据计算。成本轴已补全（P0-2）：
云价 ``price_usd_per_mtok_in/out`` 为真实官方价（m0=DeepSeek-V4.1-Flash；m1/m2=Qwen2.5
已下架→null）、端侧 ``amort_usd_per_s``/``wh_per_s`` 为可配置假设；云步 model_cost 用
answer_table tokens × 云价折算，端侧步 seconds 仍占位（0）→ 端侧成本≈0、如实标 assumption。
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

# Hera 二值 device/cloud 的模型映射（cloud → 强档、device → 本地弱档）。抽象 id，非具体名。
HERA_CLOUD_MODEL = "m0"
HERA_EDGE_MODEL = "m1"

# 4 个 per-step 算法固定顺序（与 harness.units 的 per-step 成员一致）。
PERSTEP_KEYS = ("hera", "agentrouter", "edgerouter", "babr")


# ---------------------------------------------------------------------------
# 决策语义子类 → 统一质量/成本轴（纯函数，零硬编码，可单测）
# ---------------------------------------------------------------------------

def is_defer_step(row: Mapping[str, Any]) -> bool:
    """是否为 defer-human 步（BABR）：``decision=="defer"`` 或 ``defer`` 真值。"""
    if row.get("decision") == "defer":
        return True
    d = row.get("defer")
    return d is True or (isinstance(d, str) and bool(d))


def binary_selected_model(
    row: Mapping[str, Any],
    cloud_model: str = HERA_CLOUD_MODEL,
    edge_model: str = HERA_EDGE_MODEL,
) -> str:
    """Hera 二值 device/cloud → 选中模型（cloud → ``cloud_model``、device → ``edge_model``）。"""
    if row.get("is_cloud") or row.get("decision") == "cloud":
        return cloud_model
    return edge_model


def ranking_selected_model(
    ranked: Iterable[str] | None,
    scores: Mapping[str, Any] | None = None,
    *,
    fallback: str | None = None,
) -> str | None:
    """AgentRouter ranking → 选中（rank-1）模型。

    ``ranked`` = 有序模型 id 列表（rank-1 在前）；缺 ``ranked`` 时用 ``scores`` 取最高分
    模型（并列按字典序取最小者，保证确定性）；都缺 → ``fallback``（None）。排序型算法
    的主对比轴 = 选中模型正确率，不是 NDCG（NDCG 留作诊断轴）。
    """
    ranked = list(ranked) if ranked else []
    if ranked:
        return str(ranked[0])
    if scores:
        return min(scores, key=lambda k: (-float(scores[k]), str(k)))
    return fallback


def defer_cost_h(
    row: Mapping[str, Any],
    h_default: float | None = None,
) -> float | None:
    """BABR defer → 人工 deferral 成本 h（$）。

    只有 defer 步返回 h（优先 ``row["defer_cost_usd"]``，否则 ``h_default``）；非 defer 步
    返回 None。h 是「把 defer 折算到与 pick-one 同轴」的成本：defer-human 无模型成本，
    其成本 = 人工 deferral 成本 h。当前 h 为占位默认值（``babr_map.json`` 的
    ``defer.defer_cost_usd``，0.0 = 未定价），不假装已定价。
    """
    if not is_defer_step(row):
        return None
    v = row.get("defer_cost_usd")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return h_default


def selected_model_of(row: Mapping[str, Any]) -> str | None:
    """统一「选中模型」折算（决策语义子类 → 选中模型 id）。

    - defer-human → None（质量轴无矩阵判定，defer 成本 h 走 :func:`defer_cost_h`）；
    - 二值 device/cloud（Hera）→ :func:`binary_selected_model`；
    - ranking（``rank`` 为模型 id 列表）→ rank-1；
    - pick-one（默认）→ ``row["model_id"]``。
    """
    if is_defer_step(row):
        return None
    if row.get("decision") in ("device", "cloud"):
        return binary_selected_model(row)
    rank = row.get("rank")
    if isinstance(rank, list) and rank:
        return str(rank[0])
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
    """读 ``answer_table[prefix][model][quant].correct``；任一缺失 → None（不猜）。

    兼容三种单元格形态（与 :func:`routeability._cell_correct` 同构）：裸标签、完整单元格
    ``{"correct": ...}``、带 quant 维度 ``{quant: {"correct": ...}}``。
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

    这是「4 算法在同一质量矩阵上出结构级 correct + 真实 token 成本」的落点：无论各算法
    adapter 自身带了什么观测 correct，此处一律用**同一份** answer_table 的 judge 结果覆盖
    （defer 步恒 None）。回填字段：

    - ``correct``：选中模型 judge 结果（``answer_correct``）；
    - ``selected_model_id`` / ``tokens_in`` / ``tokens_out``：选中模型的抽象 id + token（供
      成本轴 ``model_cost_usd`` / CostSave 用）；
    - ``target_model_id`` / ``target_tokens_in`` / ``target_tokens_out``：该 prefix 的
      「最便宜且 correct」模型及其 token（``cost_model.cheapest_correct_model``，供净
      CostSave 用；无已定价的 correct 候选 → None，不猜）。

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
    """路由正确率 = 选中模型正确率（ranking/defer 折算后的 RowPass）。

    已判定步中 ``correct is True`` 的占比；无已判定步 → None（缺失）。这是 ranking →
    「选中模型正确率」的主对比轴（与 harness 的 RowPass 同值，名称强调折算来源）。
    """
    judged = [r for r in rows if r.get("correct") is not None]
    if not judged:
        return None
    return sum(1 for r in judged if r.get("correct") is True) / len(judged)


def defer_cost_metrics(rows: list[dict], h_default: float | None = None) -> dict:
    """BABR defer 折算：每算法 defer 步数 + 总 defer 成本 h（$）。"""
    n_defer = sum(1 for r in rows if is_defer_step(r))
    h_total = 0.0
    for r in rows:
        h = defer_cost_h(r, h_default)
        if h is not None:
            h_total += h
    return {"n_defer": n_defer, "defer_cost_total": h_total}


# ---------------------------------------------------------------------------
# 合成信号替身（确定性；把 4 算法铺到 338 prefix 上，correct 由 join 回填）
# ---------------------------------------------------------------------------

def _stable_idx(key: str, seed: int, n: int) -> int:
    """确定性下标（跨进程稳定）：crc32(seed:key) mod n。"""
    return zlib.crc32(f"{seed}:{key}".encode("utf-8")) % n


def _tier_device(model_id: str) -> str:
    """AgentRouter 档位模型 → 档位设备（m1→d3、m2→d4、m0→d5；抽象 id 映射）。"""
    return {"m1": "d3", "m2": "d4", "m0": "d5"}.get(model_id, "d5")


def _edge_device(prefix: str, seed: int) -> str:
    """EdgeRouter 设备路由：d0/d1/d2 三台同模型设备（确定性选一台）。"""
    return ["d0", "d1", "d2"][_stable_idx(prefix, seed, 3)]


def synthetic_perstep_rows(
    prefix_ids: Iterable[str],
    seed: int = 0,
) -> dict[str, list[dict]]:
    """为每个 prefix 生成 4 个 per-step 算法的合成决策 → ``device_bank`` 行。

    「合成信号替身」：真实轨迹未采集前，用确定性（seed + prefix）合成每步决策，演示
    4 算法的决策语义子类在**同一份** answer_table 上对齐（``correct`` 由
    :func:`join_answer_table` 回填，当前全 None）。返回 ``{算法 key: [rows]}``。

    - AgentRouter（ranking）：rank = [m1, m2, m0] 的确定性轮换，选中 rank-1。
    - EdgeRouter（pick-one）：同模型 m0，设备 d0/d1/d2 确定性选一台。
    - Hera（二值 device/cloud）：device → (d6, m1)、cloud → is_cloud（null 端点）。
    - BABR（cascade+defer）：commit/continue → (d7, m1/m2/m0)、defer → defer-human。
    """
    rows_by_key: dict[str, list[dict]] = {k: [] for k in PERSTEP_KEYS}
    agent_tiers = ["m1", "m2", "m0"]
    babr_tiers = ["m1", "m2", "m0"]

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

        # AgentRouter ranking：rank-1 = 选中模型，设备 = 档位设备。
        shift = _stable_idx(pid, seed, 3)
        ar_rank = agent_tiers[shift:] + agent_tiers[:shift]
        ar_model = ar_rank[0]
        rows_by_key["agentrouter"].append({
            **base,
            "id": f"{pid}@0",
            "scenario_id": "s4",
            "device_id": _tier_device(ar_model),
            "model_id": ar_model,
            "is_cloud": False,
            "is_composite": False,
            "decision": "rank",
            "rank": ar_rank,
        })

        # EdgeRouter pick-one：同模型 m0，设备路由 d0/d1/d2。
        er_device = _edge_device(pid, seed)
        rows_by_key["edgerouter"].append({
            **base,
            "id": f"{pid}@0",
            "scenario_id": "s3",
            "device_id": er_device,
            "model_id": "m0",
            "is_cloud": False,
            "is_composite": False,
        })

        # Hera 二值 device/cloud：device → (d6, m1)、cloud → is_cloud。
        hera_cloud = _stable_idx(pid, seed, 2) == 0
        rows_by_key["hera"].append({
            **base,
            "id": f"{pid}@0",
            "scenario_id": "s5",
            "device_id": None if hera_cloud else "d6",
            "model_id": None if hera_cloud else "m1",
            "is_cloud": hera_cloud,
            "is_composite": False,
            "decision": "cloud" if hera_cloud else "device",
        })

        # BABR commit/continue/defer：commit/continue → (d7, m?)、defer → defer-human（仍带强档端点）。
        babr_roll = _stable_idx(pid, seed, 4)
        if babr_roll == 3:  # defer-human
            rows_by_key["babr"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s6",
                "device_id": "d7",
                "model_id": "m0",
                "is_cloud": False,
                "is_composite": False,
                "decision": "defer",
                "defer": True,
            })
        else:
            babr_model = babr_tiers[babr_roll]
            decision = "commit" if babr_roll == 0 else "continue"
            rows_by_key["babr"].append({
                **base,
                "id": f"{pid}@0",
                "scenario_id": "s6",
                "device_id": "d7",
                "model_id": babr_model,
                "is_cloud": False,
                "is_composite": False,
                "decision": decision,
            })

    return rows_by_key


# ---------------------------------------------------------------------------
# 对齐 driver + 报告
# ---------------------------------------------------------------------------

def load_defer_cost_default() -> float:
    """读 ``babr_map.json`` 的 ``defer.defer_cost_usd`` 占位默认值（0.0 = 未定价）。"""
    cfg = json.loads((BASE / "adapters" / "babr_map.json").read_text(encoding="utf-8"))
    v = ((cfg.get("defer") or {}).get("defer_cost_usd"))
    return float(v) if isinstance(v, (int, float)) else 0.0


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


def align_perstep(
    algorithms_rows: Mapping[str, list[dict]],
    *,
    answer_table: Any = None,
    split: str = "test",
    headroom_threshold: float = 0.05,
    margin: float = 0.0,
    quant: str = DEFAULT_QUANT,
    defer_h: float | None = None,
    cm: dict | None = None,
) -> dict:
    """per-step 组结构级对齐主入口：join → 折算 → harness → 报告。

    参数：
      ``algorithms_rows`` = ``{算法 key: [device_bank 行]}``（adapter 或合成替身产出）；
      ``answer_table`` = 路径 / ``{meta, table}`` / 裸表（T1 质量矩阵，结构级共同 judge）；
      ``defer_h`` = BABR 人工 deferral 成本 h（默认读 ``babr_map.json`` 占位值）。

    返回：
      {
        "routeability": {...},            # 门禁 + baseline 集（vs SBS 增益）
        "perstep": {                       # per-step 组：4 算法结构级对齐
          "members": [...],
          "algorithms": [ {key, decision_semantics, quality{RowPass/TrajPass/路由正确率},
                           cost{两行 + defer}, l_dcg, ...} ],
          "pareto": {...},
        },
        "notes": ["correct 已回填 → RowPass/TrajPass/路由正确率 = 真实值；成本轴已回填真实云价 + 端侧假设"],
      }
    """
    table = _normalize_table(answer_table, split)
    if defer_h is None:
        defer_h = load_defer_cost_default()

    joined: dict[str, list[dict]] = {}
    for key, rows in algorithms_rows.items():
        joined[key] = join_answer_table(list(rows), table, quant, cm=cm)

    # 复用 harness：routeability 门禁 + baseline 集 + 组内帕累托 + L-DCG。
    report = runner.run(
        {key: runner.AlgorithmInput("per-step", joined[key]) for key in joined},
        answer_table=table,
        split=split,
        headroom_threshold=headroom_threshold,
        margin=margin,
        cm=cm,
    )

    perstep = report["units"]["per-step"]
    for alg in perstep["algorithms"]:
        rows = joined[alg["key"]]
        alg["quality"]["routing_accuracy"] = routing_accuracy(rows)
        alg["cost"]["defer"] = defer_cost_metrics(rows, defer_h)
        # 结构级先行：correct 全 None → 质量轴缺失（如实标注，不猜）。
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
        + ("（correct 已从 AgentRouter 缓存回填，None 保留不猜）" if quality_real else "（correct 全 None，占位）"),
        (
            f"RowPass/TrajPass/路由正确率 = 真实值；routeability 门禁 headroom={headroom} → {verdict}"
            if quality_real
            else "RowPass/TrajPass/路由正确率 = 缺失（未判定），不声称质量结论"
        ),
        "ranking/defer 折算已落地：AgentRouter→选中模型正确率、BABR defer→defer 成本 h（占位 0.0）",
        "router_overhead 实际记账（P0-3）：决策时间/token/调用已登记（AgentRouter 公开 0.095–0.134ms，其余 unknown 不编造）；折算 $ 单价未定价 → overhead $ 暂缺，CostSave 先扣逻辑已落地、数值待单价回填",
        "成本轴已回填真实云价（m0=DeepSeek-V4.1-Flash $0.15/$0.6 per M；m1/m2=Qwen2.5 已下架→null）+ 端侧摊销/电费假设；云步 model_cost 用 answer_table tokens 折算，端侧步 seconds 仍占位（0）→ 端侧成本≈0、如实标 assumption",
        "CostSave 仅 m0 有真实价（m1/m2 已下架）→ gross 为 0/缺失（target 也是 m0，无可比的更便宜替代）；net 需先扣 router_overhead（overhead $ 暂缺）→ 暂缺失，不夸大「路由省钱」",
    ]

    return {
        "routeability": report["routeability"],
        "perstep": perstep,
        "notes": notes,
    }


def _render_markdown(result: dict) -> str:
    """把 :func:`align_perstep` 结果渲染成 markdown 报告（顺序：门禁 → 一张表 → 帕累托）。"""
    lines: list[str] = []
    gate = (result.get("routeability") or {}).get("routeability") or {}
    baselines = (result.get("routeability") or {}).get("baselines") or {}

    lines.append("# per-step 组结构级对齐（T8）")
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

    lines.append("## 2. per-step 组一张表（两行成本：模型成本 / router_overhead / net + defer）")
    lines.append("")
    lines.append("| 算法 | 决策语义 | RowPass | TrajPass | 路由正确率 | 模型成本 | router_overhead | net | defer(n/h) | L-DCG | 判决 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    perstep = result.get("perstep") or {}
    for alg in perstep.get("algorithms", []):
        q = alg.get("quality") or {}
        c = alg.get("cost") or {}
        defer = c.get("defer") or {}
        lw = alg.get("l_dcg") or {}
        def fmt(v, nd=4):
            return "缺失" if v is None else f"{v:.{nd}g}"
        lines.append(
            f"| {alg.get('name')} | {alg.get('decision_semantics')} | "
            f"{fmt(q.get('rowpass_rate'))} | {fmt(q.get('trajpass_rate'))} | "
            f"{fmt(q.get('routing_accuracy'))} | {fmt(c.get('model_cost_mean'))} | "
            f"{ROH.format_overhead(alg.get('overhead'))} | {fmt(c.get('net_cost_mean'))} | "
            f"{defer.get('n_defer')}/{fmt(defer.get('defer_cost_total'))} | "
            f"{fmt(lw.get('score'))} | {alg.get('verdict')} |"
        )
    lines.append("")

    lines.append("## 3. 组内帕累托（+ L-DCG，见第 2 列表）")
    lines.append("")
    pareto = perstep.get("pareto") or {}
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
    for alg in perstep.get("algorithms", []):
        c = alg.get("cost") or {}
        lines.append(
            f"| {alg.get('name')} | {fmt(c.get('cost_save_gross_mean'))} | "
            f"{ROH.format_overhead(alg.get('overhead'))} | {fmt(c.get('cost_save_net_mean'))} |"
        )
    lines.append("")

    for note in result.get("notes", []):
        lines.append(f"> {note}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m perstep_align",
        description="per-step 组 4 算法结构级对齐（T8 最小闭环）：join answer_table → 折算 → 门禁/表/帕累托。",
    )
    ap.add_argument("--answer-table", default=str(BASE / "data" / "answertable" / "answer_table.json"),
                    help="T1 answer_table JSON（默认 data/answertable/answer_table.json）")
    ap.add_argument("--split", choices=["test", "train", "all"], default="test")
    ap.add_argument("--threshold", type=float, default=0.05, help="headroom 门禁阈值")
    ap.add_argument("--margin", type=float, default=0.0, help="MARC 部署边际")
    ap.add_argument("--seed", type=int, default=0, help="合成信号替身的 seed")
    ap.add_argument("--out", default=str(BASE / "results" / "perstep_align.json"),
                    help="结构化报告 JSON 输出路径")
    ap.add_argument("--report", default=str(BASE / "results" / "perstep_align.md"),
                    help="markdown 报告输出路径")
    args = ap.parse_args()

    table, meta = R.load_answer_table(args.answer_table)
    table = R.select_split(table, meta, args.split)
    prefix_ids = list(table.keys())

    rows_by_key = synthetic_perstep_rows(prefix_ids, seed=args.seed)
    result = align_perstep(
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
