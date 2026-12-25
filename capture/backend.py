#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 采集后端接口：真机推理 + 计时 + 输出（可插拔，零硬编码）。

``InferenceBackend`` 是「真机调用 + 计时」的最小协议。真实延迟只能由真机后端产生
（``measured=True`` 表示端到端墙钟实测）；内置 ``MockBackend`` 只做结构性验证
（合成输出 + 占位延迟，``measured=False``），**不得当真实数据交付**。

真实后端（真机落地时实现，本包不内置、避免硬编码具体设备/IP/引擎）示例：
- 本地 vLLM/Ollama HTTP 端点：发请求前记 ``time.monotonic()``，收到完整响应后相减得
  ``end_to_end_s``，``measured=True``，``ttft_ms`` 从流式首 token 记。
- 远端设备 agent：经 SSH/gRPC 在目标设备上跑模型，回报端到端秒数与首 token 毫秒。
二者都只需实现 ``invoke`` 并如实声明 ``measured``；设备/模型/端点抽象 id 由调用方
（``capture.runner``）注入，本协议不携带具体名。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence, runtime_checkable


@dataclass(frozen=True)
class InvokeRequest:
    """一次推理请求：路由到哪个端点（设备×模型）跑哪些消息。"""

    endpoint_id: str
    device_id: str
    model_id: str
    messages: Sequence[dict]


@dataclass(frozen=True)
class InferenceResult:
    """一次推理的观测结果（延迟字段单位与 ``device_schema.json`` 对齐）。"""

    output: str | None
    end_to_end_s: float | None   # 端到端墙钟（秒）；实测时非 None
    ttft_ms: float | None        # 首 token（ms）；不可得 → None
    tokens_out: int | None       # 输出 token 数（成本/tps 估算用；不可得 → None）
    measured: bool               # True=真机实测；False=合成/占位（不假装已测）


@runtime_checkable
class InferenceBackend(Protocol):
    """真机推理 + 计时的最小协议；``measured`` 声明延迟是否真实计时。"""

    measured: bool

    def invoke(self, request: InvokeRequest) -> InferenceResult:
        """按请求跑一次推理，返回输出 + 延迟观测。"""
        ...


@dataclass
class MockBackend:
    """合成后端（仅结构性验证）：确定性输出 + 占位延迟，``measured=False``。

    不接任何真实设备/模型：输出按 ``outputs`` 模板拼接（默认 ``"mock-{model_id}"``），
    延迟为固定占位值。用它跑出的 step 行 ``latency_measured=false``、``correct`` 为
    合成值——只用于验证「采集管线 → schema → 预算 → 多模型」结构，**不是真实数据**。
    """

    latency_s: float = 1.0
    output_template: str = "mock-{model_id}"
    outputs: dict[str, str] = field(default_factory=dict)

    @property
    def measured(self) -> bool:
        return False

    def invoke(self, request: InvokeRequest) -> InferenceResult:
        output = self.outputs.get(
            request.model_id, self.output_template.format(model_id=request.model_id)
        )
        return InferenceResult(
            output=output,
            end_to_end_s=self.latency_s,
            ttft_ms=None,
            tokens_out=1,
            measured=False,
        )
