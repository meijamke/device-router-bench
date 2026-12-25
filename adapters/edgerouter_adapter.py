#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EdgeRouter adapter：``RoutingDecision`` + ``DeviceLogRow`` + ``Step`` → device_bank step 行。

把 EdgeRouter 的每步决策/观测轨迹映射成 DeviceRouterBench 的 ``device_bank.jsonl``
step 行，每行过 ``device_schema.json``。

输入（按 EdgeRouter 的遥测字段形状约定；本仓不自带 EdgeRouter 源码）：

- ``RoutingDecision``（``src/orchestrator.py`` L32-L38）：``action``
  (``local|offload|cloud``)、``target``、``handoff``、``slice_id``；
- ``DeviceLogRow``（``src/bench_loader.py`` L20-L26）：``role/turn/node/seconds``；
- ``Step``（``src/async_adapter.py`` L17-L24）：``role/turn/need/context/confidence/difficulty``，
  经 :func:`run_bench` 产出同格式 ``DeviceLogRow``（``node`` = ``RoutingDecision.target``）；
- 可选：``case``（即 instance_id）、``step_index/total_steps``
  （case 内步号 / 总步数）、``correct/answer``（采集端按 query/instance 对齐后传入；
  H 多轮 case 无 step oracle → ``null``）、``t0``（采集端补，缺省 ``0.0``）。

字段映射（对应 ``docs/审视-对比口径具体化与第2层打分.md`` §3.4）：

| device_bank         | EdgeRouter 来源                                              |
|---------------------|--------------------------------------------------------------|
| ``id``              | ``case@step_index``（case + 序号）                           |
| ``benchmark``       | ``step.benchmark``（空则默认 ``edgerouter``）                |
| ``instance_id``     | ``HCase.case``                                               |
| ``scenario_id``     | 走配置 ``edgerouter_map.json``（轨迹不携带场景）             |
| ``step_index``/``total_steps`` | ``step.step_index`` / ``step.total_steps``（缺失回退，见下）|
| ``role`` / ``turn`` | ``DeviceLogRow.role`` / ``.turn``                           |
| ``messages``        | ``Step.context`` → 单条 user 消息                           |
| ``device_id``       | ``RoutingDecision.target``（local/offload）→ 经配置映射 ``d?`` |
| ``model_id``        | 由 ``device_id`` 经 ``endpoints.json`` 反查（同模型 ⇒ 常量 ``m0``）|
| ``target_model_id`` | 恒 ``null``（EdgeRouter 无模型维度，第 2 层不启用）         |
| ``scheduledOn``     | ``RoutingDecision.target`` 原始观测名（cloud → 空串）       |
| ``seconds``         | 实测：``total_ms/1000``（``total_ms`` 或 ``latency_ms``）；否则 ``DeviceLogRow.seconds``（占位 → ``latency_measured=false``）|
| ``t0``              | 采集端补（``step.t0``，缺省 ``0.0`` 如实说明）              |
| ``correct``         | 采集端传入的判分结果（可选）；H 多轮无 oracle → ``null``（不猜）|
| ``output``          | 采集端传入的模型答案（可选，``None`` 原样保留）              |
| ``latency_kind``/``latency_measured`` | ``wall_s``；实测（``ttft_ms``/``itl_ms``/``total_ms`` 任一在）→ ``true``，否则 ``false`` |
| ``latency_ms``/``ttft_ms``/``itl_ms`` | 实测 ``total_ms``/``ttft_ms``/``itl_ms`` 原样落位（占位路径不落位）|
| ``state_snapshot``  | 采集端传入的在线状态快照（热降频余量/电量/负载/网络 RTT，可选）|
| ``deployment_id``/``quant_id`` | 采集端传入的部署配置 id / 量化档（可选，T9 回填）|

三类 ``action`` 的处理（对应 ``orchestrator.py`` 的 ``RoutingDecision.action``）：

1. **local**：``target`` = 本机设备名 → 经配置映射 ``d?``；``model_id`` 由端点反查（同模型 ``m0``）。
2. **offload**：``target`` = 目标设备名 → 同 local 一样映射 ``d?`` + 端点反查 ``m?``。
3. **cloud**（``action=="cloud"``，``target=="cloud"``）：``device_id=null``、
   ``model_id=null``、``is_cloud=true``（无 (device, model) 端点，不给云硬塞假设备）。

解耦红线：本模块不出现任何具体设备名/型号/组名；设备观测名 → 抽象 id 的映射全部走
``edgerouter_map.json``（配置层，允许观测名，见该文件 ``_comment``）。``model_id`` 走
``constants.endpoint_by_device`` 反查（抽象 id → 端点 → 模型），不硬编码。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "edgerouter_map.json"

# model_id 由设备 → endpoints.json 反查（抽象 id → 端点 → 模型），走 constants.py。
sys.path.insert(0, str(BASE.parent))
from constants import endpoint_by_device  # noqa: E402

# 轨迹不携带的字段的「如实说明缺省取法」（见模块 docstring）：
DEFAULT_ROLE = "user"       # DeviceLogRow.role 缺失时的占位（schema 要求非空字符串）
DEFAULT_BENCHMARK = "edgerouter"  # step.benchmark 为空时的占位
DEFAULT_SCENARIO = "s3"     # 配置缺失时的兜底占位（全端点 e0+e1+e2，见 scenarios.json）


def _read_map(path: pathlib.Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _default_map() -> dict:
    return _read_map(DEFAULT_MAP_PATH)


def load_map(path: str | pathlib.Path | None = None) -> dict:
    """加载「观测设备名 → 抽象 id」映射配置；``path=None`` 时用包内默认配置。"""
    if path is None:
        return _default_map()
    return _read_map(pathlib.Path(path))


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_float_or_none(value: Any) -> float | None:
    """非空数值 → float，否则 None（用于可选实测延迟字段，占位时保持不落位）。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class EdgeRouterAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测设备名 → 抽象 id」映射（默认读包内
    ``edgerouter_map.json``）。``scenario_id`` 可覆盖配置里的默认场景。
    ``model_id`` 不在此处映射：由 ``device_id`` 经 ``endpoints.json`` 反查得到
    （同模型场景恒 ``m0``；cloud 步置 ``null``）。
    """

    def __init__(
        self,
        mapping: Mapping[str, Any] | None = None,
        map_path: str | pathlib.Path | None = None,
        *,
        scenario_id: str | None = None,
    ) -> None:
        cfg = dict(mapping) if mapping is not None else load_map(map_path)
        self._devices: dict[str, str] = {
            str(k): str(v) for k, v in (cfg.get("devices") or {}).items()
        }
        self._scenario_id = scenario_id or cfg.get("scenario_id") or DEFAULT_SCENARIO

    # ---- 抽象 id 映射（零硬编码：只查配置 / constants）------------------------

    def map_device(self, observable: str | None) -> str | None:
        """观测设备名 → 抽象 ``d?``；未知/空 → ``None``（由 schema/硬约束兜底拒绝）。"""
        if observable is None:
            return None
        return self._devices.get(observable)

    def model_for_device(self, device_id: str | None) -> str | None:
        """设备抽象 id → 端点反查的模型抽象 id（同模型 ⇒ 常量 ``m?``）；无端点 → ``None``。"""
        if not device_id:
            return None
        endpoint = endpoint_by_device(device_id)
        return endpoint["model_id"] if endpoint else None

    # ---- 转换 ---------------------------------------------------------------

    def convert_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """一条 EdgeRouter 步记录（决策 + 观测 + 题面）→ 一条 ``device_bank`` 行。"""
        action = str(step.get("action") or "")
        target = str(step.get("target") or "")
        raw_device = target or str(step.get("node") or "")
        is_cloud = action == "cloud" or target == "cloud"

        instance_id = str(step.get("case") or step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        # total_steps 边界：缺失 / <1 → 回退 step_index + 1（至少覆盖到本步）。
        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        # 三类 action 的 device/model 映射。
        if is_cloud:
            device_id, model_id, scheduled_on = None, None, ""
        else:
            device_id = self.map_device(raw_device)
            model_id = self.model_for_device(device_id)
            scheduled_on = raw_device

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

        # correct：可选，由采集端按 query/instance 对齐后传入；H 多轮无 oracle → null（不猜）。
        correct = step.get("correct")
        # output：可选模型答案（step.output 或 step.answer）；缺失 → null。
        output = step["output"] if "output" in step else step.get("answer")

        # 真机延迟采集（T9）：实测 ttft/itl/total 任一在 → latency_measured=true，
        # 用 total 回填 seconds（墙钟）。占位路径（都缺失）→ latency_measured=false（不冒充实测）。
        ttft_ms = _to_float_or_none(step.get("ttft_ms"))
        itl_ms = _to_float_or_none(step.get("itl_ms"))
        total_ms = _to_float_or_none(step.get("total_ms"))
        if total_ms is None:
            total_ms = _to_float_or_none(step.get("latency_ms"))
        state_snapshot = step.get("state_snapshot")
        deployment_id = step.get("deployment_id")
        quant_id = step.get("quant_id")

        explicit_measured = step.get("latency_measured")
        if isinstance(explicit_measured, bool):
            measured = explicit_measured
        else:
            measured = total_ms is not None or ttft_ms is not None or itl_ms is not None

        if measured and total_ms is not None:
            seconds = total_ms / 1000.0
        else:
            seconds = _to_float(step.get("seconds"), 0.0)

        row: dict[str, Any] = {
            "id": f"{instance_id}@{step_index}",
            "benchmark": benchmark,
            "instance_id": instance_id,
            "scenario_id": self._scenario_id,
            "step_index": step_index,
            "total_steps": total_steps,
            "role": str(step.get("role") or DEFAULT_ROLE),
            "turn": _to_int(step.get("turn"), step_index),
            "messages": messages,
            "device_id": device_id,
            "model_id": model_id,
            "target_model_id": None,
            "scheduledOn": scheduled_on,
            "seconds": seconds,
            "t0": _to_float(step.get("t0"), 0.0),
            "correct": correct,
            "output": output,
            "latency_kind": "wall_s",
            "latency_measured": measured,
            "is_cloud": is_cloud,
            "is_composite": False,
        }
        # 实测时才落位可选延迟/状态/部署字段；占位路径保持不落位（不冒充实测）。
        if total_ms is not None:
            row["latency_ms"] = total_ms
        if ttft_ms is not None:
            row["ttft_ms"] = ttft_ms
        if itl_ms is not None:
            row["itl_ms"] = itl_ms
        if isinstance(state_snapshot, dict):
            row["state_snapshot"] = state_snapshot
        if deployment_id is not None:
            row["deployment_id"] = str(deployment_id)
        if quant_id is not None:
            row["quant_id"] = quant_id
        return row

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多步 EdgeRouter 记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: EdgeRouterAdapter | None = None,
) -> int:
    """EdgeRouter 轨迹 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or EdgeRouterAdapter()
    inp = pathlib.Path(input_path)
    out = pathlib.Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with open(out, "w", encoding="utf-8") as f:
        for line in inp.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            f.write(json.dumps(adapter.convert_step(json.loads(line)), ensure_ascii=False) + "\n")
            total += 1
    return total


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m adapters.edgerouter_adapter",
        description="EdgeRouter 决策/轨迹 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="EdgeRouter 轨迹 JSONL（决策+观测+题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/edgerouter_map.json）")
    args = ap.parse_args()

    adapter = EdgeRouterAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
