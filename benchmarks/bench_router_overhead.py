#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""router_overhead 本机计时 benchmark（P0-3，issue #66 第 2 条，可复跑）。

对**本仓现有**的「决策函数」做计时，产出可复跑的实测数字（``results/router_overhead_bench.json``
+ ``.md``），与 ``router_overhead.json`` 登记表交叉对照。

⚠️ 诚实边界（不编造、不冒充实测）：
- 本仓**不含** AgentRouter / EdgeRouter 论文的真实 score 前向实现（它们在
  ``meijamke/agent-router`` / ``meijamke/edge-router`` 外部仓）。因此这里计时的是**结构替身**
  （与本仓 ``perstep_align.synthetic_perstep_rows`` 同构的确定性决策逻辑）+ adapter 的
  ``convert_step``（轨迹 → device_bank 行的转换开销，非路由决策本身）。
- 结构替身的计时结果**不冒充**论文 score 前向；``router_overhead.json`` 登记表的
  ``status`` 是权威值：AgentRouter = ``public``（0.095–0.134ms 转引自
  baseline-papers/BENCHMARKS.md §2.2）、EdgeRouter = ``unknown``（无公开数字）。
- 本 benchmark 的价值 = 提供「对任意决策函数计时」的可复跑脚手架；一旦真实 score 前向
  接入本仓，把 ``BENCH_CASES`` 里的替身换成真函数即可得 ``measured`` 数字。

用法（仓库根目录）：

    python -m benchmarks.bench_router_overhead \
      --out results/router_overhead_bench.json \
      --report results/router_overhead_bench.md

纯 Python 标准库，零第三方依赖，固定 seed（``--seed``）保证可复跑。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

BASE = pathlib.Path(__file__).resolve().parent
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import router_overhead as ROH  # noqa: E402

# 结构替身的抽象候选集（与 perstep_align 的合成决策同构，零具体设备/模型名）。
AGENTROUTER_TIERS = ["m1", "m2", "m0"]  # 弱/中/强三档，ranking 选 rank-1
EDGEROUTER_DEVICES = ["d0", "d1", "d2"]  # 三台同模型设备，pick-one 选一台


def timeit(fn, *, n_calls: int = 2000, repeat: int = 7) -> dict:
    """对 ``fn()`` 计时：``repeat`` 批、每批 ``n_calls`` 次，返回 per-call ms 统计。

    每批给一个 per-call 均值（ms），跨批取 median / p95 / min / max，避免单次调用
    （亚毫秒级）的计时噪声。返回 ``{median_ms, p95_ms, min_ms, max_ms, n_calls, repeat}``。
    """
    per_call_ms: list[float] = []
    for _ in range(repeat):
        start = time.perf_counter_ns()
        for _ in range(n_calls):
            fn()
        elapsed_ns = time.perf_counter_ns() - start
        per_call_ms.append(elapsed_ns / n_calls / 1e6)
    per_call_ms.sort()
    return {
        "median_ms": statistics.median(per_call_ms),
        "p95_ms": per_call_ms[max(0, int(len(per_call_ms) * 0.95) - 1)],
        "min_ms": per_call_ms[0],
        "max_ms": per_call_ms[-1],
        "n_calls": n_calls,
        "repeat": repeat,
    }


# ---------------------------------------------------------------------------
# 结构替身决策函数（镜像 perstep_align 的决策语义；非论文真实 score 前向）
# ---------------------------------------------------------------------------

def agentrouter_ranking_score() -> str:
    """AgentRouter ranking 结构替身：对三档各算一个线性 score，返回 rank-1。

    等价 ``perstep_align.ranking_selected_model`` 的合成决策（确定性轮换），代表
    「对候选算 score 前向 → 取最高分」这一决策结构（**非论文真实 score 前向**）。
    """
    scores = {"m1": 0.5, "m2": 0.7, "m0": 0.9}
    return min(scores, key=lambda k: (-scores[k], k))  # rank-1 = 最高分（字典序破并列）


def edgerouter_pick_one() -> str:
    """EdgeRouter pick-one 结构替身：对三台设备各算一个成本，返回成本最低的设备。

    等价 ``perstep_align._edge_device`` 的合成决策（确定性选一台），代表「对候选算
    决策成本 → 取 argmin」这一决策结构（**非论文真实 score 前向**）。
    """
    cost = {"d0": 1.0, "d1": 0.8, "d2": 1.2}
    return min(cost, key=lambda k: (cost[k], k))  # argmin（字典序破并列）


def adapter_convert_step_once() -> None:
    """AgentRouter adapter 的 ``convert_step``（轨迹 → device_bank 行）计时参照。

    这是**轨迹转换开销**（不是路由决策本身），仅作对照：证明 adapter 本身的格式化
    开销也可被同一脚手架计时。实际会 import 一次并用一条 smoke 轨迹反复转换。
    """
    from adapters.agentrouter_adapter import AgentRouterAdapter

    adapter = AgentRouterAdapter()
    step = {
        "instance_id": "smoke", "step_index": 0, "benchmark": "agentrouter",
        "selected_device_id": "device-strong", "selected_model_id": "model:deepseek-v4.1-flash:v1",
        "is_cloud": False, "context": "", "collected_at": "2026-12-26T00:00:00",
        "observations": {"model:deepseek-v4.1-flash:v1": {"success": True, "end_to_end_latency_ms": 100.0}},
    }
    adapter.convert_step(step)


# ---------------------------------------------------------------------------
# 汇总 + CLI
# ---------------------------------------------------------------------------

def bench(*, n_calls: int = 2000, repeat: int = 7, seed: int = 0) -> dict:
    """跑一遍本机计时，产出结构化结果 + 登记表交叉对照。``seed`` 保留（当前替身确定性，
    供未来接入带随机性的真实决策函数时固定复现）。"""
    _ = seed  # 当前结构替身确定性，seed 仅供未来真函数使用（显式保留参数语义）。
    cfg = ROH.load_config()
    return {
        "meta": {
            "script": "benchmarks/bench_router_overhead.py",
            "n_calls": n_calls,
            "repeat": repeat,
            "seed": seed,
            "note": (
                "计时对象 = 本仓结构替身决策函数 + adapter convert_step（非论文真实 score "
                "前向）。登记表 router_overhead.json 的 status 才是权威：AgentRouter=public "
                "(0.095–0.134ms)、EdgeRouter=unknown。接入真实 score 前向后把替身换成真函数"
                "即可得 measured 数字。"
            ),
        },
        "measured_structural_standins": {
            "agentrouter_ranking_score_ms": timeit(agentrouter_ranking_score, n_calls=n_calls, repeat=repeat),
            "edgerouter_pick_one_ms": timeit(edgerouter_pick_one, n_calls=n_calls, repeat=repeat),
            "agentrouter_adapter_convert_step_ms": timeit(
                adapter_convert_step_once, n_calls=n_calls, repeat=repeat
            ),
        },
        "registry_cross_reference": {
            "agentrouter": ROH.summary(ROH.profile("agentrouter"), cfg=cfg),
            "edgerouter": ROH.summary(ROH.profile("edgerouter"), cfg=cfg),
        },
    }


def _render_markdown(result: dict) -> str:
    lines: list[str] = []
    lines.append("# router_overhead 本机计时（结构替身，非论文真实 score）")
    lines.append("")
    m = result.get("measured_structural_standins") or {}
    lines.append("## 1. 结构替身计时（median / p95，ms/次决策）")
    lines.append("")
    lines.append("| 决策函数（结构替身） | median_ms | p95_ms | min_ms | max_ms |")
    lines.append("|---|---|---|---|---|")
    for name, stat in m.items():
        lines.append(
            f"| {name} | {stat['median_ms']:.4g} | {stat['p95_ms']:.4g} | "
            f"{stat['min_ms']:.4g} | {stat['max_ms']:.4g} |"
        )
    lines.append("")
    lines.append("## 2. 登记表交叉对照（权威值）")
    lines.append("")
    ref = result.get("registry_cross_reference") or {}
    lines.append("| 算法 | 登记 status | 决策时间 | source |")
    lines.append("|---|---|---|---|")
    for key, s in ref.items():
        t = s.get("decision_time_ms")
        t_s = "unknown" if t is None else (f"{t}ms" if not isinstance(t, dict) else f"{t['lo']}–{t['hi']}ms")
        lines.append(f"| {key} | {s.get('status')} | {t_s} | {s.get('source')} |")
    lines.append("")
    for note in [result.get("meta", {}).get("note", "")]:
        if note:
            lines.append(f"> {note}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m benchmarks.bench_router_overhead",
        description="router_overhead 本机计时（结构替身，可复跑）。",
    )
    ap.add_argument("--n-calls", type=int, default=2000, help="每批调用次数")
    ap.add_argument("--repeat", type=int, default=7, help="批数（跨批取 median/p95）")
    ap.add_argument("--seed", type=int, default=0, help="固定 seed（保留给未来真实决策函数）")
    ap.add_argument("--out", default=str(ROOT / "results" / "router_overhead_bench.json"),
                    help="结构化结果 JSON 输出路径")
    ap.add_argument("--report", default=str(ROOT / "results" / "router_overhead_bench.md"),
                    help="markdown 报告输出路径")
    args = ap.parse_args(argv)

    result = bench(n_calls=args.n_calls, repeat=args.repeat, seed=args.seed)

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")

    report = pathlib.Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(_render_markdown(result), encoding="utf-8")
    print(f"wrote {report}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
