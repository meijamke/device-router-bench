#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A/B/C/D 正式测试：顺序匹配（不串行）+ eligible 节点控制 + 全部经 PAIR 11434。"""
import json
import pathlib
import shutil
import subprocess
import sys
import time
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # 用 upstream/ 本地副本（不 import Async-test 原脚本）
from sandbox_agent import run_case_dag, SANDBOX_ROOT
from prepare_engines import ssh, ensure_engine, warmup_verify

CASES = "D:/PAIR测试全量说明/Async-test/cases20.txt"
VENV = "D:/Async-RBench/.venv/Scripts/python.exe"
NODE_META = [("jiuwen", "192.168.x.x", "jiuwen", "REDACTED"),
             ("synco", "192.168.x.x", "synco", "REDACTED"),
             ("admin", "192.168.x.x", "admin", "REDACTED")]


def _ssh(name):
    for n, ip, user, pwd in NODE_META:
        if n == name:
            return ssh(ip, user, pwd)
    raise ValueError(name)


def _ensure_broker(c, name):
    """确保节点的 pair_control broker 在跑（engine:stop 需要 control.sock）。"""
    if name in ("jiuwen", "synco"):
        ok = c.exec_command("ls ~/pair-test/control.sock 2>/dev/null | wc -l")[1].read().decode().strip()
        if ok != "1":
            c.exec_command("pgrep -f 'pair_control.py --serve' >/dev/null || "
                           "nohup python3 ~/pair-test/pair_control.py --serve "
                           "'/Applications/NVIDIA PAIR.app/Contents/Resources/cli-bin' >/tmp/pc.log 2>&1 &")
            import time as _t
            _t.sleep(3)


def stop_engine(name):
    c = _ssh(name)
    if name in ("jiuwen", "synco"):
        # 用 engine:stop RPC（pkill 会让 engine-manager 误判崩溃重启 → 502）
        _ensure_broker(c, name)
        _, o, _ = c.exec_command("python3 ~/pair-test/pair_control.py --call engine:stop "
                                 "--params '{\"engine\":\"ollama\"}' 2>&1 | head -c 200", timeout=90)
        print("[%s] engine:stop -> %s" % (name, o.read().decode().strip()[:90]), flush=True)
    else:
        c.exec_command("pkill -f 'Ollama.app/Contents/Resources/ollama serve'; sleep 3")
        left = c.exec_command("pgrep -f 'Ollama.app/Contents/Resources/ollama serve' | wc -l")[1].read().decode().strip()
        print("[%s] pkill 后残留进程 %s" % (name, left), flush=True)
    c.close()


def set_eligible(keep):
    """keep = set(node names)。keep 内起引擎+预热，其余停掉。"""
    for n, *_ in NODE_META:
        if n in keep:
            c = _ssh(n)
            ensure_engine(c, n)
            warmup_verify(c)
            c.close()
            print("[%s] eligible（引擎 up + 模型驻留）" % n, flush=True)
        else:
            stop_engine(n)


def run_p1p2(group):
    print("==== P1/P2 组 %s（经 PAIR 11434）====" % group, flush=True)
    subprocess.run([
        VENV, "D:/PAIR测试全量说明/07_数据集替换方案/scripts/run_p1p2.py",
        "--bank", "D:/PAIR测试全量说明/07_数据集替换方案/out/p1p2_150/query_bank.json",
        "--group", group, "--base-url", "http://127.0.0.1:11434/v1",
        "--out", "D:/PAIR测试全量说明/Async-test/p1p2-%s-v3.jsonl" % group,
    ], check=True)


def run_h(group, out_dir):
    print("==== H 组 %s（20 case，顺序匹配 sandbox agent）====" % group, flush=True)
    cases = [l.strip() for l in open(CASES, encoding="utf-8") if l.strip()]
    results = []
    for i, cid in enumerate(cases, 1):
        shutil.rmtree(SANDBOX_ROOT / cid, ignore_errors=True)
        t0 = time.time()
        try:
            r = run_case_dag(cid)
            dt = time.time() - t0
            nodes = Counter(x["node"] for x in r["device_log"] if x.get("node"))
            results.append({"case": cid, "wall": round(dt, 1), "device_log": r["device_log"]})
            print("[H-%s %d/%d] %-40s wall=%.1fs 设备=%s" %
                  (group, i, len(cases), cid[:40], dt, dict(nodes)), flush=True)
        except Exception as e:
            results.append({"case": cid, "wall": round(time.time() - t0, 1), "error": str(e)[:200]})
            print("[H-%s %d/%d] %s ERROR %s" % (group, i, len(cases), cid, str(e)[:100]), flush=True)
        json.dump(results, open(out_dir / ("h-%s-results.json" % group), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    return results


def main():
    out_dir = pathlib.Path("D:/PAIR测试全量说明/Async-test/ABCD")
    out_dir.mkdir(parents=True, exist_ok=True)
    # A（只 jiuwen）
    set_eligible({"jiuwen"})
    run_p1p2("A")
    run_h("A", out_dir)
    # B（只 admin）
    set_eligible({"admin"})
    run_p1p2("B")
    run_h("B", out_dir)
    # C（jiuwen + synco）
    set_eligible({"jiuwen", "synco"})
    run_p1p2("C")
    run_h("C", out_dir)
    # D（三机）
    set_eligible({"jiuwen", "synco", "admin"})
    run_p1p2("D")
    run_h("D", out_dir)
    print("==== A/B/C/D 全部完成 ====", flush=True)


if __name__ == "__main__":
    main()