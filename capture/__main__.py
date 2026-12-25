#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""``python -m capture`` CLI：跑一次 T11 采集（默认 Mock 后端做结构验证）。

用法示例：

    # 结构验证（Mock 后端，latency_measured=false，产物不是真实数据）
    python -m capture --prefixes data/capture_prefixes.jsonl \
        --out results/new_multimodel_bank.mock.jsonl --budget-max-prefixes 20

    # 真机采集（需自备实现 InferenceBackend 的后端入口；本 CLI 不内置，见 docs）
    python -m capture --backend-module my_real_backend --prefixes ... --out ...

诚实边界：本 CLI 只内置 ``mock`` 后端。真实延迟 / 真实 correct 需真机后端；无真机条件时
如实标注阻塞（见 ``docs/多模型真机采集-设计与预算.md``），不编造数值。
"""
from __future__ import annotations

import argparse
import importlib
import json
import pathlib
import random
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from capture.backend import InferenceBackend, MockBackend  # noqa: E402
from capture.budget import SamplingBudget  # noqa: E402
from capture.runner import Prefix, emit_bank, run_capture  # noqa: E402
from capture.spec import CaptureSpec  # noqa: E402


def _load_prefixes(path: pathlib.Path) -> list[Prefix]:
    """从 JSONL 读前缀：每行 {id, messages, reference?, judge_method?}。"""
    prefixes: list[Prefix] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        o = json.loads(line)
        prefixes.append(
            Prefix(
                id=str(o["id"]),
                messages=list(o.get("messages") or []),
                reference=o.get("reference"),
                judge_method=str(o.get("judge_method") or "exact"),
            )
        )
    return prefixes


def _deterministic_judge(prefix: Prefix, output: str | None) -> bool | None:
    """内置 judge（结构验证用）：exact/arithmetic 确定性打分；无 reference → None。

    开放域（open_ended）的 LLM-judge 见 ``answertable/judge.py``（T1），采集真机数据时
    按 workload 分派，本 CLI 不内置 LLM-judge（需 judge client，见设计文档）。
    """
    if output is None:
        return None
    if prefix.judge_method == "open_ended":
        return None  # 需 LLM-judge，本 CLI 不内置 → 如实未判定
    if prefix.reference is None:
        return None
    if prefix.judge_method == "arithmetic":
        try:
            return abs(float(output.strip()) - float(prefix.reference)) < 1e-6
        except (ValueError, TypeError):
            return None
    # exact：归一化后精确比对
    import re

    norm = lambda s: re.sub(r"\s+", "", str(s)).strip().lower()  # noqa: E731
    return norm(output) == norm(prefix.reference)


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m capture",
        description="T11 多模型 + correct + 真实延迟真机采集（默认 Mock 结构验证）。",
    )
    ap.add_argument("--prefixes", required=True, help="前缀 JSONL（{id,messages,reference?,judge_method?}）")
    ap.add_argument("--out", required=True, help="输出 device_bank JSONL 路径")
    ap.add_argument("--scenarios", default="s4", help="逗号分隔场景 id，默认 s4（异模型）")
    ap.add_argument("--benchmark", default="agentrouter", help="落行的 benchmark 名")
    ap.add_argument("--budget-max-prefixes", type=int, default=50)
    ap.add_argument("--budget-max-steps", type=int, default=3)
    ap.add_argument("--budget-max-total", type=int, default=150)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--backend-module", default=None,
                    help="可选：实现 InferenceBackend 的模块路径（真机后端）；缺省用 MockBackend")
    args = ap.parse_args()

    budget = SamplingBudget(
        max_prefixes=args.budget_max_prefixes,
        max_steps_per_prefix=args.budget_max_steps,
        max_total_steps=args.budget_max_total,
        seed=args.seed,
    )
    spec = CaptureSpec(
        scenario_ids=tuple(s.strip() for s in args.scenarios.split(",") if s.strip()),
        benchmark=args.benchmark,
    )
    prefixes = _load_prefixes(pathlib.Path(args.prefixes))

    backend: InferenceBackend
    if args.backend_module:
        mod = importlib.import_module(args.backend_module)
        backend = mod.build_backend() if hasattr(mod, "build_backend") else mod  # type: ignore[assignment]
    else:
        backend = MockBackend()

    rows = run_capture(
        prefixes=prefixes,
        spec=spec,
        budget=budget,
        backend=backend,
        judge=_deterministic_judge,
    )
    n = emit_bank(rows, args.out)
    measured = sum(1 for r in rows if r.get("latency_measured"))
    models = sorted({r["model_id"] for r in rows if r.get("model_id")})
    print(
        f"wrote {args.out} ({n} 行；模型 {models}；实测行 {measured}/{n})"
    )
    if isinstance(backend, MockBackend):
        print("⚠️ 使用 MockBackend：latency_measured=false、correct 为合成值，仅供结构验证，不是真实数据。")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
