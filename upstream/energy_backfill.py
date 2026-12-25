#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把真机能耗采样聚合回填 ``device_model_table.json`` 的 ``energy_j_per_tok``（标称，T10）。

输入：``upstream/energy_capture.py`` 产出的能耗采样记录 JSONL（每条含
``device_id/model_id/deployment_id/energy_j/tokens_out``）。
聚合：``energy_j_per_tok = energy_j / tokens_out``，按 (device, model, deployment) 取均值
（多 seed 合并取均值，对应 R2 可复现性纪律）。
输出：更新 ``device_model_table.json`` 对应项的 ``energy_j_per_tok``，``status`` 由
``placeholder`` 置 ``nominal``。

⚠️ 无真机环境不要运行回填（会把空/占位数据写坏表）：默认 ``--dry-run`` 只打印将写入内容，
不落盘；有真机且采样数据非空时用 ``--apply`` 写回。不编造数值。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import constants  # noqa: E402


def _per_tok(rec: dict) -> float | None:
    """取一条采样记录的每 token 能耗（优先用预计算的 energy_j_per_tok，否则重算）。"""
    if rec.get("energy_j_per_tok") is not None:
        return float(rec["energy_j_per_tok"])
    energy_j = rec.get("energy_j")
    tokens_out = rec.get("tokens_out")
    if energy_j is not None and isinstance(tokens_out, int) and tokens_out >= 1:
        return constants.energy_j_per_token(float(energy_j), tokens_out)
    return None


def aggregate_energy_per_tok(records: list[dict]) -> dict[tuple[str, str, str], dict]:
    """按 (device, model, deployment) 聚合每 token 能耗均值。

    返回 ``{(device_id, model_id, deployment_id): {"mean_j_per_tok": float, "n_samples": int}}``。
    跳过 energy_j 缺失（未采集）的记录，不把 None 当 0。
    """
    acc: dict[tuple[str, str, str], list[float]] = {}
    for rec in records:
        key = (rec.get("device_id"), rec.get("model_id"), rec.get("deployment_id"))
        if any(v is None for v in key):
            continue
        v = _per_tok(rec)
        if v is None:
            continue
        acc.setdefault(key, []).append(v)
    out: dict[tuple[str, str, str], dict] = {}
    for key, vals in acc.items():
        out[key] = {"mean_j_per_tok": float(sum(vals) / len(vals)), "n_samples": len(vals)}
    return out


def backfill(
    profiles: list[dict], aggregates: dict[tuple[str, str, str], dict], apply: bool = False
) -> list[dict]:
    """把聚合均值写回静态谱行；仅当 (device, model, deployment) 有实测采样时回填。

    ``apply=False`` 返回「将写入」的预览（不落盘）；``apply=True`` 就地更新并置 ``status=nominal``。
    """
    updated = [dict(p) for p in profiles]
    for p in updated:
        key = (p["device_id"], p["model_id"], p["deployment_id"])
        agg = aggregates.get(key)
        if agg is None:
            continue
        if apply:
            p["energy_j_per_tok"] = agg["mean_j_per_tok"]
            p["status"] = "nominal"
            if not p.get("note"):
                p["note"] = f"T10 真机能耗回填：{agg['n_samples']} 样本均值"
    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填 device_model_table 的 energy_j_per_tok（T10）")
    parser.add_argument("--records", required=True, help="energy_capture.py 产出的采样记录 JSONL")
    parser.add_argument("--table", default="device_model_table.json", help="静态谱路径")
    parser.add_argument("--apply", action="store_true", help="写回（默认 dry-run 只打印预览）")
    args = parser.parse_args(argv)

    records = [
        json.loads(line)
        for line in pathlib.Path(args.records).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    aggregates = aggregate_energy_per_tok(records)

    table_path = pathlib.Path(args.table)
    raw = json.loads(table_path.read_text(encoding="utf-8"))
    profiles = raw["device_model_table"]

    preview = backfill(profiles, aggregates, apply=False)
    if not aggregates:
        print("无实测采样（energy_j 全缺失）→ 不写任何数值。请先在有真机的环境跑 energy_capture.py。")
        return 0

    for p in preview:
        key = (p["device_id"], p["model_id"], p["deployment_id"])
        if key in aggregates:
            agg = aggregates[key]
            print(f"[{'apply' if args.apply else 'preview'}] {p['device_id']}/{p['model_id']}/"
                  f"{p['deployment_id']}: energy_j_per_tok = {agg['mean_j_per_tok']:.6f} "
                  f"(n={agg['n_samples']}, status {'nominal' if args.apply else 'placeholder→nominal'})")

    if args.apply:
        raw["device_model_table"] = backfill(profiles, aggregates, apply=True)
        table_path.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        print("\n（dry-run）未落盘。确认无误后加 --apply 写回。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
