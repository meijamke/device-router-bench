#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 AgentRouter 本机缓存回填 answer_table 的 ``correct`` + ``tokens_in/out``（T8 采集）。

数据源（仓库外，不进 git）：AgentRouter 缓存

- ``<cache>/verdicts.jsonl``：``{prefix_id, model_id(观测名), correct(True/False/None), ...}``
- ``<cache>/runs.jsonl``：``{prefix_id, model_id(观测名), api_model, status, input_tokens,
  output_tokens, ...}``

映射（解耦红线）：缓存 ``model_id`` 是观测名（如 ``model:qwen2.5-7b:v1``），**代码不
硬编码观测名 → 抽象 id**；而是走 ``runs.api_model`` → ``candidates.json`` 的
``api_model`` → 抽象 ``model_id`` 交叉核对（``api_model`` 只在配置层出现）。三档映射：

- ``Qwen/Qwen2.5-7B-Instruct`` → m1（弱）
- ``Qwen/Qwen2.5-32B-Instruct`` → m2（中）
- ``deepseek-ai/DeepSeek-V4.1-Flash`` → m0（强）

回填规则（结构级如实，不猜）：

- ``correct`` = verdicts 的 ``correct``（True/False **原样保留 None**，超时/失败的 None 不猜成 False）；
- ``tokens_in/tokens_out`` = runs 的 ``input_tokens/output_tokens``（int；缺失保留 0）；
- 只回填 answer_table 里已有的 (prefix, model, fp16) 单元格；缓存里超出 338 的额外
  prefix（实测 20 条，全为 m0/DeepSeek 且 correct=None）忽略不写入；
- 不改 meta.split / candidates / judge 结构，仅追加 ``meta.backfill`` 溯源块。

用法：

    python -m answertable.backfill --cache-dir "D:\\dsh_superagent\\agent-router\\.cache\\agentrouter"
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any, Mapping

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))

from answertable.candidates import load_candidates  # noqa: E402

DEFAULT_QUANT = "fp16"
DEFAULT_ANSWER_TABLE = BASE.parent / "data" / "answertable" / "answer_table.json"
VERDICTS_NAME = "verdicts.jsonl"
RUNS_NAME = "runs.jsonl"


def _load_jsonl(path: pathlib.Path) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_verdicts(cache_dir: str | pathlib.Path) -> dict[tuple[str, str], bool | None]:
    """verdicts.jsonl → ``{(prefix_id, 观测 model_id): correct}``。"""
    out: dict[tuple[str, str], bool | None] = {}
    for v in _load_jsonl(pathlib.Path(cache_dir) / VERDICTS_NAME):
        out[(v["prefix_id"], v["model_id"])] = v.get("correct")
    return out


def load_runs(cache_dir: str | pathlib.Path) -> dict[tuple[str, str], dict]:
    """runs.jsonl → ``{(prefix_id, 观测 model_id): {api_model, tokens_in, tokens_out, status}}``。"""
    out: dict[tuple[str, str], dict] = {}
    for r in _load_jsonl(pathlib.Path(cache_dir) / RUNS_NAME):
        out[(r["prefix_id"], r["model_id"])] = {
            "api_model": r.get("api_model"),
            "tokens_in": int(r.get("input_tokens") or 0),
            "tokens_out": int(r.get("output_tokens") or 0),
            "status": r.get("status"),
        }
    return out


def map_observables(
    runs: Mapping[tuple[str, str], Mapping[str, Any]],
    candidates: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """观测 ``model_id`` → 抽象 ``model_id``（经 runs.api_model → candidates.api_model 交叉核对）。

    返回 ``{观测 model_id: 抽象 model_id}``。核对失败（api_model 不在 candidates / 同一
    观测名撞到多个抽象 id / 三档未齐 m0+m1+m2）→ ``ValueError``，不静默错配。
    """
    api_to_abs = dict(candidates) if candidates else {
        c.api_model: c.model_id for c in load_candidates()
    }
    obs_to_abs: dict[str, str] = {}
    for (_prefix, obs), run in runs.items():
        api = run.get("api_model")
        if not api:
            raise ValueError(f"run 缺 api_model：观测名 {obs!r}")
        abs_id = api_to_abs.get(api)
        if abs_id is None:
            raise ValueError(f"api_model {api!r}（观测名 {obs!r}）不在 candidates.json")
        if obs in obs_to_abs and obs_to_abs[obs] != abs_id:
            raise ValueError(f"观测名 {obs!r} 撞到多个抽象 id：{obs_to_abs[obs]} vs {abs_id}")
        obs_to_abs[obs] = abs_id
    if set(obs_to_abs.values()) != {"m0", "m1", "m2"}:
        raise ValueError(f"观测名未齐三档 m0/m1/m2，实得 {sorted(set(obs_to_abs.values()))}")
    return obs_to_abs


def backfill(
    table: dict,
    verdicts: Mapping[tuple[str, str], bool | None],
    runs: Mapping[tuple[str, str], Mapping[str, Any]],
    obs_to_abs: Mapping[str, str],
    quant: str = DEFAULT_QUANT,
) -> dict:
    """把 verdicts/runs 回填进 ``table``（原地改 correct/tokens），返回回填统计。"""
    n_correct = 0
    n_tokens = 0
    per_model: dict[str, dict] = {}
    skipped_extra = 0
    missing_cells = 0

    for (prefix, obs), correct in verdicts.items():
        abs_id = obs_to_abs.get(obs)
        if abs_id is None or prefix not in table:
            skipped_extra += 1
            continue
        cell = table[prefix].get(abs_id, {}).get(quant)
        if cell is None:
            missing_cells += 1
            continue
        cell["correct"] = correct
        n_correct += 1
        per_model.setdefault(abs_id, {"True": 0, "False": 0, "None": 0})
        key = {True: "True", False: "False", None: "None"}[correct]
        per_model[abs_id][key] += 1

    for (prefix, obs), run in runs.items():
        abs_id = obs_to_abs.get(obs)
        if abs_id is None or prefix not in table:
            continue
        cell = table[prefix].get(abs_id, {}).get(quant)
        if cell is None:
            continue
        cell["tokens_in"] = run["tokens_in"]
        cell["tokens_out"] = run["tokens_out"]
        n_tokens += 1

    return {
        "n_correct_backfilled": n_correct,
        "n_tokens_backfilled": n_tokens,
        "per_model": per_model,
        "skipped_extra": skipped_extra,
        "missing_cells": missing_cells,
    }


def run(
    cache_dir: str | pathlib.Path,
    answer_table_path: str | pathlib.Path = DEFAULT_ANSWER_TABLE,
    out_path: str | pathlib.Path | None = None,
    quant: str = DEFAULT_QUANT,
    dry_run: bool = False,
) -> dict:
    """完整流程：读 → 映射核对 → 回填 → 写（或 dry-run）。返回报告 dict。"""
    doc = json.loads(pathlib.Path(answer_table_path).read_text(encoding="utf-8"))
    table = doc["table"]

    verdicts = load_verdicts(cache_dir)
    runs = load_runs(cache_dir)
    obs_to_abs = map_observables(runs)
    stats = backfill(table, verdicts, runs, obs_to_abs, quant)

    # 溯源块（不改 meta 既有结构，仅追加 backfill）。
    doc.setdefault("meta", {})
    doc["meta"]["backfill"] = {
        "source": {
            "verdicts": str(pathlib.Path(cache_dir) / VERDICTS_NAME),
            "runs": str(pathlib.Path(cache_dir) / RUNS_NAME),
        },
        "mapping": obs_to_abs,
        "quant": quant,
        "stats": stats,
        "run_at": datetime.now(timezone.utc).isoformat(),
    }

    if not dry_run:
        out = pathlib.Path(out_path) if out_path else pathlib.Path(answer_table_path)
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 校验：338 prefix 的每个候选列都应已回填 correct（None 也算已回填）。
    n_prefix = len(table)
    total_cells = n_prefix * 3
    unjudged = sum(
        1
        for p in table.values()
        for m in ("m0", "m1", "m2")
        if p.get(m, {}).get(quant, {}).get("correct") is None
    )
    return {
        "n_prefix": n_prefix,
        "total_cells": total_cells,
        "n_correct_backfilled": stats["n_correct_backfilled"],
        "n_tokens_backfilled": stats["n_tokens_backfilled"],
        "per_model": stats["per_model"],
        "skipped_extra": stats["skipped_extra"],
        "missing_cells": stats["missing_cells"],
        "remaining_unjudged": unjudged,
        "wrote": None if dry_run else str(out_path or answer_table_path),
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m answertable.backfill", description=__doc__)
    ap.add_argument("--cache-dir", required=True, help="AgentRouter 缓存目录（含 verdicts.jsonl / runs.jsonl）")
    ap.add_argument("--answer-table", default=str(DEFAULT_ANSWER_TABLE))
    ap.add_argument("--out", default=None, help="输出路径（默认覆盖 --answer-table）")
    ap.add_argument("--quant", default=DEFAULT_QUANT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    report = run(
        args.cache_dir,
        args.answer_table,
        args.out,
        args.quant,
        args.dry_run,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
