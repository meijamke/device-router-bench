#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置加载器：模型/设备/端点/场景/静态谱 + 延迟/能耗口径助手。零硬编码（不含具体设备名/型号/组名）。"""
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
def load_device_model_table() -> tuple[dict, ...]:
    """延迟/能耗静态谱（标称值，离线）。每项 = 一个 (device, model, deployment) 三元组。"""
    return tuple(_load("device_model_table.json")["device_model_table"])


@lru_cache(maxsize=1)
def load_scenario_map() -> dict:
    return _load("scenario_map.json")


@lru_cache(maxsize=1)
def load_provenance() -> tuple[dict, ...]:
    """数据溯源登记（T11，data/provenance.json）的 artifacts 列表。"""
    return tuple(_load("data/provenance.json")["artifacts"])


def _normalize_rel_path(p: str) -> str:
    """把 bank 路径归一成相对仓库根的 posix 路径（供溯源登记匹配）。"""
    pp = pathlib.Path(p)
    try:
        rel = pp.resolve().relative_to(BASE.resolve())
    except ValueError:
        rel = pp
    return rel.as_posix()


def artifact_role(bank_path: str) -> str | None:
    """某 bank 路径在溯源登记里的角色（``ledger``/``quality_loop``）；未登记 → None。"""
    target = _normalize_rel_path(bank_path)
    for a in load_provenance():
        if _normalize_rel_path(str(a.get("path", ""))) == target:
            return a.get("role")
    return None


def is_quality_loop_eligible(bank_path: str) -> bool:
    """该 bank 是否可进入质量-成本-延迟闭环（第 2 层）。

    登记为 ``ledger``（设备观测底账）→ False；登记为 ``quality_loop`` → True；
    未登记 → True（不静默阻断未知数据，只按内容本身决定，如 score 的同模型退化）。
    """
    role = artifact_role(bank_path)
    if role is None:
        return True
    return role == "quality_loop"


def capability_map() -> dict[str, int]:
    """{model_id: capability}，供 capability 打分用。"""
    return {m["model_id"]: int(m["capability"]) for m in load_models()}


def _num(v):
    """非 bool 的数值 → 自身，否则 None（bool 是 int 子类，排除掉）。"""
    if isinstance(v, bool):
        return None
    return v if isinstance(v, (int, float)) else None


# price_map 的「代表性单价」= price_in × (1−w) + price_out × w，w 取 answer_table 聚合的
# 输出 token 占比（约 240K 输出 / 2.0M 输入 ≈ 0.12，见 data/answertable）。仅用于
# score.cost_save / label_target_model 的**标量相对排序**；真实成本走
# price_in_map()/price_out_map() × 实际 token（cost_model.model_cost_usd）。
OUTPUT_TOKEN_WEIGHT = 0.12


def price_in_map() -> dict[str, float | None]:
    """{model_id: price_usd_per_mtok_in}（输入单价，$ / 百万 token）；未定价 → None。"""
    return {m["model_id"]: _num(m.get("price_usd_per_mtok_in")) for m in load_models()}


def price_out_map() -> dict[str, float | None]:
    """{model_id: price_usd_per_mtok_out}（输出单价，$ / 百万 token）；未定价 → None。"""
    return {m["model_id"]: _num(m.get("price_usd_per_mtok_out")) for m in load_models()}


def price_map() -> dict[str, float | None]:
    """{model_id: 代表性 $/Mtok}（输入/输出按 workload 输出占比加权），供 CostSave 标量排序。

    只是相对排序代理（不含真实 token 数），真实成本用 price_in_map/price_out_map × token。
    未定价（in/out 任一为 null，如已下架的 m1/m2）→ None（调用方按「无穷贵/不可比」处理）。
    """
    w = OUTPUT_TOKEN_WEIGHT
    out: dict[str, float | None] = {}
    for m in load_models():
        pin = _num(m.get("price_usd_per_mtok_in"))
        pout = _num(m.get("price_usd_per_mtok_out"))
        if pin is None or pout is None:
            out[m["model_id"]] = None
        else:
            out[m["model_id"]] = pin * (1 - w) + pout * w
    return out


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


def device_model_entry(device_id: str, model_id: str, deployment_id: str) -> dict | None:
    """按 (device_id, model_id, deployment_id) 查静态谱；找不到返回 None。"""
    for e in load_device_model_table():
        if (
            e["device_id"] == device_id
            and e["model_id"] == model_id
            and e["deployment_id"] == deployment_id
        ):
            return e
    return None


def deployment_ids_for(device_id: str, model_id: str) -> list[str]:
    """某 (device, model) 端点的可用 deployment_id 列表（升序保持确定性）。"""
    return sorted(
        e["deployment_id"]
        for e in load_device_model_table()
        if e["device_id"] == device_id and e["model_id"] == model_id
    )


def latency_ms(ttft_ms: float, itl_ms_per_tok: float, n_tokens: int) -> float:
    """RouterWorld Eq.1 延迟口径：``latency = TTFT + (N−1)·ITL``。

    ``n_tokens`` = 输出 token 数（N ≥ 1）；首 token 记 TTFT，其后每 token 记 ITL。
    ``ttft_ms`` / ``itl_ms_per_tok`` 单位均为 ms。纯函数、零硬编码。
    """
    if n_tokens < 1:
        raise ValueError(f"n_tokens 必须 ≥ 1，got {n_tokens}")
    return float(ttft_ms) + (n_tokens - 1) * float(itl_ms_per_tok)


def nominal_latency_ms(
    device_id: str, model_id: str, deployment_id: str, n_tokens: int
) -> float | None:
    """查静态谱并按 Eq.1 算「标称」延迟；谱占位（ttft/itl 为 null）或键不存在时返回 None。

    标称 ≠ 实测：此值不含 state 修正，真实运行需叠加 state 快照修正项；占位时不虚构数字。
    """
    entry = device_model_entry(device_id, model_id, deployment_id)
    if entry is None:
        return None
    ttft = entry.get("ttft_ms")
    itl = entry.get("itl_ms_per_tok")
    if ttft is None or itl is None:
        return None
    return latency_ms(ttft, itl, n_tokens)


def energy_j_per_token(energy_j: float, n_tokens: int) -> float:
    """每 token 能耗（J/tok） = ``energy_j / n_tokens``。

    ``n_tokens`` = 输出 token 数（≥ 1）。纯函数、零硬编码；n_tokens < 1 抛 ``ValueError``。
    标称口径（离线静态谱回填）：``device_model_table.energy_j_per_tok``。
    """
    if n_tokens < 1:
        raise ValueError(f"n_tokens 必须 ≥ 1，got {n_tokens}")
    return float(energy_j) / n_tokens


def energy_j_from_power_w(power_w: float, seconds: float) -> float:
    """功率（W）× 时长（s）= 能耗（J）。纯函数（J = W·s），零硬编码。"""
    return float(power_w) * float(seconds)


def nominal_energy_j_per_tok(device_id: str, model_id: str, deployment_id: str) -> float | None:
    """查静态谱的「标称」每 token 能耗（J/tok）；占位（null）或键不存在时返回 None（不虚构数字）。

    标称 ≠ 实测：实测 energy_j 落在 step 行；本表只承诺标称、不做时变建模（见 T10 口径）。
    """
    entry = device_model_entry(device_id, model_id, deployment_id)
    if entry is None:
        return None
    return entry.get("energy_j_per_tok")