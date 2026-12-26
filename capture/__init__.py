#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 新采多模型 + correct + 真实延迟的真机采集器（采集脚本/设计落地）。

本包是「真机采集期组件」，独立运行（``python -m capture``），**不反向依赖**分析层
（``analyze``/``score``/``harness``），只读配置层（``constants``）与 ``device_schema.json``，
产出同一份 ``device_bank.jsonl`` step 行（每行过 T2 扩展后 schema）。

诚实边界（对应工单「不要编造数值」）：
- 真实延迟 / 真实 correct 只能由**真机后端**（实现 :class:`capture.backend.InferenceBackend`）
  产生；本包内置的 ``MockBackend`` 只用于**结构性验证**（schema/预算/多模型），其
  输出 ``latency_measured=false``、correct 为合成值，**不得当真实数据交付**。
- 无真机条件时，本包产出「采集脚本 + 设计」，真实数值留待真机执行回填；
  旧 7960 行降级见 ``data/provenance.json`` / ``data/device_bank.datacard.md``。
"""
from __future__ import annotations

from capture.budget import BudgetExceeded, SamplingBudget  # noqa: F401
from capture.backend import (  # noqa: F401
    InferenceBackend,
    InferenceResult,
    InvokeRequest,
    MockBackend,
    OllamaChatBackend,
    OpenAICompatBackend,
)
from capture.runner import emit_bank, run_capture  # noqa: F401
from capture.spec import CaptureSpec, EndpointTarget, endpoints_for_scenario  # noqa: F401

__all__ = [
    "BudgetExceeded",
    "SamplingBudget",
    "InferenceBackend",
    "InferenceResult",
    "InvokeRequest",
    "MockBackend",
    "OllamaChatBackend",
    "OpenAICompatBackend",
    "CaptureSpec",
    "EndpointTarget",
    "endpoints_for_scenario",
    "run_capture",
    "emit_bank",
]
