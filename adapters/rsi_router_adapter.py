#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RSI-Router adapter：每子任务 subtask→large/small+skill → device_bank step 行。

把 RSI-Router（2609.34712，子任务级大/小模型路由，per-subtask）的每子任务决策/观测
轨迹映射成 DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过 ``device_schema.json``。

输入（按 RSI-Router 的每子任务决策形状约定；本仓不自带 RSI-Router 源码，用注入规则替身）：

- ``instance_id``/``step_index``/``total_steps``/``benchmark``/``context``：题面/身份；
- ``decision``：``large`` | ``small``（子任务 → 大/小模型）；
- ``selected_device``/``selected_model``：子任务节点/画像观测名；
- ``subtask``/``skill_text``/``confidence``：合成子任务定义/模型专属 skill/置信（落
  ``signals``，skill 作诊断轴不进质量/成本主轴）；
- ``correct``：可选（None 占位，统一 judge 后由 persubtask_align 回填）；
- ``output``：可选模型答案。

字段映射（对应 ``docs/横向可比性审视.md`` §3.4 RSI-Router）：

| device_bank      | RSI-Router 来源                                   |
|------------------|---------------------------------------------------|
| ``decision``     | ``decision``（``large``/``small``）               |
| ``device_id``    | 经配置映射 ``d12``（子任务节点）                  |
| ``model_id``     | ``large``→m0、``small``→m1（经配置映射）          |
| ``is_cloud``     | 恒 false（large/small 都挂在子任务节点）          |
| ``correct``      | ``correct``（None 占位不猜）                      |
| ``signals``      | 合成 ``subtask``/``skill_text``/``confidence``    |
| ``latency_measured`` | ``false``（合成替身，seconds 占位 0.0）        |

RSI-Router 是 learned 学习式路由（subtask→model），真实 Codex 演化不可得 → 注入规则跑
「能力上限」对照（``docs/横向可比性审视.md`` §3.4/C0）。成本口径为 USD 官方价（可直接
进 $ 主轴）。与 Delegent（harness 非 learned）按「learned vs harness」分开描述、不硬比。

解耦红线：本模块不出现任何具体设备名/画像名；观测名 → 抽象 id 的映射全部走
``rsi_router_map.json``（配置层，允许观测名）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "rsi_router_map.json"

DEFAULT_ROLE = "user"
DEFAULT_BENCHMARK = "rsi-router"
DEFAULT_SCENARIO = "s11"      # 配置缺失时的兜底占位（子任务候选 e17+e18）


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


class RsiRouterAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测节点/画像名 → 抽象 id」映射（默认读包内
    ``rsi_router_map.json``）。subtask→large/small：large → (d12, m0)、small → (d12, m1)。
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
        """一条 RSI-Router 子任务决策记录 → 一条 ``device_bank`` 行。"""
        decision = str(step.get("decision") or "large")
        instance_id = str(step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        raw_device = str(step.get("selected_device") or "")
        device_id = self.map_device(raw_device)
        model_id = self.map_model(step.get("selected_model"))

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

        signals = {}
        for key in ("subtask", "skill_text", "confidence"):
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
            "scheduledOn": raw_device,
            "seconds": 0.0,
            "t0": 0.0,
            "correct": step.get("correct"),
            "output": step.get("output"),
            "latency_kind": "wall_s",
            "latency_measured": False,
            "is_cloud": False,
            "is_composite": False,
            "decision": decision,
            "signals": signals,
        }

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多条 RSI-Router 决策记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: RsiRouterAdapter | None = None,
) -> int:
    """RSI-Router 决策 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or RsiRouterAdapter()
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
        prog="python -m adapters.rsi_router_adapter",
        description="RSI-Router 每子任务 large/small 决策 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="RSI-Router 决策 JSONL（decision + 观测 + 题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/rsi_router_map.json）")
    args = ap.parse_args()

    adapter = RsiRouterAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
