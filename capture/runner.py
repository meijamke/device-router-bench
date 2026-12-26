#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T11 采集 runner：前缀 × 端点矩阵 → 真机调用 → judge correct → device_bank step 行。

这是「交付采集脚本」的执行体。给定一批前缀与采集规格，逐前缀×端点调用后端（真机推理
+ 计时）、judge ``correct``，产出同一份 ``device_bank.jsonl`` step 行，每行过 T2 扩展后
schema（``device_schema.json``）。

诚实边界：``latency_measured`` 取后端声明的 ``backend.measured``（真机=``True``，
Mock=``False``）；本 runner 不自行「补」真实延迟。``correct`` 取 judge 的返回值
（``None`` 未判定不猜，如实保留）。无真机后端时请用 ``MockBackend`` 做结构验证，
并明确其结果不是真实数据。
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

import jsonschema

BASE = pathlib.Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from capture.backend import InferenceBackend, InferenceResult, InvokeRequest  # noqa: E402
from capture.budget import SamplingBudget  # noqa: E402
from capture.spec import CaptureSpec, EndpointTarget  # noqa: E402

SCHEMA_PATH = BASE / "device_schema.json"

# judge 签名：prefix + 模型输出 → correct（True/False/None，None=未判定不猜）。
Judge = Callable[["Prefix", str | None], bool | None]


@dataclass(frozen=True)
class Prefix:
    """一个待采集前缀（router-visible 题面 + 可选黄金参考答案）。"""

    id: str
    messages: list[dict]
    reference: str | None = None      # exact/arithmetic judge 的黄金答案；开放域为 None
    judge_method: str = "exact"       # exact / arithmetic / open_ended（T1 judge 分派）


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def make_row(
    *,
    prefix: Prefix,
    scenario_id: str,
    target: EndpointTarget,
    step_index: int,
    total_steps: int,
    result: InferenceResult,
    correct: bool | None,
    benchmark: str,
    scheduled_on: str,
    served_model: str | None = None,
    capture_tag: str | None = None,
) -> dict:
    """一条 (prefix, 端点) 观测 → 一条 device_bank step 行（schema-valid）。

    ``served_model``/``capture_tag`` 是可选真机采集口径标记：当实际服务模型不是 config 里
    该 ``model_id`` 对应的抽象档时（本地未注册模型），由调用方注入 ``served_model``（真实
    模型名）与 ``capture_tag``（如 ``local_unconfigured``），避免把行误读成 config 抽象档。
    """
    messages = list(prefix.messages)
    if not messages:
        messages = [{"role": "user", "content": ""}]
    seconds = result.end_to_end_s if result.end_to_end_s is not None else 0.0
    row: dict = {
        "id": f"{prefix.id}@{step_index}",
        "benchmark": benchmark,
        "instance_id": prefix.id,
        "scenario_id": scenario_id,
        "step_index": step_index,
        "total_steps": total_steps,
        "role": "user",
        "turn": step_index + 1,
        "messages": messages,
        "device_id": target.device_id,
        "model_id": target.model_id,
        "target_model_id": None,  # 第 2 层降级验证外填（score.fill_target_model）
        "scheduledOn": scheduled_on,
        "seconds": seconds,
        "t0": time.time(),
        "correct": correct,
        "output": result.output,
        "latency_kind": "wall_s",
        "latency_measured": bool(result.measured),
        "is_cloud": False,
        "is_composite": False,
    }
    if result.measured:
        row["latency_ms"] = seconds * 1000.0
        if result.ttft_ms is not None:
            row["ttft_ms"] = result.ttft_ms
    if served_model is not None:
        row["served_model"] = served_model
    if capture_tag is not None:
        row["capture_tag"] = capture_tag
    return row


def run_capture(
    *,
    prefixes: Iterable[Prefix],
    spec: CaptureSpec,
    budget: SamplingBudget,
    backend: InferenceBackend,
    judge: Judge,
    scheduled_on: Callable[[EndpointTarget], str] | None = None,
    served_models: Mapping[str, str] | None = None,
    capture_tags: Mapping[str, str] | None = None,
    validate: bool = True,
) -> list[dict]:
    """前缀 × 端点矩阵采集（受预算截断），返回 schema-valid 的 device_bank step 行列表。

    - ``prefixes``：待采集前缀（可迭代，一次顺序消费）。
    - ``spec``：采集规格（scenario → 端点矩阵）。
    - ``budget``：采样预算；超限即截断（实际产出 ≤ 预算，防 R1 失控）。
    - ``backend``：真机推理后端（``measured`` 决定 ``latency_measured``）。
    - ``judge``：``correct`` 判题器（``None`` 未判定原样保留）。
    - ``scheduled_on``：可选，端点 → ``scheduledOn`` 字符串；缺省用设备 ``uuid``，
      无则空串（如实，不编造 UUID）。
    - ``served_models``：可选，抽象 ``model_id`` → 真实服务模型名（未注册模型口径）。
    - ``capture_tags``：可选，抽象 ``model_id`` → 采集口径标记（如 ``local_unconfigured``）。
    - ``validate``：是否逐行过 ``device_schema.json``（默认 True）。

    ``scheduled_on`` 缺省实现零硬编码：从 ``devices.json`` 查 ``uuid``，``None`` 回退 ""。
    """
    schema = _load_schema() if validate else None
    schedule = scheduled_on or _default_scheduled_on
    endpoints = spec.iter_endpoints()
    served_map = served_models or {}
    tag_map = capture_tags or {}
    rows: list[dict] = []
    n_prefix = 0
    n_steps = 0
    for prefix in prefixes:
        if n_prefix >= budget.max_prefixes:
            break
        n_prefix += 1
        # 该前缀在当前矩阵里的端点子集（按 budget.max_steps_per_prefix 截断）。
        step_endpoints = endpoints[: budget.max_steps_per_prefix]
        total_steps = len(step_endpoints)
        if total_steps == 0:
            continue
        for step_index, (scenario_id, target) in enumerate(step_endpoints):
            if n_steps >= budget.max_total_steps:
                break
            result = backend.invoke(
                InvokeRequest(
                    endpoint_id=target.endpoint_id,
                    device_id=target.device_id,
                    model_id=target.model_id,
                    messages=list(prefix.messages),
                )
            )
            correct = judge(prefix, result.output)
            row = make_row(
                prefix=prefix,
                scenario_id=scenario_id,
                target=target,
                step_index=step_index,
                total_steps=total_steps,
                result=result,
                correct=correct,
                benchmark=spec.benchmark,
                scheduled_on=schedule(target),
                served_model=served_map.get(target.model_id),
                capture_tag=tag_map.get(target.model_id),
            )
            if schema is not None:
                jsonschema.validate(row, schema)
            rows.append(row)
            n_steps += 1
        if n_steps >= budget.max_total_steps:
            break
    return rows


def _default_scheduled_on(target: EndpointTarget) -> str:
    import constants as C  # 局部导入，避免模块级循环

    for d in C.load_devices():
        if d["device_id"] == target.device_id:
            return str(d.get("uuid") or "")
    return ""


def emit_bank(rows: Sequence[Mapping], output_path: str | pathlib.Path) -> int:
    """device_bank 行列表 → JSONL 文件；返回写入行数。"""
    out = pathlib.Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)
