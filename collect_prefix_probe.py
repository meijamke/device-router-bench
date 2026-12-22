#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集期 prefix probe（原名 adapter.py）：monkeypatch 包装 upstream\\sandbox_agent.py 的 llm()，捕获 messages + model。

只作用于 upstream 副本，不碰 Async-ABCD。用于未来重跑 agent 时补采 router-visible 前缀。
设备观测（node/seconds/t0）仍由 sandbox_agent 的 DEVICE_LOG 提供，转换阶段再映射成抽象 id。
"""
from __future__ import annotations

import json
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "upstream"))

import sandbox_agent as sa  # noqa: E402

# side-channel：每轮一次，与 DEVICE_LOG 顺序对齐
PREFIX_LOG: list[dict] = []

_orig_llm = sa.llm


def _wrapped_llm(messages, tools, role="", turn=0):
    result = _orig_llm(messages, tools, role, turn)
    # 记 messages（收发前前缀，浅拷贝）+ 模型名；device 观测由 DEVICE_LOG 提供
    PREFIX_LOG.append({
        "role": role,
        "turn": turn,
        "model": sa.MODEL,
        "messages": [dict(m) for m in messages],
    })
    return result


def install():
    """装上 patch，返回 sandbox_agent 模块（之后调用 run_case_dag 即开始采集）。"""
    sa.llm = _wrapped_llm
    return sa


def save(path: str | pathlib.Path) -> None:
    """把采集到的 prefix 写入 JSONL。"""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in PREFIX_LOG),
        encoding="utf-8",
    )