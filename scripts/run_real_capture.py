#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 真机采集入口（本地 Ollama 原生 ``/api/chat`` 端点）。

这是「真机采集期组件」（采集脚本，同 ``capture/``，不在红线约束的 benchmark/分析层内；
红线见 ARCHITECTURE.md §9，采集脚本可含端点/模型名）。用 :class:`capture.backend.OllamaChatBackend` 走本地 Ollama 的原生
``/api/chat``，真实计时（``measured=True`` → ``latency_measured=true``），
对一组确定性算术题用数值抽取 judge 判 ``correct``（真判，不编造）。

用法：
    python scripts/run_real_capture.py \
        --base-url http://127.0.0.1:11434 \
        --model-map '{"m1":"qwen3:0.6b","m2":"qwen3:1.7b"}' \
        --out results/new_multimodel_bank.jsonl

诚实边界：本脚本只承诺「端到端墙钟真实计时 + 数值确定性判题」；具体模型是本地可达的
真实模型（非 config 的 35b 真机，见 docs/多模型真机采集-设计与预算.md §0 与采集记录）。
``--think`` 默认关思考（qwen3 思考模式会拖长单题到秒级~数十秒，且不对算术准确性负责）；
开启思考与否都是真实模型输出，只是「无 CoT 直接作答」与「带 CoT 作答」的差异。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from capture.backend import OllamaChatBackend  # noqa: E402
from capture.budget import SamplingBudget  # noqa: E402
from capture.runner import Prefix, emit_bank, run_capture  # noqa: E402
from capture.spec import CaptureSpec  # noqa: E402

# 确定性算术题（答案唯一整数，judge 数值抽取即真判）。题面要求「只答数字」以利判题。
QUESTIONS = [
    ("q001", "What is 2 + 2? Answer with only the number.", "4"),
    ("q002", "What is 3 + 4? Answer with only the number.", "7"),
    ("q003", "What is 10 - 3? Answer with only the number.", "7"),
    ("q004", "What is 5 * 5? Answer with only the number.", "25"),
    ("q005", "What is 6 * 7? Answer with only the number.", "42"),
    ("q006", "What is 8 + 9? Answer with only the number.", "17"),
    ("q007", "What is 100 / 4? Answer with only the number.", "25"),
    ("q008", "What is 12 * 12? Answer with only the number.", "144"),
    ("q009", "What is 47 + 29? Answer with only the number.", "76"),
    ("q010", "What is 15 * 13? Answer with only the number.", "195"),
    ("q011", "What is 365 - 178? Answer with only the number.", "187"),
    ("q012", "What is 7 * 13? Answer with only the number.", "91"),
    ("q013", "What is 256 / 16? Answer with only the number.", "16"),
    ("q014", "What is 19 * 19? Answer with only the number.", "361"),
    ("q015", "What is 144 + 256? Answer with only the number.", "400"),
    ("q016", "What is (3 + 5) * 7? Answer with only the number.", "56"),
    ("q017", "What is 12 * (8 - 3)? Answer with only the number.", "60"),
    ("q018", "What is (100 - 25) / 5? Answer with only the number.", "15"),
    ("q019", "What is 2**3 + 5 * 4? Answer with only the number.", "28"),
    ("q020", "What is 9 * 9 - 8 * 8? Answer with only the number.", "17"),
    ("q021", "What is 1000 / (5 * 4)? Answer with only the number.", "50"),
    ("q022", "What is (7 + 3) * (6 - 2)? Answer with only the number.", "40"),
    ("q023", "What is 3 * 4 + 5 * 6? Answer with only the number.", "42"),
    ("q024", "What is 11 * 11 - 10 * 10? Answer with only the number.", "21"),
]


def arithmetic_judge(prefix: Prefix, output: str | None) -> bool | None:
    """数值抽取 judge：取输出里最后一个数，与黄金答案比对；无数值 → None（不猜）。"""
    if output is None or prefix.reference is None:
        return None
    nums = re.findall(r"-?\d+(?:\.\d+)?", output)
    if not nums:
        return None
    try:
        val = float(nums[-1])
        ref = float(prefix.reference)
    except ValueError:
        return None
    return abs(val - ref) < 1e-6


def main() -> int:
    ap = argparse.ArgumentParser(prog="python scripts/run_real_capture.py")
    ap.add_argument("--base-url", default="http://127.0.0.1:11434")
    ap.add_argument("--model-map", default='{"m1":"qwen3:0.6b","m2":"qwen3:1.7b"}',
                    help="抽象 model_id → 真实模型名的 JSON 映射")
    ap.add_argument("--out", default=str(BASE / "results" / "new_multimodel_bank.jsonl"))
    ap.add_argument("--think", action="store_true", default=False,
                    help="开启 qwen3 思考模式（默认关，直接作答，加速且无 CoT）")
    ap.add_argument("--num-predict", type=int, default=128)
    ap.add_argument("--capture-tag", default="local_unconfigured",
                    help="采集口径标记：默认 local_unconfigured（本地未在 models.json 注册的真实模型）")
    ap.add_argument("--budget-max-prefixes", type=int, default=50)
    ap.add_argument("--budget-max-steps", type=int, default=2)
    ap.add_argument("--budget-max-total", type=int, default=100)
    args = ap.parse_args()

    model_map = json.loads(args.model_map)
    prefixes = [
        Prefix(id=qid, messages=[{"role": "user", "content": prompt}],
               reference=ref, judge_method="arithmetic")
        for qid, prompt, ref in QUESTIONS
    ]
    spec = CaptureSpec(
        scenario_ids=("s4",),
        models=tuple(model_map.keys()),   # 只采映射里的模型（本脚本 m1/m2 两档）
        benchmark="agentrouter",
    )
    budget = SamplingBudget(
        max_prefixes=args.budget_max_prefixes,
        max_steps_per_prefix=args.budget_max_steps,
        max_total_steps=args.budget_max_total,
        seed=0,
    )
    backend = OllamaChatBackend(
        base_url=args.base_url, model_map=model_map,
        think=args.think, num_predict=args.num_predict, timeout=90,
    )

    rows = run_capture(
        prefixes=prefixes, spec=spec, budget=budget,
        backend=backend, judge=arithmetic_judge, validate=True,
        served_models=dict(model_map),       # 抽象 id → 真实服务模型名（qwen3:0.6b 等）
        capture_tags={k: args.capture_tag for k in model_map},
    )
    n = emit_bank(rows, args.out)
    measured = sum(1 for r in rows if r.get("latency_measured"))
    judged = sum(1 for r in rows if r.get("correct") is not None)
    models = sorted({r["model_id"] for r in rows})
    print(f"wrote {args.out} ({n} 行；模型 {models}；实测 {measured}/{n}；已判定 correct {judged}/{n})")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
