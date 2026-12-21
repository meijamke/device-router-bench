#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置加载器：模型/设备/端点/场景。零硬编码（不含具体设备名/型号/组名）。"""
from __future__ import annotations

import json
import pathlib
from functools import lru_cache

BASE = pathlib.Path(__file__).resolve().parent


def _load(name: str):
    with open(BASE / name, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_models() -> tuple[dict, ...]:
    return tuple(_load("models.json")["models"])


@lru_cache(maxsize=1)
def load_devices() -> tuple[dict, ...]:
    return tuple(_load("devices.json")["devices"])


@lru_cache(maxsize=1)
def load_endpoints() -> tuple[dict, ...]:
    return tuple(_load("endpoints.json")["endpoints"])


@lru_cache(maxsize=1)
def load_scenarios() -> tuple[dict, ...]:
    return tuple(_load("scenarios.json")["scenarios"])


@lru_cache(maxsize=1)
def load_scenario_map() -> dict:
    return _load("scenario_map.json")


def capability_map() -> dict[str, int]:
    """{model_id: capability}，供 capability 打分用。"""
    return {m["model_id"]: int(m["capability"]) for m in load_models()}


def price_map() -> dict[str, float]:
    """{model_id: price_usd_per_mtok}，供 CostSave 用。"""
    return {m["model_id"]: float(m["price_usd_per_mtok"]) for m in load_models()}


def model_by_name(name: str) -> str | None:
    """具体模型名 → 抽象 model_id；找不到返回 None。"""
    for m in load_models():
        if name and m.get("name") == name:
            return m["model_id"]
    return None


def device_by_observable(obs: str) -> str | None:
    """观测值（PAIR UUID 或旧数据 legacy_name）→ 抽象 device_id；找不到返回 None。"""
    for d in load_devices():
        if obs and obs in (d.get("uuid"), d.get("legacy_name")):
            return d["device_id"]
    return None


def endpoint_by_device(device_id: str) -> dict | None:
    """某设备对应的端点（同模型时每设备一个端点）。"""
    for e in load_endpoints():
        if e["device_id"] == device_id:
            return e
    return None


def endpoint_by_device_model(device_id: str, model_id: str) -> dict | None:
    """按 (device_id, model_id) 查端点（一设备多模型时能区分强/弱端点）。"""
    for e in load_endpoints():
        if e["device_id"] == device_id and e["model_id"] == model_id:
            return e
    return None