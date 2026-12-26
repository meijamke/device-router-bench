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

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Mapping, Protocol, Sequence, runtime_checkable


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


@dataclass
class OpenAICompatBackend:
    """真机 OpenAI 兼容后端（本地 Ollama/vLLM 等）：真实计时 + 输出，``measured=True``。

    只依赖 OpenAI 兼容的 ``/chat/completions``（``base_url + /chat/completions``），
    具体设备/IP/模型名**不进代码**：端点由 ``base_url`` 传入，抽象 ``model_id`` 经
    ``model_map`` 映射到真实模型名（``{m1: "qwen3:0.6b", ...}``）。发请求前记
    ``time.monotonic()``，收到完整响应后相减得 ``end_to_end_s``（端到端墙钟，
    ``latency_kind="wall_s"``）；首 token 未单独计时 → ``ttft_ms=None``（如实不可得）。

    用法（真机落地，映射由调用方注入）：
        backend = OpenAICompatBackend(
            base_url="http://127.0.0.1:11434/v1",
            model_map={"m1": "qwen3:0.6b", "m2": "qwen3:1.7b"},
        )
    """

    base_url: str = "http://127.0.0.1:11434/v1"
    model_map: Mapping[str, str] = field(default_factory=dict)
    timeout: int = 600

    @property
    def measured(self) -> bool:
        return True

    def invoke(self, request: InvokeRequest) -> InferenceResult:
        model_name = self.model_map.get(request.model_id, request.model_id)
        url = self.base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model_name,
            "messages": [dict(m) for m in request.messages],
            "temperature": 0,
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            return InferenceResult(
                output=None,
                end_to_end_s=time.monotonic() - t0,
                ttft_ms=None,
                tokens_out=None,
                measured=True,
            )
        dt = time.monotonic() - t0
        choices = data.get("choices") or []
        msg = choices[0].get("message", {}) if choices else {}
        output = msg.get("content")
        tokens_out = None
        usage = data.get("usage") or {}
        if isinstance(usage, Mapping) and usage.get("completion_tokens") is not None:
            tokens_out = int(usage["completion_tokens"])
        return InferenceResult(
            output=output if isinstance(output, str) else None,
            end_to_end_s=dt,
            ttft_ms=None,
            tokens_out=tokens_out,
            measured=True,
        )


@dataclass
class OllamaChatBackend:
    """真机 Ollama 原生 ``/api/chat`` 后端：真实计时 + 输出，``measured=True``。

    相比 ``OpenAICompatBackend``，走 Ollama 原生 ``/api/chat``（``base_url + /api/chat``），
    额外支持 ``think``（qwen3 思考模式开关，默认 ``False`` 关思考以加速）与
    ``num_predict``（输出 token 上限，防止思考模式拖长响应）。具体端点/模型名仍由
    ``base_url`` + ``model_map`` 注入，零硬编码。

    用法（真机落地）：
        backend = OllamaChatBackend(
            base_url="http://127.0.0.1:11434",
            model_map={"m1": "qwen3:0.6b", "m2": "qwen3:1.7b"},
            think=False, num_predict=128,
        )
    """

    base_url: str = "http://127.0.0.1:11434"
    model_map: Mapping[str, str] = field(default_factory=dict)
    think: bool = False
    num_predict: int = 128
    timeout: int = 600

    @property
    def measured(self) -> bool:
        return True

    def invoke(self, request: InvokeRequest) -> InferenceResult:
        model_name = self.model_map.get(request.model_id, request.model_id)
        url = self.base_url.rstrip("/") + "/api/chat"
        payload = {
            "model": model_name,
            "messages": [dict(m) for m in request.messages],
            "think": self.think,
            "stream": False,
            "options": {"num_predict": self.num_predict, "temperature": 0},
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            return InferenceResult(
                output=None, end_to_end_s=time.monotonic() - t0,
                ttft_ms=None, tokens_out=None, measured=True,
            )
        dt = time.monotonic() - t0
        msg = data.get("message") or {}
        output = msg.get("content")
        tokens_out = data.get("eval_count")
        if not isinstance(tokens_out, int):
            tokens_out = None
        return InferenceResult(
            output=output if isinstance(output, str) else None,
            end_to_end_s=dt,
            ttft_ms=None,
            tokens_out=tokens_out,
            measured=True,
        )
