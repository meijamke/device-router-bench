#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T9 真机延迟采集脚本（upstream 采集端，允许出现真实设备名/IP/模型名）。

对每个 (device_id, model_id, deployment_id) 端点，向真实推理引擎（默认 Ollama
OpenAI 兼容 ``/v1/chat/completions``，``stream=true``）发探针 prompt，流式读取逐
token 到达时刻，测出：

- ``ttft_ms``  首 token 时延（提交 → 第一个内容 token，含排队+prefill+网络）；
- ``itl_ms``   token 间平均时延（本步平均 ITL，单 token 时为 null）；
- ``total_ms`` 端到端总时延（提交 → 最后一个 token）；
- ``n_tokens`` 输出 token 数（按内容 chunk 计）；
- ``state_snapshot`` 在线状态快照（热降频余量/电量/负载/网络 RTT，延迟修正项）。

口径对齐：``docs/三轴对比-质量成本延迟.md`` §3 三分口径 + ``docs/延迟能耗静态谱-口径说明.md``
Eq.1 ``latency = TTFT + (N−1)·ITL``；本脚本只采实测，标称回填由根目录
``latency_backfill.py`` 做（本脚本不写 device_bank / device_model_table）。

**采样预算有上限（防 R1 采集成本失控）**：``--max-samples-per-endpoint`` 与
``--max-total-samples`` 两个硬上限，脚本在任何情况下都不会超过。默认值较小
（每端点 20、总 100），真机采时按需显式调大。

**state 快照探针**：默认全为 null（未采集）。真机上在配置里给 ``state_probes``
挂探针命令（``subprocess`` 执行、取 stdout 第一个数值，失败/未配置 → null，不编造）：

- ``thermal_headroom``：如读 ``/sys/class/thermal/thermal_zone0/temp`` 减降频阈值；
- ``battery_pct``：如读 ``/sys/class/power_supply/BAT*/capacity``；
- ``load``：如读 ``/proc/loadavg`` 或 GPU 利用率；
- ``network_rtt_ms``：如 ``ping`` 到路由网关。

没有真机/引擎时本脚本无法产出真实数值：不要用本脚本编造数字；如实保持 null 并由
``latency_backfill.py`` 的占位校验拒绝回填。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterable

# 采样预算硬上限（防 R1 失控）；真机采时用 CLI 显式调大，脚本不会静默超限。
DEFAULT_MAX_PER_ENDPOINT = 20
DEFAULT_MAX_TOTAL = 100


# ---------------------------------------------------------------------------
# 纯函数：从 token 到达时刻算 ttft/itl/total（可离线单测，无需真机）
# ---------------------------------------------------------------------------

def measure_stream(t_start: float, token_times: Iterable[float]) -> dict[str, Any]:
    """首/各 token 到达时刻 → ``{ttft_ms, itl_ms, total_ms, n_tokens}``（单位 ms）。

    ``token_times`` = 每个内容 token 的到达时刻（秒，单调）。``t_start`` = 提交时刻。
    - ``ttft_ms`` = 首个 token 到达 − 提交（含排队 + prefill + 网络）；
    - ``itl_ms``  = 相邻 token 间隔的均值（单 token 时无间隔 → null）；
    - ``total_ms``= 末 token 到达 − 提交。
    空流（无 token）→ 三值均 null、``n_tokens=0``（不编造）。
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


# ---------------------------------------------------------------------------
# 流式请求（Ollama OpenAI 兼容 /v1/chat/completions，stream=true，SSE）
# ---------------------------------------------------------------------------

def stream_chat(
    base_url: str,
    model: str,
    messages: list[dict],
    *,
    timeout: float = 600.0,
) -> dict[str, Any]:
    """流式请求 → ``{text, token_times, t_start}``；``token_times`` 只记内容 chunk 到达时刻。"""
    payload = {"model": model, "messages": messages, "stream": True, "temperature": 0}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base_url, data=body, headers={"Content-Type": "application/json"}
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


# ---------------------------------------------------------------------------
# state 快照探针（默认 null，未采集；真机挂 subprocess 探针）
# ---------------------------------------------------------------------------

def default_state_snapshot() -> dict[str, Any]:
    """全 null 快照 = 未采集（如实标注，不编造）。"""
    return {"thermal_headroom": None, "battery_pct": None, "load": None, "network_rtt_ms": None}


def run_float_probe(cmd: list[str], timeout: float = 10.0) -> float | None:
    """执行一条探针命令，取 stdout 第一个数值；失败/非数值 → None（不编造）。"""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    if out.returncode != 0:
        return None
    m = re.search(r"[-+]?\d*\.?\d+", (out.stdout or "").strip())
    return float(m.group(0)) if m else None


def probe_state(state_probes: dict[str, Any] | None) -> dict[str, Any]:
    """按配置的探针命令采 state 快照；未配置/失败字段保持 null。"""
    snapshot = default_state_snapshot()
    if not isinstance(state_probes, dict):
        return snapshot
    for field in snapshot:
        cmd = state_probes.get(field)
        if isinstance(cmd, str):
            cmd = cmd.split()
        if isinstance(cmd, list) and cmd:
            snapshot[field] = run_float_probe([str(c) for c in cmd])
    return snapshot


# ---------------------------------------------------------------------------
# 单端点采样（含预算）
# ---------------------------------------------------------------------------

def measure_one(cfg: dict[str, Any], prompt: str, prompt_id: int) -> dict[str, Any]:
    """一个探针 prompt → 一条延迟采样记录（带 state 快照）。"""
    messages = [{"role": "user", "content": prompt}]
    resp = stream_chat(cfg["base_url"], cfg["model"], messages)
    lat = measure_stream(resp["t_start"], resp["token_times"])
    return {
        "device_id": cfg["device_id"],
        "model_id": cfg["model_id"],
        "deployment_id": cfg.get("deployment_id"),
        "quant_id": cfg.get("quant_id"),
        "prompt_id": prompt_id,
        "ttft_ms": lat["ttft_ms"],
        "itl_ms": lat["itl_ms"],
        "total_ms": lat["total_ms"],
        "n_tokens": lat["n_tokens"],
        "t0": round(resp["t_start"], 3),
        "state_snapshot": probe_state(cfg.get("state_probes")),
        "measured": True,
    }


def sample_endpoint(
    cfg: dict[str, Any],
    prompts: list[str],
    max_per_endpoint: int,
    remaining_budget: int,
) -> list[dict[str, Any]]:
    """采样一个端点，严格不超过 ``max_per_endpoint`` 与全局剩余预算。"""
    n = max(0, min(len(prompts), max_per_endpoint, remaining_budget))
    return [measure_one(cfg, prompts[i], i) for i in range(n)]


def run_capture(
    config: dict[str, Any],
    max_per_endpoint: int,
    max_total: int,
) -> list[dict[str, Any]]:
    """按配置采样全部端点；总预算硬上限，超限即停。"""
    prompts = [str(p) for p in (config.get("prompts") or [])]
    endpoints = config.get("endpoints") or []
    samples: list[dict[str, Any]] = []
    remaining = max_total
    for ep in endpoints:
        if remaining <= 0:
            break
        batch = sample_endpoint(ep, prompts, max_per_endpoint, remaining)
        samples.extend(batch)
        remaining -= len(batch)
    return samples


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python upstream/capture_latency.py",
        description="T9 真机延迟采集：流式测 ttft/itl/total + state 快照（预算有上限）。",
    )
    ap.add_argument("--config", required=True, help="采集配置 JSON（endpoints/prompts/state_probes）")
    ap.add_argument("--output", required=True, help="输出延迟采样 JSONL")
    ap.add_argument(
        "--max-samples-per-endpoint",
        type=int,
        default=DEFAULT_MAX_PER_ENDPOINT,
        help=f"每端点采样上限（默认 {DEFAULT_MAX_PER_ENDPOINT}）",
    )
    ap.add_argument(
        "--max-total-samples",
        type=int,
        default=DEFAULT_MAX_TOTAL,
        help=f"全局采样总上限（默认 {DEFAULT_MAX_TOTAL}）",
    )
    args = ap.parse_args()

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    samples = run_capture(config, args.max_samples_per_endpoint, args.max_total_samples)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(f"wrote {out}（{len(samples)} 采样，预算 每端点≤{args.max_samples_per_endpoint} 总≤{args.max_total_samples}）")
    return 0


if __name__ == "__main__":  # pragma: no cover - 真机 CLI 入口
    raise SystemExit(main())
