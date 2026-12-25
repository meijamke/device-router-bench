#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hera adapter：每步二值 device/cloud 决策 → device_bank step 行。

把 Hera（2605.24598，step 级设备-云协调器，per-step）的每步决策/观测轨迹映射成
DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过 ``device_schema.json``。

输入（按 Hera 的每步决策形状约定；本仓不自带 Hera 源码，用合成信号替身）：

- ``instance_id``/``step_index``/``total_steps``/``benchmark``/``context``：题面/身份；
- ``decision``：二值 ``device`` | ``cloud``；
- ``selected_device``：device 侧观测设备名（cloud 侧为空）；
- ``correct``：可选（None 占位，统一 judge 后由 perstep_align 回填）；
- ``score``/``confidence``/``entropy``：合成路由信号（Hera 的 ``sample``/``select``/``rank``
  的离线替身，落 ``signals``，不承诺统一数值/口径）；
- ``output``：可选模型答案。

字段映射（对应 ``docs/横向可比性审视.md`` §3.2 Hera）：

| device_bank      | Hera 来源                                      |
|------------------|------------------------------------------------|
| ``decision``     | ``decision``（``device``/``cloud``）           |
| ``device_id``    | device → 经配置映射 ``d6``；cloud → null       |
| ``model_id``     | 由 ``device_id`` 经 ``endpoints.json`` 反查（d6 ⇒ m1）；cloud → null |
| ``is_cloud``     | ``decision == "cloud"``                        |
| ``correct``      | ``correct``（None 占位不猜）                   |
| ``signals``      | 合成 ``score``/``confidence``/``entropy``      |
| ``latency_measured`` | ``false``（合成替身，seconds 占位 0.0）     |

二值 device/cloud 是「多设备多模型矩阵」的退化（``docs/横向可比性审视.md`` §3.2）：
device 侧本地弱模型 m1、cloud 侧强模型 m0；折算到质量轴由
``perstep_align.binary_selected_model`` 完成（cloud → m0、device → m1），本 adapter
只如实标记二值决策 + 端点，不冒充质量差异。

解耦红线：本模块不出现任何具体设备名/画像名；观测设备名 → 抽象 id 的映射全部走
``hera_map.json``（配置层，允许观测名）。``model_id`` 走 ``constants.endpoint_by_device``
反查（抽象 id → 端点 → 模型），不硬编码。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "hera_map.json"

# model_id 由设备 → endpoints.json 反查（抽象 id → 端点 → 模型），走 constants.py。
sys.path.insert(0, str(BASE.parent))
from constants import endpoint_by_device  # noqa: E402

# 轨迹不携带的字段的「如实说明缺省取法」（见模块 docstring）：
DEFAULT_ROLE = "user"        # Hera 每步决策无 DAG 角色 → 归因到 user 输入侧
DEFAULT_BENCHMARK = "hera"   # step.benchmark 为空时的占位
DEFAULT_SCENARIO = "s5"      # 配置缺失时的兜底占位（device 侧唯一边缘端点 e6）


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


class HeraAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测设备名 → 抽象 id」映射（默认读包内
    ``hera_map.json``）。``scenario_id`` 可覆盖配置里的默认场景。``model_id`` 由
    ``device_id`` 经 ``endpoints.json`` 反查（device 侧 ⇒ m1；cloud 侧置 null）。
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
        """设备抽象 id → 端点反查的模型抽象 id（d6 ⇒ m1）；无端点 → ``None``。"""
        if not device_id:
            return None
        endpoint = endpoint_by_device(device_id)
        return endpoint["model_id"] if endpoint else None

    # ---- 转换 ---------------------------------------------------------------

    def convert_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """一条 Hera 二值决策记录 → 一条 ``device_bank`` 行。"""
        decision = str(step.get("decision") or "device")
        is_cloud = decision == "cloud"
        raw_device = str(step.get("selected_device") or "")

        instance_id = str(step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        # total_steps 边界：缺失 / <1 → 回退 step_index + 1（至少覆盖到本步）。
        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        # 二值 device/cloud 的 device/model 映射。
        if is_cloud:
            device_id, model_id, scheduled_on = None, None, ""
        else:
            device_id = self.map_device(raw_device)
            model_id = self.model_for_device(device_id)
            scheduled_on = raw_device

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

        # 合成路由信号（Hera sample/select/rank 的离线替身，只落位、不承诺口径）。
        signals = {}
        for key in ("score", "confidence", "entropy"):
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
        """多步 Hera 记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: HeraAdapter | None = None,
) -> int:
    """Hera 决策 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or HeraAdapter()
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
        prog="python -m adapters.hera_adapter",
        description="Hera 每步二值 device/cloud 决策 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="Hera 决策 JSONL（decision + 观测 + 题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/hera_map.json）")
    args = ap.parse_args()

    adapter = HeraAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
