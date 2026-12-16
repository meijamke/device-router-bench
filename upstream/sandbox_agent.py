#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""沙盒 agent：多轮 LLM 循环 + 工具调用，文件操作严格限制在 D:\\async-rbench-sandbox\\<case>\\ 下。

设计要点：
  1) 文件类工具(read_file/write_file/list_dir)：路径归一化 + 拒绝盘符绝对路径 / ".." 越界；
  2) 命令工具(run_command)：cwd 固定为沙盒目录，并预检拒绝含盘符绝对路径的命令；
  3) 多轮循环：LLM -> (有 tool_calls 则执行工具并喂回结果) -> 再调 LLM，直到无 tool_calls 或达到 max_turns。

用法：python sandbox_agent.py <case_id> [workstream_id]
"""
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
import http.client
import threading
import time
from urllib.parse import urlparse

from async_rebench_recorder import daemon_jobs, jobkey, JIUWEN, PAIR_UUID

ADMISSION = threading.Lock()
DEVICE_LOG = []      # 每次 LLM 调用：{role, turn, node, seconds}
DEVICE_LOCK = threading.Lock()

SANDBOX_ROOT = Path("D:/async-rbench-sandbox")
CASES_ROOT = Path(__file__).resolve().parent.parent / "cases"   # 用例已归档进本仓 cases/
API_URL = "http://127.0.0.1:11434/v1/chat/completions"
MODEL = "qwen3.6:35b-a3b-q4_K_M"
MAX_TURNS = 40
DIRECT_NODE = None   # None=PAIR 模式(admission)；"synco"/"admin"=直连单设备
ORDER_MODE = False   # True=顺序匹配模式（不串行、perf_counter 记提交顺序）
ORDER_SEQ = 0
ORDER_LOCK = threading.Lock()


def set_direct(node: str):
    """切换到直连单设备模式（node="synco" 或 "admin"）。"""
    global API_URL, DIRECT_NODE, ORDER_MODE
    DIRECT_NODE = node
    ORDER_MODE = False
    API_URL = {"synco": "http://127.0.0.1:11839/v1/chat/completions",
               "admin": "http://127.0.0.1:11836/v1/chat/completions"}[node]


def set_pair_order():
    """切换到顺序匹配模式：经 PAIR、不串行、perf_counter 记顺序、跑完后按 createdAt 配对。"""
    global DIRECT_NODE, ORDER_MODE, API_URL
    DIRECT_NODE = None
    ORDER_MODE = True
    API_URL = "http://127.0.0.1:11434/v1/chat/completions"

SYSTEM_PROMPT = (
    "你是一个在沙盒环境中执行任务的 agent。工作目录在沙盒内。\n"
    "你可以用工具完成子任务。文件操作必须用工具（write_file/read_file/list_dir）或 run_command 命令。\n"
    "所有路径都是相对于沙盒根目录的相对路径，不要使用盘符或根路径。\n"
    "命令工具运行在 Windows cmd 下（用 dir/type/findstr 等命令）。\n"
    "每步先想清楚，再调用工具；拿到工具结果后，继续推理，直到给出最终结论（不再调用工具）。"
)

TOOLS = [
    {"type": "function", "function": {
        "name": "run_command",
        "description": "在沙盒目录内执行一条 shell 命令（Windows cmd），返回 stdout/stderr/exit_code。",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                       "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "在沙盒内写入一个文件（相对路径）。",
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                       "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "读取沙盒内的一个文件（相对路径），返回文本内容。",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "列出沙盒内某个目录（相对路径；'' 或 '.' 表示沙盒根）。",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
]


def sandbox_dir(case_id: str) -> Path:
    d = SANDBOX_ROOT / case_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_path(case_id: str, path: str) -> Path:
    """把任意路径安全收敛到沙盒内，拒绝越界。"""
    root = sandbox_dir(case_id).resolve()
    p = Path(str(path).strip() or ".")
    if p.is_absolute():
        parts = p.parts
        # strips drive + root (Windows: ('D:\\','a','b') -> ('a','b'))
        p = Path(*parts[1:]) if len(parts) > 1 else Path(".")
    resolved = (root / p).resolve()
    if resolved != root and not str(resolved).startswith(str(root) + "\\"):
        raise ValueError("沙盒越界被拒绝: %s" % path)
    return resolved


_DEL_RE = re.compile(r"\b(del|erase|rmdir|rd|rm)\b", re.I)
_PY_DANGER_RE = re.compile(
    r"os\.(remove|unlink|rmdir|system|chdir|exec)|shutil\.rmtree|subprocess|"
    r"\.unlink\s*\(|\.rmdir\s*\(|open\s*\([^)]*['\"]w|__import__|eval\s*\(|exec\s*\(",
    re.I)
_DOTDOT_RE = re.compile(r"\.\.+")
_DRIVE_RE = re.compile(r"\b[A-Za-z]:[\\/]")


def _cmd_ok(command: str) -> str:
    """预检命令：禁止删除、禁止逃离沙盒、禁止危险 Python。"""
    if _DRIVE_RE.search(command):
        raise ValueError("禁止：命令含盘符绝对路径（逃离沙盒）")
    if _DOTDOT_RE.search(command):
        raise ValueError("禁止：命令含 '..'（逃离沙盒）")
    m = _DEL_RE.search(command)
    if m:
        raise ValueError("禁止：删除命令 '%s'" % m.group(1))
    m = _PY_DANGER_RE.search(command)
    if m:
        raise ValueError("禁止：危险 Python/命令 '%s'" % m.group(0))
    return command


def run_command(case_id: str, command: str):
    command = _cmd_ok(command)
    d = str(sandbox_dir(case_id))
    from win_job import JobSandbox
    js = JobSandbox()
    try:
        r = js.run(command, d, timeout=90)
    finally:
        js.close()   # KILL_ON_JOB_CLOSE：命令结束后强杀残余子进程
    return r


def write_file(case_id: str, path: str, content: str):
    p = resolve_path(case_id, path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"written": str(p.relative_to(sandbox_dir(case_id))), "bytes": len(content)}


def read_file(case_id: str, path: str):
    p = resolve_path(case_id, path)
    try:
        return {"content": p.read_text(encoding="utf-8", errors="replace")[:8000]}
    except FileNotFoundError:
        return {"error": "文件不存在: %s" % str(p.relative_to(sandbox_dir(case_id)))}


def list_dir(case_id: str, path: str):
    p = resolve_path(case_id, path or ".")
    if not p.is_dir():
        return {"error": "不是目录: %s" % str(p.relative_to(sandbox_dir(case_id)))}
    entries = [str(x.relative_to(sandbox_dir(case_id))) for x in sorted(p.iterdir())]
    return {"entries": entries[:200]}


def execute_tool(case_id: str, name: str, args_json: str):
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError as e:
        return {"error": "工具参数不是合法 JSON: %s" % e}
    try:
        if name == "run_command":
            return run_command(case_id, str(args.get("command", "")))
        if name == "write_file":
            return write_file(case_id, str(args.get("path", "")), str(args.get("content", "")))
        if name == "read_file":
            return read_file(case_id, str(args.get("path", "")))
        if name == "list_dir":
            return list_dir(case_id, str(args.get("path", "")))
        return {"error": "未知工具: %s" % name}
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}


def llm(messages, tools, role="", turn=0):
    payload = {"model": MODEL, "messages": messages, "tools": tools,
               "temperature": 0, "reasoning_effort": "none", "stream": False}
    body = json.dumps(payload).encode()
    t0 = time.time()
    if DIRECT_NODE:
        # 直连单设备：无 admission，node 固定
        req = urllib.request.Request(API_URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as resp:
            data = json.loads(resp.read().decode())
        dt = time.time() - t0
        with DEVICE_LOCK:
            DEVICE_LOG.append({"role": role, "turn": turn, "node": DIRECT_NODE,
                               "seconds": round(dt, 2), "t0": round(t0, 1)})
        return data
    if ORDER_MODE:
        # 顺序匹配模式：经 PAIR、不串行、记提交顺序 seq，跑完后按 createdAt 配对
        global ORDER_SEQ
        with ORDER_LOCK:
            ORDER_SEQ += 1
            seq = ORDER_SEQ
        req = urllib.request.Request(API_URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as resp:
            data = json.loads(resp.read().decode())
        dt = time.time() - t0
        with DEVICE_LOCK:
            DEVICE_LOG.append({"role": role, "turn": turn, "seconds": round(dt, 2),
                               "t0": round(t0, 1), "seq": seq})
        return data
    u = urlparse(API_URL)
    t0 = time.time()
    with ADMISSION:                                  # 串行化提交 + job 增量（精确采 scheduledOn）
        known = {jobkey(j) for j in daemon_jobs()}
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=600)
        conn.request("POST", u.path, body, {"Content-Type": "application/json"})
        node = None
        for _ in range(120):
            time.sleep(0.05)
            added = [j for j in daemon_jobs()
                     if jobkey(j) not in known
                     and j.get("originatedFrom") == JIUWEN
                     and j.get("engine") == "ollama"
                     and j.get("model") == MODEL]
            if len(added) == 1:
                node = PAIR_UUID.get(added[0].get("scheduledOn"))
                break
            if len(added) > 1:
                break
    resp = conn.getresponse()                        # 响应等待在锁外（并发执行）
    data = json.loads(resp.read().decode())
    dt = time.time() - t0
    with DEVICE_LOCK:
        DEVICE_LOG.append({"role": role, "turn": turn, "node": node, "seconds": round(dt, 2), "t0": round(t0, 1)})
    return data


def run_agent(case_id: str, task: str, max_turns: int = MAX_TURNS, role: str = ""):
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": task}]
    tool_log = []
    for turn in range(1, max_turns + 1):
        data = llm(messages, TOOLS, role=role, turn=turn)
        choices = data.get("choices") or []
        if not choices:
            return {"answer": None, "turns": turn, "tool_log": tool_log,
                    "stopped_by": "llm_error:%s" % str(data.get("error", "no choices"))[:80]}
        msg = choices[0].get("message", {})
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return {"answer": msg.get("content") or "", "turns": turn,
                    "tool_log": tool_log, "stopped_by": "no_tool_calls"}
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = tc.get("function", {})
            result = execute_tool(case_id, fn.get("name", ""), fn.get("arguments", "{}"))
            tool_log.append({"turn": turn, "tool": fn.get("name"), "args": fn.get("arguments"),
                             "result": result})
            messages.append({"role": "tool", "tool_call_id": tc.get("id", ""),
                             "content": json.dumps(result, ensure_ascii=False)})
    return {"answer": None, "turns": max_turns, "tool_log": tool_log, "stopped_by": "max_turns"}


def copy_assets(case_id: str):
    """把 case 的 public+assets 拷进沙盒，供 agent 操作。"""
    src = CASES_ROOT / case_id / "task" / "assets"
    dst = sandbox_dir(case_id)
    if src.exists():
        for item in src.rglob("*"):
            if item.is_file():
                rel = item.relative_to(src)
                target = dst / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
    # instruction
    inst = CASES_ROOT / case_id / "task" / "task.yaml"
    if inst.exists():
        shutil.copy2(inst, dst / "task.yaml")
    return dst


def load_workstream(case_id: str, ws_id: str | None):
    import yaml
    case_yaml = yaml.safe_load((CASES_ROOT / case_id / "public" / "case.yaml").read_text(encoding="utf-8"))
    ws_list = case_yaml.get("workstreams", [])
    if not ws_list:
        raise SystemExit("case 无 workstreams")
    ws = ws_list[0]
    if ws_id:
        for w in ws_list:
            if w.get("id") == ws_id:
                ws = w
                break
    return ws.get("task", ""), case_yaml.get("title", "")


def topo_sort(milestones):
    """里程碑 DAG 拓扑排序（depends_on 依赖优先）。"""
    ids = [m.get("id") for m in milestones if m.get("id")]
    deps = {m.get("id"): m.get("depends_on", []) or [] for m in milestones if m.get("id")}
    order = []
    remaining = set(ids)
    while remaining:
        ready = [i for i in remaining if all(d in order for d in deps[i])]
        if not ready:
            break
        for i in sorted(ready):
            order.append(i)
            remaining.remove(i)
    return order + sorted(remaining)


def run_case_dag(case_id: str):
    """按 case.yaml 的 workstreams（派发数）+ milestones（DAG 依赖）编排。
    - 每个 workstream 派发一个子 agent（并行、各自多轮循环）；
    - 主 agent 按 milestones 拓扑顺序汇总。
    """
    import concurrent.futures
    import yaml
    case_yaml = yaml.safe_load((CASES_ROOT / case_id / "public" / "case.yaml").read_text(encoding="utf-8"))
    workstreams = case_yaml.get("workstreams", [])
    milestones = case_yaml.get("milestones", [])
    title = case_yaml.get("title", "")
    copy_assets(case_id)
    dag_order = topo_sort(milestones)
    print("=== DAG 派发 | %s ===" % title)
    print("workstreams=%d -> 派发 %d 个子 agent（并行）" % (len(workstreams), len(workstreams)))
    print("milestones DAG: %s" % (" -> ".join(dag_order)))

    DEVICE_LOG.clear()
    before_max = 0
    if ORDER_MODE:
        jobs = daemon_jobs()
        before_max = max((int(j.get("id", 0) or 0) for j in jobs), default=0)
        print("[order-match] 顺序匹配模式，提交前 job 最大 id=%d" % before_max, flush=True)
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(workstreams) or 1) as ex:
        futs = {ex.submit(run_agent, case_id, ws.get("task", ""), MAX_TURNS, ws.get("id", "")): ws.get("id", "")
                for ws in workstreams}
        for f in concurrent.futures.as_completed(futs):
            ws_id = futs[f]
            results[ws_id] = f.result()
            print("  [子agent %s] turns=%d stopped=%s 答案=%s" %
                  (ws_id, results[ws_id]["turns"], results[ws_id]["stopped_by"],
                   (results[ws_id]["answer"] or "(无)")[:80]))

    parts = "\n\n".join("[%s]\n%s" % (k, v.get("answer") or "(无)") for k, v in results.items())
    synth_task = ("你是主 agent。以下是 %d 个子 agent 的结果。请按里程碑依赖链 %s 综合，"
                  "给出最终结论（只输出结论）。\n\n%s" % (len(workstreams), " -> ".join(dag_order), parts[:6000]))
    final = run_agent(case_id, synth_task, max_turns=100, role="main")
    print("=== 主 agent 汇总（turns=%d stopped=%s）===" % (final["turns"], final["stopped_by"]))
    print(final["answer"] or "(无)")
    if ORDER_MODE:
        match_nodes_by_order(before_max)
    report_device_log()
    # 保存每轮 LLM 调用的设备+耗时（供 timeline 画图）
    save_path = SANDBOX_ROOT / (case_id + "-device-log.json")
    save_path.write_text(json.dumps(DEVICE_LOG, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== device log 已保存: %s ===" % save_path)
    return {"workstreams": {k: v.get("answer") for k, v in results.items()},
            "final": final.get("answer"), "dag_order": dag_order, "device_log": list(DEVICE_LOG)}


def match_nodes_by_order(before_max_id):
    """顺序匹配：把本 case 的请求（按 seq 顺序）配对到 daemon 的 job（按 createdAt 顺序），填 node。"""
    jobs = daemon_jobs()
    new_jobs = [j for j in jobs if (int(j.get("id", 0) or 0) > before_max_id)]
    if not new_jobs:
        return
    new_jobs.sort(key=lambda j: int(j.get("createdAt", 0) or 0))
    reqs = [r for r in DEVICE_LOG if r.get("seq") is not None]
    reqs.sort(key=lambda r: r["seq"])
    n = min(len(reqs), len(new_jobs))
    for i in range(n):
        reqs[i]["node"] = PAIR_UUID.get(new_jobs[i].get("scheduledOn"))
    if len(reqs) != len(new_jobs):
        print("[order-match] 请求数%d ≠ 新job数%d，部分未配对" % (len(reqs), len(new_jobs)), flush=True)


def report_device_log():
    """每个 agent（主/子）在各设备上的调用次数 + 累计耗时。"""
    from collections import defaultdict
    agg = defaultdict(lambda: defaultdict(float))
    cnt = defaultdict(lambda: defaultdict(int))
    for r in DEVICE_LOG:
        if r.get("node"):
            agg[r["role"] or "?"][r["node"]] += r["seconds"]
            cnt[r["role"] or "?"][r["node"]] += 1
    title = "admission 精确采" if not ORDER_MODE else "顺序匹配采"
    print("\n=== 每个 agent 在各设备上的耗时（%s scheduledOn）===" % title)
    for role in sorted(agg):
        parts = ["%s %d次 %.1fs" % (n, cnt[role][n], agg[role][n]) for n in sorted(agg[role])]
        print("  %s: %s" % (role, " | ".join(parts)))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python sandbox_agent.py <case_id> [workstream_id]")
        sys.exit(1)
    cid = sys.argv[1]
    if "--dag" in sys.argv:
        run_case_dag(cid)
        sys.exit(0)
    ws_id = sys.argv[2] if len(sys.argv) > 2 else None
    task, title = load_workstream(cid, ws_id)
    copy_assets(cid)
    print("=== case %s | %s ===" % (cid, title))
    print("=== 沙盒目录: %s ===" % sandbox_dir(cid))
    print("=== 任务 ===\n%s\n" % task[:600])
    out = run_agent(cid, task)
    print("=== 结束: turns=%d stopped_by=%s 工具调用=%d ===" %
          (out["turns"], out["stopped_by"], len(out["tool_log"])))
    for t in out["tool_log"]:
        print("  [turn%d] %s %s -> %s" % (t["turn"], t["tool"], str(t["args"])[:60],
                                          str(t["result"])[:200]))
    print("=== 最终回答 ===\n%s" % (out["answer"] or "(无)"))
