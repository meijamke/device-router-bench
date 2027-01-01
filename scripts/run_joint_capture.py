#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三轴联合重测编排（issue #76）：SSH 到真机跑 ``upstream/joint_capture.py`` 并本地回填。

这是「真机采集期组件」（采集脚本，允许出现真实设备名/IP/模型名，红线见 ARCHITECTURE.md §9）。

流程：
1. 读本地 secrets（``--secrets``，**不提交、不打印密码**），逐台 SSH 探测 ``/api/tags`` 拿可达模型；
2. 按 ``device_model_map``（设备 → 抽象 id/量化档）把可达模型映射成 endpoints 配置；
3. SFTP 上传 ``upstream/joint_capture.py`` + 配置，在真机上 ``python3`` 跑三轴联合采集；
4. 拉回采样 JSONL，本地 ``joint_backfill.py`` 过 schema 回填 device_bank + device_model_table。

**窗口纪律**：默认只在真机窗口（周五/六/日 20:00–次日 08:00 Asia/Shanghai）内执行，
``--force`` 可显式跳过（用于非真机环境结构验证，不得用于窗口外真机采集）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
from datetime import datetime, time
from zoneinfo import ZoneInfo

BASE = pathlib.Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

TZ = ZoneInfo("Asia/Shanghai")

# 设备 → (ollama 端口, 抽象 (device_id, model_id, deployment_id, quant_id))。真实设备名/IP 只在采集端。
# qwen3.6:35b-a3b-q4_K_M 是 config m0 的真实部署（models.json m0.name），非 local_unconfigured。
DEVICE_MODEL_MAP = {
    "jiuwen": {
        "port": 11435,
        "targets": [
            {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km", "quant_id": "q4_K_M",
             "model": "qwen3.6:35b-a3b-q4_K_M"},
        ],
    },
    "synco": {
        "port": 11440,
        "targets": [
            # 小模型（m1/m2）若部署在 synco 上则覆盖；本窗口据 /api/tags 动态发现，未发现则跳过。
            {"device_id": "d3", "model_id": "m1", "deployment_id": "default", "quant_id": None,
             "model": "qwen3:0.6b", "capture_tag": "local_unconfigured"},
            {"device_id": "d4", "model_id": "m2", "deployment_id": "default", "quant_id": None,
             "model": "qwen3:1.7b", "capture_tag": "local_unconfigured"},
        ],
    },
}


def window_open(now: datetime | None = None) -> bool:
    """真机窗口：20:00–次日 08:00 Asia/Shanghai（跨午夜）。"""
    now = now or datetime.now(TZ)
    t = now.time()
    return t >= time(20, 0) or t < time(8, 0)


def list_ollama_models(host: str, user: str, password: str, port: int) -> list[str]:
    """SSH 到设备 curl ``/api/tags`` → 已部署模型名列表（连接失败返回空）。"""
    import paramiko

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        c.connect(host, port=22, username=user, password=password, timeout=15,
                  look_for_keys=False, allow_agent=False)
    except Exception:
        return []
    _, out, _ = c.exec_command(f"curl -s --max-time 10 http://127.0.0.1:{port}/api/tags", timeout=20)
    text = out.read().decode("utf-8", "replace")
    c.close()
    try:
        tags = json.loads(text)
    except json.JSONDecodeError:
        return []
    return [m.get("name") for m in tags.get("models", []) if isinstance(m, dict) and m.get("name")]


def build_endpoints(device_name: str, available: list[str]) -> list[dict]:
    """把 DEVICE_MODEL_MAP 的抽象目标过滤为「该设备实际可达模型」的 endpoints 配置。"""
    cfg = DEVICE_MODEL_MAP[device_name]
    eps = []
    for t in cfg["targets"]:
        if t["model"] not in available:
            continue
        ep = {
            "device_id": t["device_id"],
            "model_id": t["model_id"],
            "deployment_id": t["deployment_id"],
            "quant_id": t["quant_id"],
            "served_model": t["model"],
            "capture_tag": t.get("capture_tag"),
            "base_url": f"http://127.0.0.1:{cfg['port']}",
            "model": t["model"],
        }
        eps.append(ep)
    return eps


def _read_secrets(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def run_on_device(host: str, user: str, password: str, remote_script: bytes,
                  config: dict, remote_dir: str = "/tmp/joint_capture") -> str | None:
    """上传脚本+配置、远程执行、拉回采样（JSONL 文本）；失败返回 None。"""
    import paramiko

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, port=22, username=user, password=password, timeout=15,
              look_for_keys=False, allow_agent=False)
    sftp = c.open_sftp()
    try:
        sftp.mkdir(remote_dir)
    except OSError:
        pass
    sftp.putfo(__import__("io").BytesIO(remote_script), f"{remote_dir}/joint_capture.py")
    sftp.putfo(__import__("io").BytesIO(json.dumps(config).encode()), f"{remote_dir}/config.json")

    cmd = (f"cd {remote_dir} && python3 joint_capture.py --config config.json "
           f"--output samples.jsonl --sudo")
    _, out, err = c.exec_command(cmd, timeout=3600)
    out.read()
    err_text = err.read().decode("utf-8", "replace")
    try:
        with sftp.open(f"{remote_dir}/samples.jsonl", "r") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        text = None
    sftp.close()
    c.close()
    return text


def main() -> int:
    ap = argparse.ArgumentParser(prog="python scripts/run_joint_capture.py")
    ap.add_argument("--secrets", required=True, help="device_credentials.json 路径（不提交）")
    ap.add_argument("--prompts", default=str(BASE / "scripts" / "joint_prompts.jsonl"),
                    help="探针 prompt JSONL（{id,text,reference?,judge_method?}）")
    ap.add_argument("--out-dir", default=str(BASE / "results"))
    ap.add_argument("--force", action="store_true", help="跳过窗口检查（仅限非真机结构验证）")
    args = ap.parse_args()

    if not window_open() and not args.force:
        print("当前不在真机窗口（20:00–08:00 Asia/Shanghai）内；拒绝窗口外真机采集。"
              "非真机结构验证可加 --force。")
        return 2

    secrets = _read_secrets(pathlib.Path(args.secrets))
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    script = (BASE / "upstream" / "joint_capture.py").read_bytes()

    for device_name in ("jiuwen", "synco"):
        d = secrets.get(device_name)
        if not d:
            print(f"[{device_name}] secrets 缺失，跳过")
            continue
        available = list_ollama_models(d["host"], d["user"], d["password"],
                                       DEVICE_MODEL_MAP[device_name]["port"])
        print(f"[{device_name}] 可达模型: {available}")
        eps = build_endpoints(device_name, available)
        if not eps:
            print(f"[{device_name}] 无可采端点（模型未部署），跳过")
            continue
        config = {"endpoints": eps, "prompts": _load_prompts(pathlib.Path(args.prompts))}
        text = run_on_device(d["host"], d["user"], d["password"], script, config)
        if text is None:
            print(f"[{device_name}] 采集失败（无采样输出）")
            continue
        out = out_dir / f"joint_samples_{device_name}.jsonl"
        out.write_text(text, encoding="utf-8")
        print(f"[{device_name}] wrote {out}")

    # 本地回填（schema 校验 + device_bank 行 + device_model_table）
    samples = []
    for p in sorted(out_dir.glob("joint_samples_*.jsonl")):
        samples.extend(
            json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()
        )
    if samples:
        bank = out_dir / "joint_bank.jsonl"
        merged = out_dir / "joint_samples.jsonl"
        merged.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in samples),
                          encoding="utf-8")
        subprocess.run(
            [sys.executable, str(BASE / "joint_backfill.py"),
             "--samples", str(merged), "--output-bank", str(bank), "--update-table"],
            check=False,
        )
    return 0


def _load_prompts(path: pathlib.Path) -> list[dict]:
    prompts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            prompts.append(json.loads(line))
    return prompts


if __name__ == "__main__":  # pragma: no cover - 真机编排 CLI
    raise SystemExit(main())
