#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T9 真机延迟采样 → device_bank step 行 + device_model_table 标称回填。

消费 ``upstream/capture_latency.py`` 输出的真机延迟采样 JSONL（每条含
``ttft_ms``/``itl_ms``/``total_ms`` + ``state_snapshot``），做两件事：

1. **回填 device_bank 行（实测）**：每条采样 → 一条 step 行，``latency_measured=true``、
   ``seconds=total_ms/1000``、``latency_ms=total_ms``、``ttft_ms``/``itl_ms``、
   ``state_snapshot``、``deployment_id``/``quant_id`` 落位（延迟-状态同行关联可查）。
2. **回填 device_model_table 标称（T3 口径）**：按 (device, model, deployment) 聚合，
   ``ttft_ms=中位数(ttft_ms)``、``itl_ms_per_tok=中位数(itl_ms)``、``tps=1000/itl``，
   两者齐备才把 ``status`` 置 ``nominal``。

**不编造红线**：只回填采样确实覆盖的条目；缺失/非法采样直接拒绝（``ValueError``）；
未采到的 device_model_table 条目保持 ``status=placeholder``（数值 null）。单 token 采样
（``itl_ms=null``）不产出 ``itl_ms_per_tok``，因此不置 ``nominal``。

纯函数 + CLI；零硬编码（抽象 id 走 ``constants``/配置，不回填未登记条目）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
from collections import defaultdict
from typing import Any, Iterable

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402


# ---------------------------------------------------------------------------
# 采样校验（不编造红线）
# ---------------------------------------------------------------------------

def _num(v: Any) -> float | None:
    """非 bool 数值 → float，否则 None。"""
    if isinstance(v, bool) or v is None:
        return None
    return float(v) if isinstance(v, (int, float)) else None


def validate_sample(s: dict[str, Any]) -> None:
    """校验采样记录必须字段；缺失/负值 → ``ValueError``（不编造）。

    ``itl_ms`` 允许 null（单 token 无 token 间时延）；给值则必须非负。
    """
    for k in ("device_id", "model_id", "deployment_id"):
        if not s.get(k):
            raise ValueError(f"采样缺 {k!r}")
    for k in ("ttft_ms", "total_ms"):
        v = _num(s.get(k))
        if v is None or v < 0:
            raise ValueError(f"采样 {k!r} 缺失/非法（负值或非数值）")
    if s.get("itl_ms") is not None:
        v = _num(s.get("itl_ms"))
        if v is None or v < 0:
            raise ValueError("采样 itl_ms 非法（负值或非数值）")
    state = s.get("state_snapshot")
    if state is not None and not isinstance(state, dict):
        raise ValueError("state_snapshot 必须是对象")


# ---------------------------------------------------------------------------
# 采样 → device_bank 行（实测）
# ---------------------------------------------------------------------------

def sample_to_row(
    s: dict[str, Any],
    *,
    total_steps: int,
    scenario_id: str = "s3",
    benchmark: str = "latency_probe",
) -> dict[str, Any]:
    """一条已校验采样 → 一条 device_bank step 行（``latency_measured=true``）。"""
    validate_sample(s)
    total_ms = _num(s["total_ms"])
    prompt_id = int(s.get("prompt_id", 0))
    deployment_id = s["deployment_id"]
    row: dict[str, Any] = {
        "id": f"{s['device_id']}-{s['model_id']}-{deployment_id}-{prompt_id}",
        "benchmark": benchmark,
        "instance_id": f"{s['device_id']}-{s['model_id']}-{deployment_id}",
        "scenario_id": scenario_id,
        "step_index": prompt_id,
        "total_steps": max(1, total_steps),
        "role": "probe",
        "turn": prompt_id + 1,
        "messages": [],
        "device_id": s["device_id"],
        "model_id": s["model_id"],
        "target_model_id": None,
        "scheduledOn": "",
        "seconds": total_ms / 1000.0,
        "t0": _num(s.get("t0")) if _num(s.get("t0")) is not None else 0.0,
        "latency_kind": "wall_s",
        "latency_measured": True,
        "latency_ms": total_ms,
        "ttft_ms": _num(s["ttft_ms"]),
        "is_cloud": False,
        "is_composite": False,
        "state_snapshot": s.get("state_snapshot") or {},
        "deployment_id": deployment_id,
    }
    if _num(s.get("itl_ms")) is not None:
        row["itl_ms"] = _num(s["itl_ms"])
    if s.get("quant_id") is not None:
        row["quant_id"] = s["quant_id"]
    return row


def samples_to_rows(
    samples: Iterable[dict[str, Any]],
    *,
    scenario_id: str = "s3",
    benchmark: str = "latency_probe",
) -> list[dict[str, Any]]:
    """采样 → device_bank 行列表；``total_steps`` = 该 (device,model,deployment) 采样数。"""
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for s in samples:
        groups[(s["device_id"], s["model_id"], s["deployment_id"])].append(s)
    rows: list[dict[str, Any]] = []
    for group in groups.values():
        for s in group:
            rows.append(
                sample_to_row(
                    s,
                    total_steps=len(group),
                    scenario_id=scenario_id,
                    benchmark=benchmark,
                )
            )
    return rows


# ---------------------------------------------------------------------------
# 采样 → device_model_table 标称聚合（T3 口径）
# ---------------------------------------------------------------------------

def aggregate_nominal(
    samples: Iterable[dict[str, Any]],
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """按 (device, model, deployment) 聚合标称值（中位数，T3 静态谱口径）。

    - ``ttft_ms``       = 中位数(ttft_ms)；
    - ``itl_ms_per_tok``= 中位数(itl_ms)（单 token 采样 itl=null 不参与）；
    - ``tps``           = 1000 / itl_ms_per_tok（itl>0 时才给）。
    值缺失的键给 None，回填时据此决定是否置 ``nominal``。
    """
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for s in samples:
        validate_sample(s)
        groups[(s["device_id"], s["model_id"], s["deployment_id"])].append(s)

    nominal: dict[tuple[str, str, str], dict[str, Any]] = {}
    for key, ss in groups.items():
        ttft = [_num(s["ttft_ms"]) for s in ss if _num(s["ttft_ms"]) is not None]
        itl = [_num(s["itl_ms"]) for s in ss if _num(s["itl_ms"]) is not None]
        entry: dict[str, Any] = {
            "ttft_ms": None,
            "itl_ms_per_tok": None,
            "tps": None,
            "n": len(ss),
        }
        if ttft:
            entry["ttft_ms"] = round(statistics.median(ttft), 3)
        if itl:
            itl_med = statistics.median(itl)
            entry["itl_ms_per_tok"] = round(itl_med, 3)
            if itl_med > 0:
                entry["tps"] = round(1000.0 / itl_med, 3)
        nominal[key] = entry
    return nominal


def backfill_table(
    table: dict[str, Any],
    nominal: dict[tuple[str, str, str], dict[str, Any]],
) -> tuple[dict[str, Any], int]:
    """回填 device_model_table 标称值，返回 (新表, 回填条目数)。

    只改采样覆盖且已在表里的条目；``ttft_ms`` 与 ``itl_ms_per_tok`` 两者齐备才置
    ``status=nominal``。未采样/未登记条目保持原样（``placeholder``），不编造、不新增。
    """
    out = dict(table)
    items = [dict(p) for p in table.get("device_model_table", [])]
    changed = 0
    for p in items:
        agg = nominal.get((p["device_id"], p["model_id"], p["deployment_id"]))
        if agg is None:
            continue
        if agg["ttft_ms"] is not None:
            p["ttft_ms"] = agg["ttft_ms"]
        if agg["itl_ms_per_tok"] is not None:
            p["itl_ms_per_tok"] = agg["itl_ms_per_tok"]
        if agg["tps"] is not None:
            p["tps"] = agg["tps"]
        if agg["ttft_ms"] is not None and agg["itl_ms_per_tok"] is not None:
            p["status"] = "nominal"
            changed += 1
    out["device_model_table"] = items
    return out, changed


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _read_jsonl(path: str | pathlib.Path) -> list[dict[str, Any]]:
    p = pathlib.Path(path)
    return [
        json.loads(line)
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python latency_backfill.py",
        description="T9 真机延迟采样 → device_bank 行 + device_model_table 标称回填。",
    )
    ap.add_argument("--samples", required=True, help="capture_latency.py 输出的采样 JSONL")
    ap.add_argument("--output-bank", required=True, help="输出 device_bank 延迟采样 JSONL")
    ap.add_argument("--table", default=str(BASE / "device_model_table.json"), help="device_model_table.json 路径")
    ap.add_argument("--update-table", action="store_true", help="把标称值写回 device_model_table.json")
    ap.add_argument("--dry-run", action="store_true", help="只预览标称聚合，不写回 table")
    ap.add_argument("--scenario-id", default="s3", help="device_bank 行的 scenario_id")
    ap.add_argument("--benchmark", default="latency_probe", help="device_bank 行的 benchmark")
    args = ap.parse_args()

    samples = _read_jsonl(args.samples)
    rows = samples_to_rows(samples, scenario_id=args.scenario_id, benchmark=args.benchmark)

    out = pathlib.Path(args.output_bank)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    nominal = aggregate_nominal(samples)
    print(f"wrote {out}（{len(rows)} 行实测延迟采样）")
    for key, agg in sorted(nominal.items(), key=lambda kv: str(kv[0])):
        print(
            f"  标称 {key}: ttft={agg['ttft_ms']}ms itl={agg['itl_ms_per_tok']}ms/tok "
            f"tps={agg['tps']} n={agg['n']}"
        )

    if args.dry_run:
        print("[dry-run] 不写回 device_model_table.json")
        return 0
    if args.update_table:
        table_path = pathlib.Path(args.table)
        table = json.loads(table_path.read_text(encoding="utf-8"))
        new_table, changed = backfill_table(table, nominal)
        table_path.write_text(
            json.dumps(new_table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"回填 device_model_table.json：{changed} 条置 nominal（其余保持 placeholder）")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
