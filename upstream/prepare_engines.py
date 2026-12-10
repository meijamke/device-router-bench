#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对齐 Hermes prepare：启动组内引擎、预热模型、校验 /api/ps 驻留。"""
import paramiko
import json
import time

MODEL = "qwen3.6:35b-a3b-q4_K_M"
NODES = [("jiuwen", "192.168.x.x", "jiuwen", "REDACTED"),
         ("synco", "192.168.x.x", "synco", "REDACTED"),
         ("admin", "192.168.x.x", "admin", "REDACTED")]


def ssh(ip, user, pwd):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(ip, username=user, password=pwd, timeout=15, look_for_keys=False, allow_agent=False)
    return c


def run(c, cmd, t=180):
    _, o, _ = c.exec_command(cmd, timeout=t)
    return o.read().decode("utf-8", "replace")


def ensure_engine(c, name):
    """确保 11435 的 ollama serve 在运行；返回是否已 running。"""
    # jiuwen 用 engine:start RPC；其它用直接检查+手动启动
    if name == "jiuwen":
        r = run(c, "python3 ~/pair-test/pair_control.py --call engine:start --params '{\"engine\":\"ollama\"}' 2>&1 | head -c 300", 60)
        return "running" in r and "healthy" in r
    # admin/synco：检查 11435 监听；没有则手动启动
    out = run(c, "lsof -nP -iTCP:11435 -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $1}'")
    if "ollama" not in out:
        # admin 有标准 Ollama.app；synco 也尝试标准路径（若失败则 engine:start）
        run(c, 'OLLAMA_HOST="127.0.0.1:11435" OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 '
              'OLLAMA_KEEP_ALIVE=30m nohup "$HOME/Library/Application Support/Nvidia Corporation/Personal AI Router/engine-bin/ollama/Ollama.app/Contents/Resources/ollama" serve '
              '>/tmp/ollama-11435.log 2>&1 &')
        time.sleep(4)
    # 若仍没起来，synco 用 RPC
    out = run(c, "lsof -nP -iTCP:11435 -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $1}'")
    if "ollama" not in out and name == "synco":
        run(c, "python3 ~/pair-test/pair_control.py --call engine:start --params '{\"engine\":\"ollama\"}' 2>&1 | head -c 200", 60)
        time.sleep(4)
    out = run(c, "lsof -nP -iTCP:11435 -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $1}'")
    return "ollama" in out


def warmup_verify(c):
    """逐出旧模型 + 预热加载 + 校验 /api/ps 驻留。"""
    # 逐出
    run(c, "curl -s --max-time 30 http://127.0.0.1:11435/api/generate "
          "-d '{\"model\":%r,\"keep_alive\":0}' -o /dev/null 2>&1" % MODEL, 40)
    # 预热（加载模型，keep_alive=30m；用默认 context，不加 num_ctx）
    run(c, "curl -s --max-time 400 http://127.0.0.1:11435/api/chat "
          "-d '{\"model\":%r,\"messages\":[{\"role\":\"user\",\"content\":\"Reply READY only.\"}],"
          "\"stream\":false,\"keep_alive\":\"30m\",\"options\":{\"num_predict\":16}}' "
          "-o /dev/null 2>&1" % MODEL, 420)
    # 校验
    out = run(c, "curl -s --max-time 5 http://127.0.0.1:11435/api/ps 2>&1 | head -c 300")
    return MODEL in out


def main():
    for name, ip, user, pwd in NODES:
        print("=== prepare %s (%s) ===" % (name, ip), flush=True)
        c = ssh(ip, user, pwd)
        eng = ensure_engine(c, name)
        print("  引擎 running:", eng, flush=True)
        if eng:
            ok = warmup_verify(c)
            print("  模型驻留:", ok, flush=True)
        else:
            print("  FAIL: 引擎没起来", flush=True)
        c.close()


if __name__ == "__main__":
    main()