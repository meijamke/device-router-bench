#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 采集规格：多模型（≥2，含异模型 s4）矩阵的「采集什么 / 怎么迭代」，零硬编码。

规格只描述**抽象**采集目标（scenario → eligible 端点 → (device, model) 组合），
全部从配置层（``scenarios.json`` / ``endpoints.json``）加载，不含具体设备名/型号/组名。

默认采集矩阵 = 异模型场景 ``s4``（eligible 端点 e3/e4/e5 = (d3,m1)/(d4,m2)/(d5,m0)），
覆盖 **m0/m1/m2 三个模型（≥2）**，正好满足工单「多模型 + 含异模型 s4」验收。
"""
from __future__ import annotations

import pathlib
import sys
from dataclasses import dataclass

BASE = pathlib.Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import constants as C  # noqa: E402

DEFAULT_SCENARIOS = ("s4",)  # 异模型多模型场景（e3/e4/e5 = m1/m2/m0）


@dataclass(frozen=True)
class EndpointTarget:
    """一个可采集端点（路由目标）：抽象 id 三元组，均来自配置层。"""

    endpoint_id: str
    device_id: str
    model_id: str


def endpoints_for_scenario(scenario_id: str) -> list[EndpointTarget]:
    """某场景的 eligible 端点 → (endpoint, device, model) 三元组列表（配置序）。

    顺序取 ``scenarios.json`` 的 ``eligible_endpoint_ids`` 原序（确定性）；端点若未在
    ``endpoints.json`` 登记则跳过（契约「合法 endpoint」硬约束，见 ``adapters/contract.py``）。
    """
    scenario = next(
        (s for s in C.load_scenarios() if s["scenario_id"] == scenario_id), None
    )
    if scenario is None:
        raise ValueError(f"未知场景 {scenario_id!r}（不在 scenarios.json）")
    by_id = {e["endpoint_id"]: e for e in C.load_endpoints()}
    targets: list[EndpointTarget] = []
    for eid in scenario["eligible_endpoint_ids"]:
        ep = by_id.get(eid)
        if ep is None:
            continue
        targets.append(
            EndpointTarget(
                endpoint_id=ep["endpoint_id"],
                device_id=ep["device_id"],
                model_id=ep["model_id"],
            )
        )
    return targets


@dataclass(frozen=True)
class CaptureSpec:
    """一次采集的抽象规格。

    - ``scenario_ids``：要采的场景（默认异模型 s4，可加 s0–s3 同模型场景）。
    - ``benchmark``：落 step 行的 benchmark 名（默认 ``agentrouter``）。
    - ``models``：参与采集的模型抽象 id 集合（默认由场景端点自动推导，≥2）。
    """

    scenario_ids: tuple[str, ...] = DEFAULT_SCENARIOS
    benchmark: str = "agentrouter"
    models: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.scenario_ids:
            raise ValueError("scenario_ids 不能为空")

    def iter_endpoints(self) -> list[tuple[str, EndpointTarget]]:
        """[(scenario_id, EndpointTarget), ...] 展平后的采集矩阵（配置序，确定性）。"""
        out: list[tuple[str, EndpointTarget]] = []
        for sid in self.scenario_ids:
            for t in endpoints_for_scenario(sid):
                if not self.models or t.model_id in self.models:
                    out.append((sid, t))
        return out
