#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AgentRouter adapter：``device_trajectory.step_to_dict`` 的 JSONL → device_bank step 行。

把 AgentRouter 真实设备轨迹（``agent-router/device_trajectory.py`` 的
:func:`device_trajectory.step_to_dict` 输出，字段见该文件 L156-L173）逐行映射成
DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过 ``device_schema.json``。

字段映射（对应 ``docs/审视-对比口径具体化与第2层打分.md`` §3.3）：

| device_bank    | AgentRouter ``step_to_dict`` 来源                                       |
|----------------|--------------------------------------------------------------------------|
| ``id``         | ``instance_id@step_index``（即 :func:`device_trajectory.step_prefix_id`）|
| ``benchmark``  | ``step.benchmark``（空则默认 ``agentrouter``）                            |
| ``instance_id``| ``step.instance_id``（空则 ``?``）                                        |
| ``scenario_id``| 走配置 ``agentrouter_map.json`` 的 ``scenario_id``（轨迹不携带场景）      |
| ``step_index`` | ``step.step_index``                                                       |
| ``total_steps``| ``step.total_steps``；缺失/``<1`` 时回退 ``step_index + 1``               |
| ``role``       | 缺省：轨迹无 DAG 角色 → ``"user"``（如实说明，见下）                      |
| ``turn``       | 缺省：轨迹无 turn → ``step_index + 1``（1-based 步号，如实说明）          |
| ``messages``   | ``step.context``（组装好的前缀文本）→ 单条 user 消息                      |
| ``device_id``  | ``selected_device_id``（如 ``device-weak``）→ 经配置映射到 ``d?``         |
| ``model_id``   | ``selected_model_id``（如 ``model:qwen2.5-7b:v1`` / 复合画像）→ 映射 ``m?`` |
| ``target_model_id`` | 恒 ``null``（第 2 层降级验证外填；score.py 已出 target 逻辑，端到端回填走 W5）|
| ``scheduledOn``| ``selected_device_id`` 原始观测名（cloud/复合无单设备 → 空串）            |
| ``seconds``    | ``observations[selected_model_id].end_to_end_latency_ms / 1000``          |
| ``t0``         | ``step.collected_at``（ISO）→ Unix 秒；不可解析 → ``0.0``（如实说明）     |
| ``correct``    | ``observations[selected_model_id].success``（``None`` 未判定原样保留 null）|
| ``output``     | ``step.output``（``None`` 原样保留）                                       |
| ``latency_kind`` / ``latency_measured`` / ``latency_ms`` | ``wall_s`` / ``true`` / ``end_to_end_latency_ms`` |

三类 ``Selection`` 的处理（对应 ``agent.py`` 的 ``Selection``）：

1. **单模型命中**：``selected_device_id``/``selected_model_id`` 均非空 → 各自经配置映射；
   ``is_cloud=false``。
2. **MoA 复合**（``selected_device_id`` 为 null 且非 cloud）：模型映射到复合画像 ``m?``，
   无单一设备 → ``device_id=null``、``is_composite=true``（``step_to_dict`` 不记设备组）。
3. **上云**（``is_cloud=true``）：``device_id=null``、``model_id=null``、``is_cloud=true``；
   ``correct/second`` 仍从 ``observations[selected_model_id]`` 读（cloud 步的
   ``selected_model_id`` = 兜底首选画像，用于观测回填，不进 ``model_id`` 输出）。

解耦红线：本模块不出现任何具体设备名/画像名；设备/画像观测名 → 抽象 id 的映射全部走
``agentrouter_map.json``（配置层，允许观测名，见该文件 ``_comment``）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "agentrouter_map.json"

# 轨迹不携带的字段的「如实说明缺省取法」（见模块 docstring）：
DEFAULT_ROLE = "user"              # DeviceTrajectoryStep 无 DAG 角色 → 归因到 user 输入侧
DEFAULT_BENCHMARK = "agentrouter"  # step.benchmark 为空时的占位
DEFAULT_SCENARIO = "s0"            # 配置缺失时的兜底占位（轨迹不携带场景）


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


def parse_t0(collected_at: str) -> float:
    """``collected_at``（ISO 时间串）→ Unix 秒（float）；不可解析/为空 → ``0.0``。

    如实说明：轨迹没带其他时间戳时无法还原 t0，回退 0.0（schema 只要求 number，
    语义上由采集端/下游按 ``collected_at`` 对齐的时间轴决定）。
    """
    if not collected_at:
        return 0.0
    try:
        return datetime.fromisoformat(collected_at).timestamp()
    except ValueError:
        return 0.0


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class AgentRouterAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测名 → 抽象 id」映射（默认读包内
    ``agentrouter_map.json``）。``scenario_id`` 可覆盖配置里的默认场景。
    """

    def __init__(
        self,
        mapping: Mapping[str, Any] | None = None,
        map_path: str | pathlib.Path | None = None,
        *,
        scenario_id: str | None = None,
    ) -> None:
        cfg = dict(mapping) if mapping is not None else load_map(map_path)
        self._devices: dict[str, str] = {str(k): str(v) for k, v in (cfg.get("devices") or {}).items()}
        self._models: dict[str, str] = {str(k): str(v) for k, v in (cfg.get("models") or {}).items()}
        self._scenario_id = scenario_id or cfg.get("scenario_id") or DEFAULT_SCENARIO

    # ---- 抽象 id 映射（零硬编码：只查配置）----------------------------------

    def map_device(self, observable: str | None) -> str | None:
        """观测设备 id → 抽象 ``d?``；未知/空 → ``None``（由 schema/硬约束兜底拒绝）。"""
        if observable is None:
            return None
        return self._devices.get(observable)

    def map_model(self, observable: str | None) -> str | None:
        """观测画像 id → 抽象 ``m?``；未知/空 → ``None``。"""
        if observable is None:
            return None
        return self._models.get(observable)

    # ---- 转换 ---------------------------------------------------------------

    def convert_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """一条 ``step_to_dict`` 轨迹 step → 一条 ``device_bank`` 行。"""
        instance_id = str(step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        raw_device = step.get("selected_device_id")
        raw_model = step.get("selected_model_id")
        is_cloud = bool(step.get("is_cloud", False))

        # total_steps 边界：缺失 / <1 → 回退 step_index + 1（至少覆盖到本步）。
        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        # 三类 Selection 的 device/model 映射。
        if is_cloud:
            device_id, model_id, is_composite, scheduled_on = None, None, False, ""
        elif raw_device is None:
            # MoA 复合：step_to_dict 不记设备组（assignments），无单一设备可映射。
            device_id, model_id, is_composite, scheduled_on = (
                None, self.map_model(raw_model), True, ""
            )
        else:
            device_id = self.map_device(raw_device)
            model_id = self.map_model(raw_model)
            is_composite, scheduled_on = False, str(raw_device)

        # 观测：keyed by 原始 selected_model_id（cloud 步 selected_model_id = 兜底画像）。
        observations = step.get("observations") or {}
        obs = (
            observations.get(raw_model)
            if isinstance(observations, Mapping) and raw_model is not None
            else None
        )
        success = obs.get("success") if isinstance(obs, Mapping) else None
        latency_ms = (
            float(obs.get("end_to_end_latency_ms") or 0.0)
            if isinstance(obs, Mapping)
            else 0.0
        )

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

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
            "seconds": latency_ms / 1000.0,
            "t0": parse_t0(str(step.get("collected_at") or "")),
            "correct": success,
            "output": step.get("output"),
            "latency_kind": "wall_s",
            "latency_measured": True,
            "latency_ms": latency_ms,
            "is_cloud": is_cloud,
            "is_composite": is_composite,
        }

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多步 ``step_to_dict`` 记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: AgentRouterAdapter | None = None,
) -> int:
    """AgentRouter 轨迹 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or AgentRouterAdapter()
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
        prog="python -m adapters.agentrouter_adapter",
        description="AgentRouter device_trajectory JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="AgentRouter 轨迹 JSONL（step_to_dict 行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/agentrouter_map.json）")
    args = ap.parse_args()

    adapter = AgentRouterAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())