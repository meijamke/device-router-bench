#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-REF adapter：每 query 三态 local/cloud/abstain → device_bank step 行。

把 Self-REF（2410.13284，confidence-token + 拒答，per-query）的每 query 三态决策/观测
轨迹映射成 DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过 ``device_schema.json``。

输入（按 Self-REF 的每 query 决策形状约定；本仓不自带 Self-REF 源码，用合成信号替身）：

- ``instance_id``/``step_index``/``total_steps``/``benchmark``/``context``：题面/身份；
- ``decision``：三态 ``local`` | ``cloud`` | ``abstain``；
- ``selected_device``/``selected_model``：local 侧本地设备/画像观测名（cloud/abstain 侧为空）；
- ``confidence``：合成置信 token 概率替身（落 ``signals``，占位）；
- ``correct``：可选（None 占位；abstain 恒 null，统一 judge 后由 perquery_align 回填非 abstain 步）；
- ``output``：可选模型答案（abstain 恒 null）。

字段映射（对应 ``docs/横向可比性审视.md`` §3.1 Self-REF）：

| device_bank      | Self-REF 来源                                      |
|------------------|----------------------------------------------------|
| ``decision``     | ``decision``（``local``/``cloud``/``abstain``）    |
| ``abstained``    | ``decision == "abstain"``                          |
| ``device_id``    | local/abstain → 经配置映射 ``d9``；cloud → null    |
| ``model_id``     | local/abstain → ``m1``；cloud → null               |
| ``is_cloud``     | ``decision == "cloud"``                            |
| ``correct``      | abstain → 恒 null（拒答无判定）；其余保留 None 占位 |
| ``output``       | abstain → 恒 null                                  |
| ``signals``      | 合成 ``confidence``（CN/UN 置信替身）              |
| ``latency_measured`` | ``false``（合成替身，seconds 占位 0.0）         |

三态含「拒答」是本仓 schema/第 2 层需扩展的输出（``docs/评估12算法-缺口审视.md`` G3）：
abstain 步仍带本地端点（本地模型已生成 ŷ、最终拒答），``abstained=true`` 标记拒答语义、
``correct`` 恒 null（无判定），折算进统一 correct 轴由 ``perquery_align`` 完成——abstain
步不进质量分母、refusal 率作诊断轴（``docs/横向可比性审视.md`` §3.1/C2）。cloud 侧折算
由 ``perquery_align.selected_model_of`` 映射到 m0（强档），本 adapter 只如实标记三态 +
端点，不冒充质量差异。

解耦红线：本模块不出现任何具体设备名/画像名；观测名 → 抽象 id 的映射全部走
``self_ref_map.json``（配置层，允许观测名）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "self_ref_map.json"

# 轨迹不携带的字段的「如实说明缺省取法」（见模块 docstring）：
DEFAULT_ROLE = "user"
DEFAULT_BENCHMARK = "self-ref"
DEFAULT_SCENARIO = "s8"       # 配置缺失时的兜底占位（local 侧唯一边缘端点 e12）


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


class SelfRefAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测设备/画像名 → 抽象 id」映射（默认读包内
    ``self_ref_map.json``）。三态映射：local/abstain → (d9, m1)；cloud → is_cloud=true
    + 双 null。abstain 步 ``correct``/``output`` 恒 null（拒答无判定）。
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

    # ---- 抽象 id 映射（零硬编码：只查配置）----------------------------------

    def map_device(self, observable: str | None) -> str | None:
        """观测设备名 → 抽象 ``d?``；未知/空 → ``None``。"""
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
        """一条 Self-REF 三态决策记录 → 一条 ``device_bank`` 行。"""
        decision = str(step.get("decision") or "local")
        is_cloud = decision == "cloud"
        is_abstain = decision == "abstain"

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
        for key in ("confidence",):
            if step.get(key) is not None:
                signals[key] = step.get(key)

        # abstain = 拒答：本地模型已生成 ŷ 但最终不给出答案 → 无判定（correct/output 恒 null）。
        correct = None if is_abstain else step.get("correct")
        output = None if is_abstain else step.get("output")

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
            "correct": correct,
            "output": output,
            "latency_kind": "wall_s",
            "latency_measured": False,
            "is_cloud": is_cloud,
            "is_composite": False,
            "decision": decision,
            "abstained": is_abstain,
            "signals": signals,
        }

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多条 Self-REF 三态记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: SelfRefAdapter | None = None,
) -> int:
    """Self-REF 三态决策 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or SelfRefAdapter()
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
        prog="python -m adapters.self_ref_adapter",
        description="Self-REF 每 query local/cloud/abstain 决策 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="Self-REF 决策 JSONL（decision + 观测 + 题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/self_ref_map.json）")
    args = ap.parse_args()

    adapter = SelfRefAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
