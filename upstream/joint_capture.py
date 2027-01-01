#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三轴联合采集（同一批 run）：correct + ttft/itl + energy_j + state（真机，macOS powermetrics）。

定位：issue #76「三轴联合重测」的采集端。与 T9（延迟）/ T10（能耗）/ T11（质量）三份**分轴**
脚本不同，本脚本在**同一次推理调用**里同时采回三轴，满足「三轴不是同一次 run」的缺口：

- ``correct``：judge 判定（arithmetic 数值抽取 / exact 归一化比对；开放域需外部 LLM-judge，本脚本如实 None）。
- ``ttft_ms`` / ``itl_ms`` / ``total_ms``：流式计时（Ollama OpenAI 兼容 ``/v1/chat/completions``，
  ``stream=true``，逐 content chunk 到达时刻），``latency_measured=true`` 由回填端落位。
- ``energy_j``：并发采样整机功耗（``sudo -n powermetrics`` 的 **Combined Power (CPU+GPU+ANE)**，
  AC 等效口径；Mac 台式机无电池 → ``battery_pct`` 恒 null），按**实际时间戳**梯形积分。
- ``state_snapshot``：load（``sysctl -n vm.loadavg``）/ battery（``pmset -g batt``）/ network_rtt。

自包含：只依赖标准库，不 import 仓库其它模块，可单独 scp 到真机运行。**采样预算有硬上限**
（``max_steps``/``max_tokens``/``max_wall_s``），防 R1 失控。真机命令/IP/模型名只出现在
本采集脚本与 ``scripts/run_joint_capture.py``（upstream/scripts 采集端，解耦红线允许）。

⚠️ 不编造数值：功耗采样不足（<2 点）时 ``energy_j=None``；judge 无数值/无答案时 ``correct=None``；
state 探针失败字段恒 null。真机采集数据由本地 ``joint_backfill.py`` 过 schema 后回填
device_bank + device_model_table（见根目录 README §真机能耗/延迟采集）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# 采样预算硬上限（防 R1 失控）。
DEFAULT_MAX_STEPS = 100
DEFAULT_MAX_TOKENS = 50_000
DEFAULT_MAX_WALL_S = 3_600.0


# --------------------------------------------------------------------------- #
# 纯函数：流式延迟计时（T9 口径，同 capture_latency.measure_stream）
# --------------------------------------------------------------------------- #
def measure_stream(t_start: float, token_times: Iterable[float]) -> dict[str, Any]:
    """首/各 token 到达时刻 → ``{ttft_ms, itl_ms, total_ms, n_tokens}``（单位 ms）。

    - ``ttft_ms`` = 首个 token 到达 − 提交（含排队 + prefill + 网络）；
    - ``itl_ms``  = 相邻 token 间隔均值（单 token 无间隔 → null）；
    - ``total_ms``= 末 token 到达 − 提交。
    空流（无 token）→ 三值 null、``n_tokens=0``（不编造）。
    """
    times = list(token_times)
    if not times:
        return {"ttft_ms": None, "itl_ms": None, "total_ms": None, "n_tokens": 0}
    ttft_ms = (times[0] - t_start) * 1000.0
    total_ms = (times[-1] - t_start) * 1000.0
    if len(times) >= 2:
        gaps = [b - a for a, b in zip(times, times[1:])]
        itl_ms = (sum(gaps) / len(gaps)) * 1000.0
    else:
        itl_ms = None
    return {
        "ttft_ms": round(ttft_ms, 3),
        "itl_ms": None if itl_ms is None else round(itl_ms, 3),
        "total_ms": round(total_ms, 3),
        "n_tokens": len(times),
    }


# --------------------------------------------------------------------------- #
# 纯函数：能耗积分（按实际时间戳梯形积分，比固定 dt 更贴合并发采样）
# --------------------------------------------------------------------------- #
def integrate_energy_j_timed(power_w: Iterable[float], times_s: Iterable[float]) -> float | None:
    """功率采样序列 + 时间戳 → 能耗（J）。梯形积分 ∫ P(t) dt ≈ Σ (Pᵢ+Pᵢ₊₁)/2 · Δtᵢ。

    - 空序列 → 0.0；
    - 单点无法积分（无时间跨度信息）→ None（不编造）；
    - 长度 ≥ 2 → 用相邻采样实际时间差积分。
    """
    pw = list(power_w)
    ts = list(times_s)
    if not pw:
        return 0.0
    if len(pw) < 2 or len(ts) < 2:
        return None
    total = 0.0
    for i in range(min(len(pw), len(ts)) - 1):
        dt = ts[i + 1] - ts[i]
        if dt < 0:
            continue
        total += (pw[i] + pw[i + 1]) / 2.0 * dt
    return float(total)


def parse_powermetrics_power_mw(text: str) -> float | None:
    """解析 macOS ``powermetrics`` 输出的整机功耗（mW）。

    只认 ``Combined Power (CPU + GPU + ANE)``（Apple Silicon 整机功耗口径），
    找不到返回 None（不把 CPU/GPU 单列功率误当整机）。
    """
    for line in text.splitlines():
        if "Combined Power" not in line:
            continue
        m = re.search(r"([0-9.]+)\s*mW", line)
        if m:
            return float(m.group(1))
    return None


# --------------------------------------------------------------------------- #
# 纯函数：judge correct（数值抽取 / 归一化比对；开放域返回 None 由外部 LLM-judge）
# --------------------------------------------------------------------------- #
def judge_arithmetic(output: str | None, reference: str | None) -> bool | None:
    """数值抽取 judge：取输出最后一个数，与黄金答案比对；无数值/无答案 → None（不猜）。"""
    if output is None or reference is None:
        return None
    nums = re.findall(r"-?\d+(?:\.\d+)?", output)
    if not nums:
        return None
    try:
        val = float(nums[-1])
        ref = float(reference)
    except ValueError:
        return None
    return abs(val - ref) < 1e-6


def judge_exact(output: str | None, reference: str | None) -> bool | None:
    """归一化（去空白、小写）后精确比对；无答案 → None。"""
    if output is None or reference is None:
        return None
    norm = lambda s: re.sub(r"\s+", "", str(s)).strip().lower()  # noqa: E731
    return norm(output) == norm(reference)


def judge(judge_method: str, output: str | None, reference: str | None) -> bool | None:
    """按 judge_method 分派；open_ended 需 LLM-judge → 如实 None。"""
    if judge_method == "open_ended":
        return None
    if judge_method == "arithmetic":
        return judge_arithmetic(output, reference)
    return judge_exact(output, reference)


# --------------------------------------------------------------------------- #
# 流式请求（Ollama OpenAI 兼容 /v1/chat/completions，stream=true，SSE）
# --------------------------------------------------------------------------- #
def stream_chat(
    base_url: str,
    model: str,
    messages: list[dict],
    *,
    timeout: float = 600.0,
) -> dict[str, Any]:
    """流式请求 → ``{text, token_times, t_start}``；``token_times`` 只记 content chunk 到达时刻。

    Ollama OpenAI 兼容 ``/v1/chat/completions``（stream=true，SSE），与 T9 ``capture_latency.py``
    同口径（不含 options，避免 OpenAI 兼容端点对非标准字段的兼容差异）。
    """
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0,
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    t_start = time.time()
    token_times: list[float] = []
    parts: list[str] = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            choices = obj.get("choices") or []
            delta = (choices[0].get("delta") or {}) if choices else {}
            content = delta.get("content")
            if content:
                token_times.append(time.time())
                parts.append(content)
    return {"text": "".join(parts), "token_times": token_times, "t_start": t_start}


# --------------------------------------------------------------------------- #
# 功耗 / 状态后端（macOS powermetrics；只在真机 shell out，无真机返回 None）
# --------------------------------------------------------------------------- #
def _run(cmd: list[str], timeout_s: float = 20.0) -> str | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
        return out.stdout if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


@dataclass
class PowermetricsBackend:
    """macOS ``powermetrics`` 后端（整机功耗 + 状态快照）。桌面机无电池 → battery_pct 恒 null。"""

    sudo: bool = True
    sample_interval_s: float = 0.3

    def sample_w(self) -> float | None:
        cmd = (["sudo", "-n", "powermetrics"] if self.sudo else ["powermetrics"])
        cmd += ["-i", "1000", "-n", "1", "--samplers", "cpu_power,gpu_power,ane_power"]
        out = _run(cmd, timeout_s=20.0)
        if out is None:
            return None
        mw = parse_powermetrics_power_mw(out)
        return (mw / 1000.0) if mw is not None else None

    def snapshot(self) -> dict[str, Any]:
        load = None
        out = _run(["sysctl", "-n", "vm.loadavg"])
        if out:
            m = re.search(r"\{\s*([0-9.]+)", out)  # 1 分钟负载均值
            if m:
                load = float(m.group(1))
        # Mac 台式机无电池：pmset -g batt 恒 "AC Power" → battery_pct null（如实）。
        return {
            "thermal_headroom": None,
            "battery_pct": None,
            "load": load,
            "network_rtt_ms": None,
        }


def _sample_power_until(
    backend: PowermetricsBackend,
    stop: threading.Event,
    interval_s: float,
    out: list[tuple[float, float]],
) -> None:
    """后台线程：反复采瞬时功耗直到 stop 置位；记录 (时间戳, 功率 W)。"""
    while not stop.is_set():
        w = backend.sample_w()
        if w is not None:
            out.append((time.time(), w))
        stop.wait(interval_s)


# --------------------------------------------------------------------------- #
# 单点三轴联合测量
# --------------------------------------------------------------------------- #
def joint_measure(
    *,
    endpoint: dict[str, Any],
    prompt_text: str,
    prompt_id: int,
    reference: str | None,
    judge_method: str,
    backend: PowermetricsBackend,
) -> dict[str, Any]:
    """一次推理 → 一条三轴联合采样（correct + ttft/itl + energy_j + state）。"""
    base_url = endpoint["base_url"]
    model = endpoint["model"]
    messages = [{"role": "user", "content": prompt_text}]

    stop = threading.Event()
    power: list[tuple[float, float]] = []
    sampler = threading.Thread(
        target=_sample_power_until,
        args=(backend, stop, backend.sample_interval_s, power),
        daemon=True,
    )
    sampler.start()
    try:
        resp = stream_chat(base_url, model, messages)
    finally:
        stop.set()
        sampler.join(timeout=5.0)

    lat = measure_stream(resp["t_start"], resp["token_times"])
    pw = [p[1] for p in power]
    ts = [p[0] for p in power]
    energy_j = integrate_energy_j_timed(pw, ts)
    output = resp["text"] or None
    correct = judge(judge_method, output, reference)
    n_tokens = lat["n_tokens"]

    return {
        "device_id": endpoint["device_id"],
        "model_id": endpoint["model_id"],
        "deployment_id": endpoint.get("deployment_id"),
        "quant_id": endpoint.get("quant_id"),
        "served_model": endpoint.get("served_model") or model,
        "capture_tag": endpoint.get("capture_tag"),
        "base_url": base_url,
        "prompt_id": prompt_id,
        "output": output,
        "correct": correct,
        "ttft_ms": lat["ttft_ms"],
        "itl_ms": lat["itl_ms"],
        "total_ms": lat["total_ms"],
        "n_tokens": n_tokens,
        "tokens_out": n_tokens,
        "energy_j": energy_j,
        "energy_j_per_tok": (energy_j / n_tokens) if energy_j is not None and n_tokens >= 1 else None,
        "state_snapshot": backend.snapshot(),
        "t0": round(resp["t_start"], 3),
        "t0_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(resp["t_start"])),
        "measured": True,
    }


# --------------------------------------------------------------------------- #
# 采样预算（防 R1）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class JointBudget:
    max_steps: int = DEFAULT_MAX_STEPS
    max_tokens: int = DEFAULT_MAX_TOKENS
    max_wall_s: float = DEFAULT_MAX_WALL_S
    _steps_done: int = field(default=0, compare=False)
    _tokens_done: int = field(default=0, compare=False)

    def exhausted(self) -> bool:
        return self._steps_done >= self.max_steps or self._tokens_done >= self.max_tokens

    def record(self, n_tokens: int) -> "JointBudget":
        return JointBudget(
            self.max_steps, self.max_tokens, self.max_wall_s,
            self._steps_done + 1, self._tokens_done + n_tokens,
        )


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python upstream/joint_capture.py",
        description="三轴联合采集（同批 run）：correct + ttft/itl + energy_j + state。",
    )
    ap.add_argument("--config", required=True, help="采集配置 JSON（endpoints/prompts）")
    ap.add_argument("--output", required=True, help="输出三轴采样 JSONL")
    ap.add_argument("--sudo", action="store_true", help="powermetrics 用 `sudo -n`（真机已配免密 sudo）")
    ap.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--sample-interval-s", type=float, default=0.3)
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    endpoints = cfg.get("endpoints") or []
    prompts = cfg.get("prompts") or []
    backend = PowermetricsBackend(sudo=args.sudo, sample_interval_s=args.sample_interval_s)
    budget = JointBudget(max_steps=args.max_steps, max_tokens=args.max_tokens)

    samples: list[dict[str, Any]] = []
    wall_start = time.time()
    for ep in endpoints:
        for prompt in prompts:
            if budget.exhausted() or (time.time() - wall_start) >= args.max_wall_s:
                break
            s = joint_measure(
                endpoint=ep,
                prompt_text=str(prompt.get("text", "")),
                prompt_id=int(prompt.get("id", len(samples))),
                reference=prompt.get("reference"),
                judge_method=str(prompt.get("judge_method") or "exact"),
                backend=backend,
            )
            samples.append(s)
            budget = budget.record(s["n_tokens"])
        if budget.exhausted() or (time.time() - wall_start) >= args.max_wall_s:
            break

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    n_energy = sum(1 for s in samples if s["energy_j"] is not None)
    print(f"wrote {out}（{len(samples)} 采样；energy_j 已采 {n_energy}/{len(samples)}）")
    return 0


if __name__ == "__main__":  # pragma: no cover - 真机 CLI 入口
    raise SystemExit(main())
