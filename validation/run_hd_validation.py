#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H D 一次验证跑：探测 3 台设备是否空闲 → prepare → 跑 H D（三机，20 case）→ 存结果。

只读 Async-ABCD 的脚本（import 执行，不改其内容）；结果存本目录，不覆盖历史 h-D-results.json。
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

sys.path.insert(0, "D:/PAIR测试全量说明/Async-ABCD")

from prepare_engines import ssh  # noqa: E402
from run_abcd import set_eligible, run_h  # noqa: E402

VENV = "D:/Async-RBench/.venv/Scripts/python.exe"
OUT = pathlib.Path("D:/PAIR测试全量说明/DeviceRouterBench/validation")
NODES = [("jiuwen", "192.168.3.5", "jiuwen", "123456"),
         ("synco", "192.168.3.13", "synco", "Huawei@123"),
         ("admin", "192.168.3.7", "admin", "123456")]


def probe_idle() -> dict[str, str]:
    """探测每台的负载 + 进程数，判断是否空闲。"""
    info: dict[str, str] = {}
    for name, ip, user, pwd in NODES:
        try:
            c = ssh(ip, user, pwd)
            _, o, _ = c.exec_command("uptime; echo 'procs='$(ps -e | wc -l)", timeout=20)
            info[name] = o.read().decode("utf-8", "replace").strip()
            c.close()
        except Exception as e:  # noqa: BLE001
            info[name] = "ERROR: %s" % e
    return info


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    print("=== 1) 探测设备状态 ===", flush=True)
    idle = probe_idle()
    for name, s in idle.items():
        print("[%s] %s" % (name, s), flush=True)
    idle_json = OUT / "idle_probe.json"
    idle_json.write_text(
        "\n".join("%s\t%s" % (k, v) for k, v in idle.items()),
        encoding="utf-8",
    )

    print("=== 2) prepare（引擎启动 + 预热） ===", flush=True)
    subprocess.run([VENV, "D:/PAIR测试全量说明/Async-ABCD/prepare_engines.py"], check=True)

    print("=== 3) 跑 H D 一次（三机 eligible，顺序匹配） ===", flush=True)
    set_eligible({"jiuwen", "synco", "admin"})
    run_h("D", OUT)

    print("=== 完成：结果在 %s ===" % (OUT / "h-D-results.json"), flush=True)


if __name__ == "__main__":
    main()