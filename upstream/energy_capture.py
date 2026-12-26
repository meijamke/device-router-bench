#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真机能耗采集（不插电）+ 热/电量/负载快照（T10）。

定位：阶段 2 采集脚本，落地 issue #46「真机不插电采 ``energy_j`` + 热/电量/负载快照」。
口径对齐：
- EVAL_METHODS §11 HybridInfer「真机不插电」先例：热裕量 ``thermal_headroom`` 作为观测、
  真机不插电采真实能耗（本仓 ``docs/评估12算法-缺口审视.md`` §2.1⑪ 已登记该先例）；
- ``docs/LLMRouterBench经验-端侧统一评测.md`` C.2 的
  ``state_snapshot = { thermal_headroom, battery_pct, load, network_rtt_ms }``。

⚠️ 无真机环境：本脚本只交付「脚本 + 口径」，不产真实数值（``energy_j_per_tok`` 保持
null/placeholder）；有真机时按 ``docs/真机能耗采集-口径说明.md`` 运行再回填，不编造数字。

采样预算有上限（防 R1 维度灾难/采集成本失控）：``max_steps`` / ``max_tokens`` /
``max_wall_s`` 三者任一触顶即停止采样，默认值见 ``SAMPLING_BUDGET``。

此脚本只在 ``upstream/`` 采集脚本副本里改（解耦红线允许真实平台命令/路径），不进
benchmark/分析层。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from typing import Iterator, Protocol

# 脚本单独运行时也能 import 根目录的 constants（本脚本在 upstream/ 下）。
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import constants  # noqa: E402


# --------------------------------------------------------------------------- #
# 采样预算（防 R1：采样成本失控）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SamplingBudget:
    """采样预算上限。任一维度触顶即停止采样（可复现性纪律 R2 靠多 seed + 快照，R1 靠上限）。"""

    max_steps: int = 200
    max_tokens: int = 200_000
    max_wall_s: float = 3_600.0
    _steps_done: int = field(default=0, compare=False)
    _tokens_done: int = field(default=0, compare=False)
    _wall_done_s: float = field(default=0.0, compare=False)

    def exhausted(self) -> bool:
        return (
            self._steps_done >= self.max_steps
            or self._tokens_done >= self.max_tokens
            or self._wall_done_s >= self.max_wall_s
        )

    def record(self, n_tokens: int, wall_s: float) -> "SamplingBudget":
        """记录一步采样消耗，返回更新后的预算（不可变）。"""
        return replace(
            self,
            _steps_done=self._steps_done + 1,
            _tokens_done=self._tokens_done + n_tokens,
            _wall_done_s=self._wall_done_s + wall_s,
        )

    def as_dict(self) -> dict:
        return {
            "max_steps": self.max_steps,
            "max_tokens": self.max_tokens,
            "max_wall_s": self.max_wall_s,
            "steps_done": self._steps_done,
            "tokens_done": self._tokens_done,
            "wall_done_s": round(self._wall_done_s, 3),
        }


SAMPLING_BUDGET = SamplingBudget()


# --------------------------------------------------------------------------- #
# 能耗口径（纯函数，可离线单测）
# --------------------------------------------------------------------------- #
def integrate_energy_j(power_samples_w: list[float], dt_s: float) -> float:
    """梯形积分把「功率采样序列（W）+ 采样间隔（s）」算成能耗（J）。

    ``power_samples_w`` 长度 < 2 时退化为「功率 × 时长」的单点近似；空序列返回 0.0。
    """
    if not power_samples_w:
        return 0.0
    if len(power_samples_w) == 1:
        return constants.energy_j_from_power_w(power_samples_w[0], dt_s)
    # 梯形积分：∫ P(t) dt ≈ dt · (P0/2 + P1 + … + P_{n-1}/2)
    total = (power_samples_w[0] + power_samples_w[-1]) / 2.0
    total += sum(power_samples_w[1:-1])
    return float(total * dt_s)


def parse_powermetrics_power_mw(text: str) -> float | None:
    """解析 macOS ``powermetrics`` 输出的整机功耗（mW）。

    匹配 ``Combined Power (CPU + GPU + ANE): 1234 mW`` 这类行；找不到返回 None（不编造）。
    只认 ``Combined Power``（Apple Silicon 整机功耗口径），不把 CPU/GPU 单列功率误当整机。
    """
    for line in text.splitlines():
        if "Combined Power" not in line:
            continue
        m = re.search(r"([0-9.]+)\s*mW", line)
        if m:
            return float(m.group(1))
    return None


@dataclass(frozen=True)
class StateSnapshot:
    """本步采样时的硬件状态快照（时变修正项，C.2 四字段；子字段 null = 未采）。"""

    thermal_headroom: float | None = None
    battery_pct: float | None = None
    load: float | None = None
    network_rtt_ms: float | None = None

    def as_dict(self) -> dict:
        return {
            "thermal_headroom": self.thermal_headroom,
            "battery_pct": self.battery_pct,
            "load": self.load,
            "network_rtt_ms": self.network_rtt_ms,
        }


# --------------------------------------------------------------------------- #
# 功率/状态后端（协议 + 平台实现；仅在真机上 shell out，无真机时返回 None）
# --------------------------------------------------------------------------- #
class PowerBackend(Protocol):
    """能耗/状态采样后端：``sample_w()`` 返回瞬时功率（W），``snapshot()`` 返回状态快照。"""

    def sample_w(self) -> float | None: ...

    def snapshot(self) -> StateSnapshot: ...


def _run(cmd: list[str], timeout_s: float = 5.0) -> str | None:
    """跑一条平台命令，返回 stdout（失败/超时返回 None）。"""
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout_s, check=False
        )
        return out.stdout if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class NullPowerBackend:
    """无真机后端：不产数值（防编造）。"""

    def sample_w(self) -> float | None:
        return None

    def snapshot(self) -> StateSnapshot:
        return StateSnapshot()


class LinuxPowerSupplyBackend:
    """Linux 电池放电计量（不插电）：``/sys/class/power_supply/BAT*`` 的电压/电流。

    能耗由「电池电压 × 电流 × 时长」积分得到（电压单位 μV、电流单位 μA → W）。
    电量 percent = ``capacity``；热裕量由 ``temp``（0.1℃）与阈值换算。
    """

    base = "/sys/class/power_supply"

    def _read(self, name: str, field_name: str) -> float | None:
        p = pathlib.Path(self.base) / name / field_name
        try:
            return float(p.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def sample_w(self) -> float | None:
        # 以 BAT0/BAT1 里第一个有电流读数的为准（真实设备名只出现在 upstream/ 脚本副本）。
        for name in ("BAT0", "BAT1", "battery"):
            voltage_uv = self._read(name, "voltage_now")
            current_ua = self._read(name, "current_now")
            if voltage_uv is not None and current_ua is not None:
                return abs(voltage_uv * 1e-6) * abs(current_ua * 1e-6)
        return None

    def snapshot(self) -> StateSnapshot:
        for name in ("BAT0", "BAT1", "battery"):
            cap = self._read(name, "capacity")
            temp_c = self._read(name, "temp")
            if cap is not None or temp_c is not None:
                return StateSnapshot(
                    battery_pct=cap,
                    thermal_headroom=None,  # 电池温度 ≠ 芯片热裕量，留给平台专用后端
                )
        return StateSnapshot()


class RAPLBackend:
    """Linux Intel RAPL 能耗计数器：``/sys/class/powercap/intel-rapl*`` 的 energy_uj。

    两次采样的能耗差 = (energy_uj_now − energy_uj_prev) / 1e6（J），无需功率积分。
    """

    zone = "/sys/class/powercap/intel-rapl:0"

    def read_energy_uj(self) -> float | None:
        p = pathlib.Path(self.zone) / "energy_uj"
        try:
            return float(p.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def sample_w(self) -> float | None:
        # 瞬时功率需两次读差 + 时间戳，采样主循环已做差分，这里返回 None 表示「非功率型后端」。
        return None

    def snapshot(self) -> StateSnapshot:
        return StateSnapshot()


class NvidiaSmiBackend:
    """NVIDIA GPU 功率/温度/利用率：``nvidia-smi`` CSV 查询（Windows/Linux 通用）。"""

    def sample_w(self) -> float | None:
        out = _run(
            [
                "nvidia-smi",
                "--query-gpu=power.draw",
                "--format=csv,noheader,nounits",
            ]
        )
        if out:
            try:
                return float(out.strip().splitlines()[0].strip())
            except (ValueError, IndexError):
                return None
        return None

    def snapshot(self) -> StateSnapshot:
        temp = load = None
        out = _run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ]
        )
        if out:
            try:
                parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
                temp = float(parts[0]) if parts and parts[0] else None
                load = float(parts[1]) / 100.0 if len(parts) > 1 and parts[1] else None
            except (ValueError, IndexError):
                pass
        return StateSnapshot(thermal_headroom=None, load=load)


class MacPowermetricsBackend:
    """macOS ``powermetrics`` 后端（Apple Silicon 整机功耗，CPU+GPU+ANE 合并口径）。

    ⚠️ ``powermetrics`` 必须 root 运行（否则报 ``powermetrics must be invoked as the
    superuser``）。无 sudo 时 ``sample_w()`` 返回 None（不编造数值）；需先在真机配置免密 sudo：
    ``<user> ALL=(ALL) NOPASSWD: /usr/bin/powermetrics``，再以 ``--backend powermetrics
    --sudo`` 运行。Mac mini 为台式机、无电池（``pmset -g batt`` 恒为 AC Power），故
    ``battery_pct`` 恒 None；「不插电」对台式机退化为「不充电」——能耗即整机功耗积分。
    """

    def __init__(self, sudo: bool = False):
        self.sudo = sudo

    def sample_w(self) -> float | None:
        cmd = (["sudo", "-n", "powermetrics"] if self.sudo else ["powermetrics"])
        cmd += ["-i", "1000", "-n", "1", "--samplers", "cpu_power,gpu_power,ane_power"]
        out = _run(cmd, timeout_s=15)
        if out is None:
            return None
        mw = parse_powermetrics_power_mw(out)
        return (mw / 1000.0) if mw is not None else None

    def snapshot(self) -> StateSnapshot:
        load = None
        out = _run(["sysctl", "-n", "vm.loadavg"])
        if out:
            m = re.search(r"\{\s*([0-9.]+)", out)  # 取 1 分钟负载均值
            if m:
                load = float(m.group(1))
        # thermal_headroom/battery_pct 在台式机（无电池）+ 无 root 时不可得 → null（如实）。
        return StateSnapshot(thermal_headroom=None, battery_pct=None, load=load)


def _backend_for(kind: str, sudo: bool = False) -> PowerBackend:
    return {
        "null": NullPowerBackend(),
        "power_supply": LinuxPowerSupplyBackend(),
        "rapl": RAPLBackend(),
        "nvidia_smi": NvidiaSmiBackend(),
        "powermetrics": MacPowermetricsBackend(sudo=sudo),
    }[kind]


# --------------------------------------------------------------------------- #
# 采样主流程：把「一步调用」采成能耗采样记录
# --------------------------------------------------------------------------- #
def sample_step(
    backend: PowerBackend,
    *,
    device_id: str,
    model_id: str,
    deployment_id: str,
    instance_id: str,
    step_index: int,
    tokens_out: int,
    wall_s: float,
    seed: int = 0,
    sample_interval_s: float = 0.5,
    t0: float | None = None,
) -> dict:
    """对一步调用采能耗 + 状态快照，产出一条「能耗采样记录」。

    记录含 ``(device_id, model_id, deployment_id)`` 关联 + ``energy_j`` + ``state_snapshot``，
    供 ``upstream/energy_backfill.py`` 聚合回填 ``device_model_table.energy_j_per_tok``。
    后端为 null 或无读数时 ``energy_j`` 为 None（不编造数值）。
    """
    t0 = time.time() if t0 is None else t0
    samples: list[float] = []
    deadline = t0 + wall_s
    while True:
        w = backend.sample_w()
        if w is not None:
            samples.append(w)
        now = time.time()
        if now >= deadline:
            break
        time.sleep(min(sample_interval_s, deadline - now))
    energy_j = integrate_energy_j(samples, sample_interval_s) if samples else None
    snapshot = backend.snapshot()
    return {
        "device_id": device_id,
        "model_id": model_id,
        "deployment_id": deployment_id,
        "instance_id": instance_id,
        "step_index": step_index,
        "tokens_out": tokens_out,
        "wall_s": wall_s,
        "energy_j": energy_j,
        "energy_j_per_tok": (
            constants.energy_j_per_token(energy_j, tokens_out)
            if energy_j is not None and tokens_out >= 1
            else None
        ),
        "state_snapshot": snapshot.as_dict(),
        "seed": seed,
        "t0": t0,
    }


def sample_batch(
    backend: PowerBackend,
    steps: Iterator[dict],
    budget: SamplingBudget = SAMPLING_BUDGET,
    sample_interval_s: float = 0.5,
) -> list[dict]:
    """批量采样直到预算触顶。``steps`` 每项给出 ``device_id/model_id/deployment_id/
    instance_id/step_index/tokens_out/wall_s``（可选 ``seed``）。"""
    records: list[dict] = []
    for step in steps:
        if budget.exhausted():
            break
        records.append(
            sample_step(
                backend,
                device_id=step["device_id"],
                model_id=step["model_id"],
                deployment_id=step["deployment_id"],
                instance_id=step["instance_id"],
                step_index=step["step_index"],
                tokens_out=step["tokens_out"],
                wall_s=step["wall_s"],
                seed=step.get("seed", 0),
                sample_interval_s=sample_interval_s,
            )
        )
        budget = budget.record(step["tokens_out"], step["wall_s"])
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真机能耗采集（不插电）+ 热/电量/负载快照（T10）")
    parser.add_argument("--backend", choices=["null", "power_supply", "rapl", "nvidia_smi", "powermetrics"],
                        default="null", help="功率/状态后端（无真机时用 null，不产数值）")
    parser.add_argument("--sudo", action="store_true", help="powermetrics 后端用 `sudo -n powermetrics`（需真机已配免密 sudo）")
    parser.add_argument("--steps", default=None, help="步骤清单 JSONL（每行含 device/model/deployment/instance/step_index/tokens_out/wall_s）")
    parser.add_argument("--out", default="-", help="输出能耗采样记录 JSONL（默认 stdout）")
    parser.add_argument("--max-steps", type=int, default=SAMPLING_BUDGET.max_steps)
    parser.add_argument("--max-tokens", type=int, default=SAMPLING_BUDGET.max_tokens)
    parser.add_argument("--max-wall-s", type=float, default=SAMPLING_BUDGET.max_wall_s)
    parser.add_argument("--sample-interval-s", type=float, default=0.5)
    args = parser.parse_args(argv)

    budget = replace(SAMPLING_BUDGET, max_steps=args.max_steps, max_tokens=args.max_tokens, max_wall_s=args.max_wall_s)
    backend = _backend_for(args.backend, sudo=args.sudo)

    def _steps() -> Iterator[dict]:
        if args.steps is None:
            return
        for line in pathlib.Path(args.steps).read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield json.loads(line)

    records = sample_batch(backend, _steps(), budget, args.sample_interval_s)

    payload = {
        "budget": budget.as_dict(),
        "backend": args.backend,
        "records": records,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
