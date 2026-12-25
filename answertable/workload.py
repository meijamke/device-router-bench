#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TwinRouterBench 静态 track 下载 + 加载（mtrag/qmsum 338 prefix 共同 workload）。

per-step 组共同 workload：借 TwinRouterBench 静态 track 的 **mtrag(193) + qmsum(145)
= 338 prefix**（issue #37 验收口径），供 4 个 per-step 路由算法在同一质量矩阵上对齐。

数据源：Hugging Face ``Amorph/TwinRouterBench`` 的 ``question_bank.jsonl``（GitHub
``CommonstackAI/TwinRouterBench`` 的 ``data/static/question_bank.jsonl`` 同内容、同
SHA-256）。下载 + SHA-256 + 非空行数三重校验，幂等，落在仓库外缓存目录（不进 git）。

每条记录字段（``question_bank.jsonl``）：
``id / benchmark / scenario / instance_id / step_index / total_steps / messages /
target_tier / target_tier_id / benchmark_display / benchmark_subset /
benchmark_version / pipeline_stage / collector / collected_at / notes``。

- ``messages`` = router-visible 前缀（list of {role, content}），不含黄金参考答案；
- ``target_tier``（low/mid/mid_high/high → 0/1/2/3）= gold 路由档位（不是答案）。

用法：``python -m answertable.workload --data-dir <dir>``（下载 + 校验 + 统计）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Iterator, Mapping

from .paths import QUESTION_BANK_NAME, question_bank_path, twinrouterbench_dir

# per-step 组共同 workload（issue #37）：mtrag + qmsum。
WORKLOADS: tuple[str, ...] = ("mtrag", "qmsum")

# 每个 workload 的 prefix 数（TwinRouterBench manifest.json，加总 = 338）。
EXPECTED_COUNTS: dict[str, int] = {"mtrag": 193, "qmsum": 145}
EXPECTED_TOTAL_PREFIX: int = 338

# 静态 question_bank.jsonl 的 SHA-256（Hugging Face LFS oid；GitHub data/static/
# question_bank.jsonl 同内容），970 行。
QUESTION_BANK_SHA256 = "7e2870b5e2e5c801f6444c05a4311c9c9010e965016f6938f0bb5abc226252d0"
EXPECTED_TOTAL_LINES = 970

HF_REPO = "Amorph/TwinRouterBench"
HF_ENDPOINT_DEFAULT = "https://huggingface.co"
_USER_AGENT = "device-router-bench-twinrouterbench-download"


def _question_bank_url() -> str:
    """静态 question_bank.jsonl 的下载地址（网络受限可设 ``HF_ENDPOINT`` 走镜像）。"""
    endpoint = os.environ.get("HF_ENDPOINT", HF_ENDPOINT_DEFAULT).rstrip("/")
    return f"{endpoint}/datasets/{HF_REPO}/resolve/main/{QUESTION_BANK_NAME}"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _nonblank_line_count(path: Path) -> int:
    with path.open(encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def verify_file(path: Path, *, sha256: str, lines: int) -> tuple[bool, str]:
    if not path.is_file():
        return False, f"{path} 不存在"
    actual_sha = _sha256(path)
    if actual_sha != sha256:
        return False, f"{path} SHA-256 不匹配：期望 {sha256[:16]}…，实际 {actual_sha[:16]}…"
    actual_lines = _nonblank_line_count(path)
    if actual_lines != lines:
        return False, f"{path} 行数不匹配：期望 {lines}，实际 {actual_lines}"
    return True, "ok"


def download_question_bank(data_dir: Path | str | None = None) -> Path:
    """下载并校验静态 question_bank.jsonl，幂等；返回文件路径。"""
    root = twinrouterbench_dir(data_dir)
    dest = question_bank_path(data_dir)
    ok, _ = verify_file(dest, sha256=QUESTION_BANK_SHA256, lines=EXPECTED_TOTAL_LINES)
    if ok:
        return dest
    root.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    req = urllib.request.Request(_question_bank_url(), headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
    except (urllib.error.URLError, OSError) as exc:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"下载失败：{_question_bank_url()}\n原因：{exc}") from exc
    ok, detail = verify_file(tmp, sha256=QUESTION_BANK_SHA256, lines=EXPECTED_TOTAL_LINES)
    if not ok:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"question_bank.jsonl 校验失败：{detail}")
    os.replace(tmp, dest)
    return dest


def iter_question_bank(
    benchmark: str | None = None,
    data_dir: Path | str | None = None,
) -> Iterator[dict[str, Any]]:
    """逐条产出静态 question_bank 的记录（原始 dict）。

    ``benchmark`` 非 None 时只产出该 workload 的记录（如 ``"mtrag"``）；数据缺失时
    抛带提示的 ``FileNotFoundError``（先跑 ``python -m answertable.workload`` 下载）。
    """
    if benchmark is not None and benchmark not in WORKLOADS:
        raise ValueError(f"未知 workload：{benchmark!r}；本工单只接入 {WORKLOADS}")
    path = question_bank_path(data_dir)
    if not path.is_file():
        raise FileNotFoundError(
            f"缺少数据文件：{path}。请先运行 python -m answertable.workload 下载。"
        )
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if benchmark is not None and row.get("benchmark") != benchmark:
                continue
            yield row


def load_question_bank(
    benchmark: str | None = None,
    data_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    return list(iter_question_bank(benchmark=benchmark, data_dir=data_dir))


def load_workload(data_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """加载 per-step 组共同 workload（mtrag + qmsum 338 prefix），按原始顺序。"""
    return [
        row
        for row in iter_question_bank(data_dir=data_dir)
        if row.get("benchmark") in WORKLOADS
    ]


def prefix_id(record: Mapping[str, Any]) -> str:
    """prefix 键：优先记录自带 ``id``，回退 ``prefix_id``。"""
    for key in ("id", "prefix_id"):
        value = record.get(key)
        if value:
            return str(value)
    return "?"


def get_messages(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """取 router-visible 对话前缀（``messages``，list of {role, content}）。"""
    return list(record.get("messages") or [])


def list_workloads(data_dir: Path | str | None = None) -> dict[str, int]:
    counts: Counter[str] = Counter(r["benchmark"] for r in iter_question_bank(data_dir=data_dir))
    return {w: counts.get(w, 0) for w in WORKLOADS}


def total_workload_prefix(data_dir: Path | str | None = None) -> int:
    return sum(list_workloads(data_dir=data_dir).values())


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m answertable.workload",
        description="下载并校验 TwinRouterBench 静态 question_bank.jsonl（幂等）并统计 mtrag/qmsum。",
    )
    ap.add_argument("--data-dir", default=None, help=f"数据目录（默认 {twinrouterbench_dir()}）")
    args = ap.parse_args()

    try:
        path = download_question_bank(args.data_dir)
    except (RuntimeError, OSError) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1

    counts = list_workloads(args.data_dir)
    print(f"数据文件：{path}")
    for w in WORKLOADS:
        print(f"  - {w}: {counts[w]} prefix（期望 {EXPECTED_COUNTS[w]}）")
    print(f"  - mtrag + qmsum = {sum(counts.values())} prefix（期望 {EXPECTED_TOTAL_PREFIX}）")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
