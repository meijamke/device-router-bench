#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BABR adapter：每步 commit/continue/defer 链式阶段路由 → device_bank step 行。

把 BABR（2612.02027，多阶段级联 commit/continue/defer，per-step）的每步决策/观测
轨迹映射成 DeviceRouterBench 的 ``device_bank.jsonl`` step 行，每行过
``device_schema.json``。

输入（按 BABR 的每步决策形状约定；本仓不自带 BABR 源码，用合成信号替身）：

- ``instance_id``/``step_index``/``total_steps``/``benchmark``/``context``：题面/身份；
- ``decision``：三态 ``commit`` | ``continue`` | ``defer``；
- ``selected_model``/``selected_device``：commit/continue 选中的画像/节点观测名；
- ``defer``：bool/str（defer 时为 ``true`` 或 ``"human"``，其余 null）；
- ``correct``：可选（None 占位，统一 judge 后由 perstep_align 回填）；
- ``confidence``/``entropy``/``margin``：合成置信家族信号（BABR 的「置信家族特征」
  离线替身，落 ``signals``，不承诺统一数值/口径）；
- ``output``：可选模型答案。

字段映射（对应 ``docs/横向可比性审视.md`` §3.2 BABR）：

| device_bank      | BABR 来源                                           |
|------------------|-----------------------------------------------------|
| ``decision``     | ``decision``（``commit``/``continue``/``defer``）   |
| ``defer``        | ``true``/``"human"``（defer-human）；否则 null       |
| ``device_id``    | 经配置映射 ``d7``（defer 步仍带级联阶段端点）        |
| ``model_id``     | 经配置映射 ``m1/m2/m0``（defer 步仍带该阶段模型）    |
| ``is_cloud``     | 恒 false（defer-human 非云）                        |
| ``correct``      | ``correct``（None 占位；defer-human 无矩阵判定 → 恒 null）|
| ``signals``      | 合成 ``confidence``/``entropy``/``margin``          |
| ``latency_measured`` | ``false``（合成替身，seconds 占位 0.0）          |

defer-human 的最终委派结果落在 ``decision="defer"`` + ``defer=true/“human”``（仍带
级联阶段端点，因为该阶段模型已运行、只是最终委派给人）；质量轴 defer-human 无矩阵
判定 → ``correct`` 恒 null，由 ``perstep_align.defer_cost_h`` 在折算层把「人工
deferral 成本 h」记进成本轴（``babr_map.json`` 的 ``defer.defer_cost_usd`` 占位默认值）。

解耦红线：本模块不出现任何具体设备名/画像名；观测节点/画像名 → 抽象 id 的映射全部走
``babr_map.json``（配置层，允许观测名）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
from functools import lru_cache
from typing import Any, Iterable, Mapping

BASE = pathlib.Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE / "babr_map.json"

# 轨迹不携带的字段的「如实说明缺省取法」（见模块 docstring）：
DEFAULT_ROLE = "user"        # BABR 每步决策无 DAG 角色 → 归因到 user 输入侧
DEFAULT_BENCHMARK = "babr"   # step.benchmark 为空时的占位
DEFAULT_SCENARIO = "s6"      # 配置缺失时的兜底占位（级联候选 e7+e8+e9）


def _read_map(path: pathlib.Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _default_map() -> dict:
    return _read_map(DEFAULT_MAP_PATH)


def load_map(path: str | pathlib.Path | None = None) -> dict:
    """加载「观测节点/画像名 → 抽象 id」映射配置；``path=None`` 时用包内默认配置。"""
    if path is None:
        return _default_map()
    return _read_map(pathlib.Path(path))


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class BabrAdapter:
    """实现 ``adapters.contract.TrajectoryProducerAdapter``（结构实现，不继承）。

    ``mapping``/``map_path`` 二选一提供「观测节点/画像名 → 抽象 id」映射（默认读包内
    ``babr_map.json``）。``scenario_id`` 可覆盖配置里的默认场景。defer-human 无
    (device, model) 端点 → ``decision="defer"`` + ``defer=true/“human”`` + 双 null。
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
        """观测节点名 → 抽象 ``d?``；未知/空 → ``None``（由 schema/硬约束兜底拒绝）。"""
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
        """一条 BABR 三态决策记录 → 一条 ``device_bank`` 行。"""
        decision = str(step.get("decision") or "commit")
        is_defer = decision == "defer" or bool(step.get("defer"))

        instance_id = str(step.get("instance_id") or "?")
        step_index = _to_int(step.get("step_index"), 0)
        benchmark = str(step.get("benchmark") or DEFAULT_BENCHMARK)

        # total_steps 边界：缺失 / <1 → 回退 step_index + 1（至少覆盖到本步）。
        total_steps = _to_int(step.get("total_steps"), step_index + 1)
        if total_steps < 1:
            total_steps = step_index + 1

        # 三态 device/model 映射：defer-human 仍带级联阶段端点（该阶段模型已运行，
        # 最终委派给人），defer 标记最终委派结果；质量轴 defer-human 无矩阵判定，
        # 由 perstep_align 折算层处理（correct 恒 None + defer 成本 h）。
        if is_defer:
            defer = step.get("defer") if isinstance(step.get("defer"), str) else True
            raw_device = str(step.get("selected_device") or "")
            device_id = self.map_device(raw_device)
            model_id = self.map_model(step.get("selected_model"))
            scheduled_on = raw_device
        else:
            raw_device = str(step.get("selected_device") or "")
            device_id = self.map_device(raw_device)
            model_id = self.map_model(step.get("selected_model"))
            scheduled_on = raw_device
            defer = None

        context = str(step.get("context") or "")
        messages = [{"role": "user", "content": context}] if context else []

        # 合成置信家族信号（BABR 置信家族特征离线替身，只落位、不承诺口径）。
        signals = {}
        for key in ("confidence", "entropy", "margin"):
            if step.get(key) is not None:
                signals[key] = step.get(key)

        # defer-human 无模型 → correct 恒 null（不猜）；其余保留（None 占位）。
        correct = None if is_defer else step.get("correct")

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
            "output": None if is_defer else step.get("output"),
            "latency_kind": "wall_s",
            "latency_measured": False,
            "is_cloud": False,
            "is_composite": False,
            "decision": decision,
            "defer": defer,
            "signals": signals,
        }

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多步 BABR 记录 → 多条 ``device_bank`` 行。"""
        return [self.convert_step(s) for s in steps]


def convert_file(
    input_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    adapter: BabrAdapter | None = None,
) -> int:
    """BABR 决策 JSONL → device_bank step 行 JSONL；返回写入行数。"""
    adapter = adapter or BabrAdapter()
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
        prog="python -m adapters.babr_adapter",
        description="BABR 每步 commit/continue/defer 决策 JSONL → DeviceRouterBench device_bank JSONL。",
    )
    ap.add_argument("--input", required=True, help="BABR 决策 JSONL（decision + 观测 + 题面行）")
    ap.add_argument("--output", required=True, help="输出 device_bank JSONL")
    ap.add_argument("--map", default=None, help="映射配置 JSON 路径（默认 adapters/babr_map.json）")
    args = ap.parse_args()

    adapter = BabrAdapter(map_path=args.map)
    total = convert_file(args.input, args.output, adapter)
    print(f"wrote {args.output} ({total} 行)")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
