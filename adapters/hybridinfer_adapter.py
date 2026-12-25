#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HybridInfer adapter：每 query pick-one tier（on-device/edge/cloud）→ device_bank step 行。

把 HybridInfer（2609.30270，热感知三层 RL，per-query）的每 query pick-one tier 决策/观测
轨迹映射成 DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过 ``device_schema.json``。

输入（按 HybridInfer 的每 query 决策形状约定；本仓不自带 HybridInfer 源码，用合成信号替身）：

- ``instance_id``/``step_index``/``total_steps``/``benchmark``/``context``：题面/身份；
- ``decision``：``on-device`` | ``edge`` | ``cloud``（三层 pick-one tier）；
- ``selected_device``/``selected_model``：端侧节点/画像观测名（cloud 侧为空）；
- ``quality``/``latency``/``cost``/``thermal_headroom``：合成四信号（落 ``signals``，占位）；
- ``correct``：可选（None 占位，统一 judge 后由 perquery_align 回填）；
- ``output``：可选模型答案。

字段映射（对应 ``docs/横向可比性审视.md`` §3.1 HybridInfer）：

| device_bank      | HybridInfer 来源                                  |
|------------------|---------------------------------------------------|
| ``decision``     | ``decision``（``on-device``/``edge``/``cloud``）  |
| ``device_id``    | on-device/edge → 经配置映射 ``d11``；cloud → null |
| ``model_id``     | ``on-device``→m1、``edge``→m2；cloud → null       |
| ``is_cloud``     | ``decision == "cloud"``                           |
| ``correct``      | ``correct``（None 占位不猜）                      |
| ``signals``      | 合成 ``quality``/``latency``/``cost``/``thermal_headroom`` |
| ``latency_measured`` | ``false``（合成替身，seconds 占位 0.0）        |

三层 pick-one tier 是 pick-one 语义子类：每 query 只落一个 (device, model) 端点（cloud
侧无端点 → is_cloud=true）。成本口径为纯货币 USD/query（可直接进 $ 主轴）。cloud 侧折算
由 ``perquery_align.selected_model_of`` 映射到 m0（强档）。

解耦红线：本模块不出现任何具体设备名/画像名；观测名 → 抽象 id 的映射全部走
``hybridinfer_map.json``（配置层，允许观测名）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "hybridinfer_map.json"

DEFAULT_ROLE = "user"
DEFAULT_BENCHMARK = "hybridinfer"
DEFAULT_SCENARIO = "s10"      # 配置缺失时的兜底占位（端侧候选 e15+e16）


def _read_map(path: pathlib.Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _default_map() -> dict:
    return _read_map(DEFAULT_MAP_PATH)


def load_map(path: str | pathlib.Path | None = None) -> dict:
    """加载「观测名 → 抽象 id」映射配置；``path=None`` 时用包内默认配置。"""
    if path is None:
        return _default_map()
    return _read_map(pathlib.Path(path))


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class HybridInferAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测节点/画像名 → 抽象 id」映射（默认读包内
    ``hybridinfer_map.json``）。tier 映射：on-device → (d11, m1)、edge → (d11, m2)、
    cloud → is_cloud=true + 双 null。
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
        self._models: dict[str, str] = {
            str(k): str(v) for k, v in (cfg.get("models") or {}).items()
        }
        self._scenario_id = scenario_id or cfg.get("scenario_id") or DEFAULT_SCENARIO

    def map_device(self, observable: str | None) -> str | None:
        if observable is None:
            return None
        return self._devices.get(observable)

    def map_model(self, observable: str | None) -> str | None:
        if observable is None:
            return None
        return self._models.get(observable)

    def convert_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """一条 HybridInfer pick-one tier 决策记录 → 一条 ``device_bank`` 行。"""
        decision = str(step.get("decision") or "on-device")
        is_cloud = decision == "cloud"

        instance_id = str(step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        if is_cloud:
            device_id, model_id, scheduled_on = None, None, ""
        else:
            raw_device = str(step.get("selected_device") or "")
            device_id = self.map_device(raw_device)
            model_id = self.map_model(step.get("selected_model"))
            scheduled_on = raw_device

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

        signals = {}
        for key in ("quality", "latency", "cost", "thermal_headroom"):
            if step.get(key) is not None:
                signals[key] = step.get(key)

        return {
            "id": f"{instance_id}@{step_index}",
            "benchmark": benchmark,
            "instance_id": instance_id,
            "scenario_id": self._scenario_id,
            "step_index": step_index,
            "total_steps": total_steps,
            "role": DEFAULT_ROLE,
            "turn": step_index + 1,
            "messages": messages,
            "device_id": device_id,
            "model_id": model_id,
            "target_model_id": None,
            "scheduledOn": scheduled_on,
            "seconds": 0.0,
            "t0": 0.0,
            "correct": step.get("correct"),
            "output": step.get("output"),
            "latency_kind": "wall_s",
            "latency_measured": False,
            "is_cloud": is_cloud,
            "is_composite": False,
            "decision": decision,
            "signals": signals,
        }

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多条 HybridInfer 决策记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: HybridInferAdapter | None = None,
) -> int:
    """HybridInfer 决策 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or HybridInferAdapter()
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
        prog="python -m adapters.hybridinfer_adapter",
        description="HybridInfer 每 query on-device/edge/cloud 决策 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="HybridInfer 决策 JSONL（decision + 观测 + 题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/hybridinfer_map.json）")
    args = ap.parse_args()

    adapter = HybridInferAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
