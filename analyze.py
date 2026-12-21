#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 1 层：设备×模型观测分析（任何场景都做）。

从 device_bank.jsonl 输出：
  1) 每场景设备占比；2) 每 agent × device × model 累计耗时（三维）；3) 每场景平均墙钟。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from collections import Counter, defaultdict

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))


def analyze(rows: list[dict]) -> dict:
    # 1) 每场景设备占比（含模型维度）
    scenario_device = defaultdict(Counter)
    scenario_model = defaultdict(Counter)
    # 2) 每 agent × device × model 累计耗时
    agent_time = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    # 3) 每场景每 instance 的墙钟（t0 跨度）
    scenario_spans = defaultdict(list)
    case_span = defaultdict(lambda: [float("inf"), float("-inf")])

    for r in rows:
        sid = r["scenario_id"]
        scenario_device[sid][r["device_id"]] += 1
        scenario_model[sid][r["model_id"]] += 1
        agent_time[r["role"]][r["device_id"]][r["model_id"]] += r["seconds"]
        # 墙钟跨度
        lo, hi = case_span[(sid, r["instance_id"])]
        case_span[(sid, r["instance_id"])] = [
            min(lo, r["t0"]),
            max(hi, r["t0"] + r["seconds"]),
        ]

    for (sid, _), (lo, hi) in case_span.items():
        scenario_spans[sid].append(round(hi - lo, 1))

    return {
        "device_ratio": {sid: dict(c) for sid, c in sorted(scenario_device.items())},
        "model_ratio": {sid: dict(c) for sid, c in sorted(scenario_model.items())},
        "agent_device_model_time": {
            role: {dev: dict(mods) for dev, mods in sorted(d.items(), key=lambda kv: str(kv[0]))}
            for role, d in sorted(agent_time.items())
        },
        "avg_wall_by_scenario": {
            sid: round(sum(spans) / len(spans), 1) for sid, spans in sorted(scenario_spans.items())
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default=str(BASE / "device_bank.jsonl"))
    ap.add_argument("--out", default=str(BASE / "analysis.json"))
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.bank, encoding="utf-8") if l.strip()]
    result = analyze(rows)

    out = pathlib.Path(args.out)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("设备占比:", json.dumps(result["device_ratio"], ensure_ascii=False))
    print("模型占比:", json.dumps(result["model_ratio"], ensure_ascii=False))
    print("平均墙钟/场景:", json.dumps(result["avg_wall_by_scenario"], ensure_ascii=False))
    print("每 agent × device × model 耗时: 见 %s" % out)


if __name__ == "__main__":
    main()