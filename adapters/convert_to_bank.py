#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""legacy PAIR-only：把旧 h-*.json 的 device_log 重排成 DeviceRouterBench 的 step-level 行。

零硬编码：输入目录 / 场景映射 / 输出全走参数；设备名经 devices.json legacy_name 映射回抽象 id，
模型经端点映射（同模型时统一 m0）。messages 旧数据为空（未来由 collect_prefix_probe 补采）。**legacy PAIR-only**：仅适用于 PAIR 同模型旧数据；异模型 / 一设备多模型走 adapters/*_adapter.py。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent  # 仓库根目录（本文件在 adapters/ 下）
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402


def convert_case(case: dict, scenario_id: str, benchmark: str) -> list[dict]:
    rows = []
    log = sorted(case.get("device_log", []), key=lambda r: (r.get("t0") or 0, r.get("turn") or 0))
    total = len(log)
    for i, r in enumerate(log):
        raw = r.get("node") if r.get("node") is not None else r.get("scheduledOn")
        device_id = C.device_by_observable(raw)
        if device_id is None:  # 顺序匹配未配对的请求，无路由信息，跳过
            continue
        ep = C.endpoint_by_device(device_id) if device_id else None
        model_id = ep["model_id"] if ep else None
        rows.append({
            "id": "%s_step_%d" % (case["case"], i),
            "benchmark": benchmark,
            "instance_id": case["case"],
            "scenario_id": scenario_id,
            "step_index": i,
            "total_steps": total,
            "role": r.get("role") or "",
            "turn": r.get("turn") if r.get("turn") is not None else 0,
            "messages": r.get("messages") or [],
            "device_id": device_id,
            "model_id": model_id,
            "target_model_id": None,
            "scheduledOn": raw,
            "seconds": r.get("seconds") if r.get("seconds") is not None else 0.0,
            "t0": r.get("t0") if r.get("t0") is not None else 0.0,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True, help="旧 h-*.json 所在目录（只读）")
    ap.add_argument("--scenario-map", default=str(BASE / "scenario_map.json"))
    ap.add_argument("--benchmark", default="async_rbench")
    ap.add_argument("--output", default=str(BASE / "device_bank.jsonl"))
    args = ap.parse_args()

    scenario_map = C.load_scenario_map()
    input_dir = pathlib.Path(args.input_dir)
    out = pathlib.Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    total = 0
    with open(out, "w", encoding="utf-8") as f:
        for fname, scenario_id in scenario_map.items():
            if fname.startswith("_"):
                continue
            p = input_dir / fname
            if not p.exists():
                print("[skip] %s 不存在" % p, flush=True)
                continue
            cases = json.load(open(p, encoding="utf-8"))
            for case in cases:
                if "error" in case:
                    continue
                for row in convert_case(case, scenario_id, args.benchmark):
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    total += 1
    print("wrote %s (%d 行)" % (out, total))


if __name__ == "__main__":
    main()