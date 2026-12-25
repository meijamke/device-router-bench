#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建离线 ``answer_table.json``（T1 输出物）。

``answer_table[prefix_id][model_id][quant_id] = { correct, tokens_in, tokens_out }``。

构建流程：

1. 加载共同 workload（mtrag/qmsum 338 prefix）+ 候选 ``(model, quant)`` 清单；
2. 可选合并采集产出——``runs``（每 ``(prefix, model, quant)`` 的 ``tokens_in/out``）
   与 ``verdicts``（每 ``(prefix, model, quant)`` 的 ``correct`` + ``method``）——
   未提供时 ``correct=None``、tokens=0（结构占位，尚未采集，不猜）；
3. 用 ``split_by_dataset_then_prompt`` 计算固定 train/test 划分并写进 meta；
4. 写 ``answer_table.json``（``{meta, table}``），meta 记录覆盖范围 / judge / 切分 /
   license 结论，供 4 个 per-step 算法做结构对齐。

用法：``python -m answertable.build --out data/answertable/answer_table.json``。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from collections import Counter
from typing import Any, Iterable, Mapping

from .candidates import load_candidates
from .judge import DEFAULT_JUDGE_MODEL_ID
from .split import SplitResult, split_by_dataset_then_prompt
from .types import ANSWER_TABLE_SCHEMA_VERSION, AnswerEntry, AnswerTable, new_answer_table
from .workload import (
    QUESTION_BANK_SHA256,
    EXPECTED_COUNTS,
    EXPECTED_TOTAL_PREFIX,
    load_workload,
    prefix_id,
)

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_OUT = BASE.parent / "data" / "answertable" / "answer_table.json"

# 借用数据集的 license 结论（issue #37 验收标准 4，联动 T7）。
_LICENSES: dict[str, str] = {
    "twinrouterbench": "Apache-2.0（CommonstackAI/TwinRouterBench；HF Amorph/TwinRouterBench 同源）",
    "mtrag": "Apache-2.0（IBM/mt-rag-benchmark）",
    "qmsum": "MIT（Yale-LILY/QMSum）",
}


def build_answer_table(
    records: Iterable[Mapping[str, Any]],
    candidates: Iterable[Any],
    *,
    runs: Mapping[tuple[str, str, str], Mapping[str, Any]] | None = None,
    verdicts: Mapping[tuple[str, str, str], Mapping[str, Any]] | None = None,
) -> AnswerTable:
    """从 workload + 候选清单构建 answer_table（纯函数）。

    ``runs``/``verdicts`` 键为 ``(prefix_id, model_id, quant_id)``；缺失时填结构占位。
    """
    runs = runs or {}
    verdicts = verdicts or {}
    table: AnswerTable = new_answer_table()
    for record in records:
        pid = prefix_id(record)
        model_cols: dict[str, dict[str, AnswerEntry]] = {}
        for c in candidates:
            key = (pid, c.model_id, c.quant_id)
            run = runs.get(key, {})
            verdict = verdicts.get(key, {})
            entry = AnswerEntry(
                correct=verdict.get("correct"),
                tokens_in=int(run.get("tokens_in", 0) or 0),
                tokens_out=int(run.get("tokens_out", 0) or 0),
            )
            model_cols.setdefault(c.model_id, {})[c.quant_id] = entry
        table[pid] = model_cols
    return table


def _table_to_json(table: AnswerTable) -> dict[str, Any]:
    return {
        pid: {mid: {qid: e.to_dict() for qid, e in qcols.items()} for mid, qcols in mcols.items()}
        for pid, mcols in table.items()
    }


def build_meta(
    records: list[Mapping[str, Any]],
    candidates: Iterable[Any],
    split: SplitResult,
) -> dict[str, Any]:
    counts = Counter(str(r.get("benchmark")) for r in records)
    cand_list = [
        {
            "model_id": c.model_id,
            "quant_id": c.quant_id,
            "tier": c.tier,
            "api_model": c.api_model,
        }
        for c in candidates
    ]
    return {
        "schema": ANSWER_TABLE_SCHEMA_VERSION,
        "workload": {
            "source": "TwinRouterBench 静态 track question_bank.jsonl（mtrag+qmsum）",
            "source_sha256": QUESTION_BANK_SHA256,
            "benchmarks": {k: counts.get(k, 0) for k in EXPECTED_COUNTS},
            "total_prefix": len(records),
            "expected_total_prefix": EXPECTED_TOTAL_PREFIX,
        },
        "candidates": cand_list,
        "judge": {
            "methods": ["exact_match", "arithmetic", "open_ended"],
            "open_ended_prompt": "open_ended_judge_v1（TwinRouterBench，Apache-2.0）",
            "default_judge_model_id": DEFAULT_JUDGE_MODEL_ID,
            "note": "exact_match/arithmetic 为确定性 scorer（逐实例可复算）；mtrag/qmsum 开放域用 open_ended LLM-judge（固定模型+固定 prompt rubric）。",
        },
        "split": {
            "method": "split_by_dataset_then_prompt",
            "seed": split.seed,
            "train_frac": split.train_frac,
            "train": list(split.train),
            "test": list(split.test),
        },
        "license": _LICENSES,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m answertable.build",
        description="构建离线 answer_table.json（mtrag/qmsum 338 prefix × 候选 model/quant）。",
    )
    ap.add_argument("--out", default=str(DEFAULT_OUT), help=f"输出路径（默认 {DEFAULT_OUT}）")
    ap.add_argument("--data-dir", default=None, help="TwinRouterBench 数据目录（默认缓存目录）")
    ap.add_argument("--seed", type=int, default=0, help="切分 seed（默认 0）")
    ap.add_argument("--train-frac", type=float, default=0.8, help="train 比例（默认 0.8）")
    ap.add_argument("--candidates", default=None, help="候选配置 JSON（默认 answertable/candidates.json）")
    args = ap.parse_args()

    try:
        records = load_workload(args.data_dir)
    except FileNotFoundError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    if len(records) != EXPECTED_TOTAL_PREFIX:
        print(
            f"[失败] workload 前缀数 {len(records)} ≠ 期望 {EXPECTED_TOTAL_PREFIX}",
            file=sys.stderr,
        )
        return 1

    candidates = load_candidates(args.candidates)
    split = split_by_dataset_then_prompt(records, seed=args.seed, train_frac=args.train_frac)
    table = build_answer_table(records, candidates)
    meta = build_meta(records, candidates, split)

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"meta": meta, "table": _table_to_json(table)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {out}（prefix {len(records)}，候选 {len(candidates)} 列）")
    print(f"split: train {len(split.train)} / test {len(split.test)}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
