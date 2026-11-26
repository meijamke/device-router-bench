#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置加载器：设备池 + 场景。零硬编码（不含任何具体设备名/型号/组名）。"""
from __future__ import annotations

import json
import pathlib
from functools import lru_cache

BASE = pathlib.Path(__file__).resolve().parent
DEVICES_PATH = BASE / "devices.json"
SCENARIOS_PATH = BASE / "scenarios.json"


@lru_cache(maxsize=1)
def load_devices() -> tuple[dict, ...]:
    """返回设备元组，按 capability 降序（越大越强）。capability 偏序即由该字段比较得出。"""
    with open(DEVICES_PATH, "r", encoding="utf-8") as f:
        devices = json.load(f)["devices"]
    return tuple(sorted(devices, key=lambda d: -int(d["capability"])))


@lru_cache(maxsize=1)
def load_scenarios() -> tuple[dict, ...]:
    """返回场景元组 [{scenario_id, eligible_ids}]。"""
    with open(SCENARIOS_PATH, "r", encoding="utf-8") as f:
        return tuple(json.load(f)["scenarios"])


def capability_map() -> dict[str, int]:
    """{device_id: capability}，供打分用（pred capability >= target capability）。"""
    return {d["id"]: int(d["capability"]) for d in load_devices()}


def price_map() -> dict[str, float]:
    """{device_id: price_usd_per_mtok}，供 CostSave 用。"""
    return {d["id"]: float(d["price_usd_per_mtok"]) for d in load_devices()}