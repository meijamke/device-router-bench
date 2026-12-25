#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""候选 ``(model, quant)`` 清单加载（配置驱动）。

候选列来自 ``candidates.json``（配置层）。解耦红线：``api_model``（具体模型名）只在
配置文件出现，代码里不出现任何具体模型名/量化档名；路由/打分逻辑只用 ``model_id``
+ ``quant_id``。
"""
from __future__ import annotations

import json
import pathlib
from functools import lru_cache
from typing import Iterable

from .types import CandidateSpec, QuantSpec

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_CONFIG = BASE / "candidates.json"


def _read(path: str | pathlib.Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_quants(path: str | pathlib.Path | None = None) -> tuple[QuantSpec, ...]:
    data = _read(pathlib.Path(path) if path else DEFAULT_CONFIG)
    return tuple(QuantSpec(**q) for q in data.get("quants", []))


@lru_cache(maxsize=1)
def load_candidates(path: str | pathlib.Path | None = None) -> tuple[CandidateSpec, ...]:
    """展开候选清单：每个 ``model_id`` × 其 ``quant_ids`` 得到一条 ``(model, quant)`` 列。"""
    data = _read(pathlib.Path(path) if path else DEFAULT_CONFIG)
    out: list[CandidateSpec] = []
    for c in data.get("candidates", []):
        for qid in c.get("quant_ids", []):
            out.append(
                CandidateSpec(
                    model_id=c["model_id"],
                    quant_id=qid,
                    tier=c.get("tier", ""),
                    api_model=c.get("api_model", ""),
                    note=c.get("note", ""),
                )
            )
    return tuple(out)


def model_ids(candidates: Iterable[CandidateSpec] | None = None) -> tuple[str, ...]:
    cs = tuple(candidates) if candidates is not None else load_candidates()
    return tuple(dict.fromkeys(c.model_id for c in cs))


def quant_ids(candidates: Iterable[CandidateSpec] | None = None) -> tuple[str, ...]:
    cs = tuple(candidates) if candidates is not None else load_candidates()
    return tuple(dict.fromkeys(c.quant_id for c in cs))
