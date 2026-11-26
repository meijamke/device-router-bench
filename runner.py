#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抽象 agent-runner 接口。

label 协议（label_target_device.py）只依赖本接口，不依赖具体 sandbox_agent 实现。
具体执行器（sandbox_agent.run_case_dag）作为适配器实现本接口。
"""
from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence


class CaseResult(Mapping[str, Any]):
    """一次完整 case 执行的返回（兼容 sandbox_agent.run_case_dag 的 dict）。"""


class Runner(Protocol):
    """agent-runner 抽象接口。

    - run_case：跑完一个 case（多步 agent），返回逐请求设备观测。
    - replay_with_override：把某一步固定路由到指定设备后重放整条轨迹，
      返回「是否仍通过 + 实际步数」，供能力降级协议判定。
    """

    def run_case(self, case_id: str) -> CaseResult:
        """跑完整 case。

        返回至少含：
          - device_log: [{role, turn, node_id?, seconds, t0, messages, ...}, ...]
          - wall: float
        """

    def replay_with_override(self, case_id: str, step_index: int,
                             device_id: str) -> Mapping[str, Any]:
        """把 step_index 那一步固定到 device_id 后重放整条轨迹。

        返回至少含：
          - passed: bool   （轨迹是否仍通过）
          - steps: int     （重放后的 LLM 调用步数，用于「步数不增」约束）
        """
