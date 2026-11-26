#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把历史 h-*.json 的 device_log 重排成 DeviceRouterBench 的 device_bank.jsonl。

零硬编码：输入目录 / 场景映射 / 设备池 / 输出路径全走参数或配置。
设备观测值（旧数据里的名字 或 新数据里的 UUID）经 devices.json 的 uuid/legacy_name 映射回抽象 id。
"""
from __future__ import annotations

import argparse
import json
import pathlib


def build_observed_map(devices: list[dict]) -> dict[str, str]:
    """{观测值(uuid 或 legacy_name): 抽象 id}"""
    m: dict[str, str] = {}
    for d in devices:
        if d.get("uuid"):
            m[d["uuid"]] = d["id"]
        if d.get("legacy_name"):
            m[d["legacy_name"]] = d["id"]
    return m


def convert_case(case: dict, scenario_id: str, observed_map: dict[str, str],
                 benchmark: str) -> list[dict]:
    rows = []
    log = sorted(case.get("device_log", []), key=lambda r: (r.get("t0") or 0, r.get("turn") or 0))
    total = len(log)
    for i, r in enumerate(log):
        raw = r.get("node") if r.get("node") is not None else r.get("scheduledOn")
        rows.append({
            "id": "%s_step_%d" % (case["case"], i),
            "benchmark": benchmark,
            "instance_id": case["case"],
            "scenario_id": scenario_id,
            "step_index": i,
            "total_steps": total,
            "messages": r.get("messages") or [],
            "role": r.get("role") or "",
            "turn": r.get("turn") if r.get("turn") is not None else 0,
            "target_device": None,
            "target_device_id": None,
            "scheduledOn": raw,
            "scheduledOn_name": observed_map.get(raw),
            "seconds": r.get("seconds") if r.get("seconds") is not None else 0.0,
            "t0": r.get("t0") if r.get("t0") is not None else 0.0,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--scenario-map", required=True)
    ap.add_argument("--devices", default=str(pathlib.Path(__file__).resolve().parent / "devices.json"))
    ap.add_argument("--benchmark", default="async_rbench")
    ap.add_argument("--output", default=str(pathlib.Path(__file__).resolve().parent / "device_bank.jsonl"))
    args = ap.parse_args()

    devices = json.load(open(args.devices, encoding="utf-8"))["devices"]
    observed_map = build_observed_map(devices)
    scenario_map = json.load(open(args.scenario_map, encoding="utf-8"))

    input_dir = pathlib.Path(args.input_dir)
    out = pathlib.Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    total_rows = 0
    with open(out, "w", encoding="utf-8") as f:
        for fname, scenario_id in scenario_map.items():
            if fname.startswith("_"):  # 跳过 _comment 等元数据键
                continue
            p = input_dir / fname
            if not p.exists():
                print("[skip] %s 不存在" % p, flush=True)
                continue
            cases = json.load(open(p, encoding="utf-8"))
            for case in cases:
                if "error" in case:
                    continue  # 跳过失败 case（mab-cross 超时等）
                for row in convert_case(case, scenario_id, observed_map, args.benchmark):
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    total_rows += 1
    print("wrote %s (%d 行)" % (out, total_rows))


if __name__ == "__main__":
    main()