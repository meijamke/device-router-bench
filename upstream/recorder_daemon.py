#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PAIR recorder daemon（优化版）：持久 offset 增量读 nvpair.jsonl，毫秒级返回 job 列表。

不再每次 spawn `tail` 子进程；只在"启动"和"有新行时"读文件，其余查询直接回缓存。
"""
import json
import os
import socket
import threading

NVPAIR = "/Users/jiuwen/Library/Application Support/Nvidia Corporation/Personal AI Router/logs/nvpair.jsonl"
PORT = 18700
MAX_CACHE = 3000

_lock = threading.Lock()
_cache = {}          # id -> workloadInfo
_order = []          # 插入顺序（用于淘汰）
_offset = 0


def _parse_line(line: bytes):
    try:
        o = json.loads(line)
    except ValueError:
        return None
    d = o.get("data")
    wi = d.get("workloadInfo") if isinstance(d, dict) else None
    if wi and wi.get("id"):
        return wi
    return None


def _read_last_lines(f, n):
    """从文件末尾向前读最多 n 行（tail 等价）。"""
    f.seek(0, 2)
    size = f.tell()
    pos = max(0, size - n * 512)   # 估算：每行 ~512 字节，覆盖 n 行足够
    f.seek(pos)
    lines = f.read().splitlines()
    return lines[-n:] if len(lines) > n else lines


def _init():
    global _offset
    if not os.path.exists(NVPAIR):
        _offset = 0
        return
    with open(NVPAIR, "rb") as f:
        for line in _read_last_lines(f, 800):
            wi = _parse_line(line)
            if wi:
                _cache[wi["id"]] = wi
                _order.append(wi["id"])
        _offset = os.path.getsize(NVPAIR)


def _refresh():
    global _offset
    if not os.path.exists(NVPAIR):
        return
    try:
        size = os.path.getsize(NVPAIR)
    except OSError:
        return
    if size < _offset:          # 文件被轮转/截断
        _cache.clear()
        _order.clear()
        _offset = 0
    if size == _offset:
        return
    with open(NVPAIR, "rb") as f:
        f.seek(_offset)
        chunk = f.read(size - _offset)
    _offset = size
    for line in chunk.splitlines():
        wi = _parse_line(line)
        if wi:
            wid = wi["id"]
            if wid not in _cache:
                _order.append(wid)
            _cache[wid] = wi
            # 淘汰最旧（滑窗）
            while len(_order) > MAX_CACHE:
                old = _order.pop(0)
                _cache.pop(old, None)


def latest_jobs():
    with _lock:
        _refresh()
        return list(_cache.values())


def handle(conn):
    try:
        with conn.makefile("rb") as f:
            line = f.readline()
            req = json.loads(line) if line else {}
        if req.get("op") == "jobs":
            jobs = latest_jobs()
            resp = {"jobs": jobs}
        else:
            resp = {"error": "unknown op"}
        conn.sendall(json.dumps(resp).encode() + b"\n")
    except Exception as e:
        try:
            conn.sendall(json.dumps({"error": str(e)}).encode() + b"\n")
        except OSError:
            pass
    finally:
        conn.close()


def main():
    _init()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", PORT))
    srv.listen(16)
    print("recorder daemon (optimized) listening on 127.0.0.1:%d, cache=%d" % (PORT, len(_cache)), flush=True)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=handle, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()