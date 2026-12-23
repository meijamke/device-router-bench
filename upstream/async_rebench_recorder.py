#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jiuwen 常驻 recorder daemon 的 job 查询 + PAIR_UUID 映射（顺序匹配采集用）。

依赖：jiuwen 上运行 recorder_daemon.py（127.0.0.1:18700），Windows 侧 SSH 隧道 18700→jiuwen:18700。
旧 admission 串行 recorder（AsyncRBenchRecorder）已删除（2026-12-23）；采集统一走 sandbox_agent 的顺序匹配。
"""
import json
import socket

PAIR_UUID = {"2e80a881-7945-4d87-817c-0a789192d9d2": "jiuwen",
             "63988b33-21c7-4882-ba4c-ef0ee6b4bf02": "synco",
             "f9ba94bb-00a7-4c63-a025-4719eb452674": "admin"}
DAEMON = ("127.0.0.1", 18700)


def daemon_jobs():
    s = socket.socket()
    s.settimeout(15)
    s.connect(DAEMON)
    s.sendall(json.dumps({"op": "jobs"}).encode() + b"\n")
    with s.makefile("rb") as f:
        r = json.loads(f.readline())
    s.close()
    return r.get("jobs", [])
