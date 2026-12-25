#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""answer_table 数据目录解析（仓库外缓存，不进 git）。

与 AgentRouter 的 ``twinrouterbench/paths.py`` 同构：TwinRouterBench 静态 track
（``question_bank.jsonl``，970 条，其中 mtrag/qmsum 共 338 prefix）落在仓库外缓存
目录，下载见 :mod:`answertable.workload`。
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_DATA_DIR = "DEVICE_ROUTER_BENCH_DATA_DIR"

# 静态 track 文件名（Hugging Face ``Amorph/TwinRouterBench`` 仓库根，GitHub
# ``CommonstackAI/TwinRouterBench`` 的 ``data/static/`` 同内容）。
QUESTION_BANK_NAME = "question_bank.jsonl"


def default_data_dir() -> Path:
    """数据缓存根目录：``DEVICE_ROUTER_BENCH_DATA_DIR`` 或 ``~/.cache/device-router-bench``。"""
    override = os.environ.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "device-router-bench"


def twinrouterbench_dir(data_dir: Path | str | None = None) -> Path:
    root = Path(data_dir) if data_dir else default_data_dir()
    return root / "twinrouterbench"


def question_bank_path(data_dir: Path | str | None = None) -> Path:
    """静态 ``question_bank.jsonl`` 的完整路径。"""
    return twinrouterbench_dir(data_dir) / QUESTION_BANK_NAME
