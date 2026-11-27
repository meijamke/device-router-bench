#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AsyncRBenchRecorder：串行化 admission + jiuwen 常驻 daemon 的 Job 增量，100% 精确采 scheduledOn。

依赖：jiuwen 上运行 recorder_daemon.py（127.0.0.1:18700），Windows 侧 SSH 隧道 18700→jiuwen:18700。
"""
import http.client
import json
import socket
import threading
import time
from urllib.parse import urlparse

PAIR_UUID = {"2e80a881-7945-4d87-817c-0a789192d9d2": "jiuwen",
             "63988b33-21c7-4882-ba4c-ef0ee6b4bf02": "synco",
             "f9ba94bb-00a7-4c63-a025-4719eb452674": "admin"}
JIUWEN = "2e80a881-7945-4d87-817c-0a789192d9d2"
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


def jobkey(j):
    return (j.get("originatedFrom"), j.get("engine"), j.get("runId"), j.get("id"))


class AsyncRBenchRecorder:
    def __init__(self, api_url, model):
        self.u = urlparse(api_url)
        self.model = model
        self.admission = threading.Lock()

    def chat(self, messages, max_tokens, no_think, role="", meta=None, trace_fp=None):
        payload = {"model": self.model, "messages": messages, "temperature": 0,
                   "max_tokens": max_tokens, "stream": False}
        if no_think:
            payload["reasoning_effort"] = "none"
        body = json.dumps(payload).encode()
        t0 = time.time()

        with self.admission:                        # 串行化提交阶段
            known = {jobkey(j) for j in daemon_jobs()}
            conn = http.client.HTTPConnection(self.u.hostname, self.u.port or 80, timeout=600)
            conn.request("POST", self.u.path, body, {"Content-Type": "application/json"})
            new_job = None
            for _ in range(120):                    # 50ms × 120 = 最多6秒
                time.sleep(0.05)
                added = [j for j in daemon_jobs()
                         if jobkey(j) not in known
                         and j.get("originatedFrom") == JIUWEN
                         and j.get("engine") == "ollama"
                         and j.get("model") == self.model]
                if len(added) == 1:
                    new_job = added[0]
                    break
                if len(added) > 1:
                    break

        resp = conn.getresponse()                   # 响应等待在锁外（并行执行）
        data = json.loads(resp.read().decode())
        dt = time.time() - t0

        node = PAIR_UUID.get(new_job["scheduledOn"]) if new_job else None
        msg = (data.get("choices") or [{}])[0].get("message", {})
        content = (msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        if trace_fp is not None and meta is not None:
            trace_fp.write(json.dumps({
                "t": round(t0, 1), "seconds": round(dt, 2), "meta": meta,
                "content": content, "node": node, "usage": usage,
                "finish_reason": (data.get("choices") or [{}])[0].get("finish_reason"),
            }, ensure_ascii=False) + "\n")
            trace_fp.flush()
        return {"content": content, "seconds": round(dt, 2), "usage": usage,
                "t": round(t0, 1), "node": node}