"""answer_table 回填（AgentRouter 缓存 → correct/tokens）的单元测试。

运行方式（仓库根目录）：
    pytest tests/test_backfill.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from answertable.backfill import backfill, load_runs, load_verdicts, map_observables, run  # noqa: E402

# 观测名 → api_model（与 answertable/candidates.json 的真实 api_model 一致，供交叉核对）。
OBS = {
    "model:qwen2.5-7b:v1": ("Qwen/Qwen2.5-7B-Instruct", "m1"),
    "model:qwen2.5-32b:v1": ("Qwen/Qwen2.5-32B-Instruct", "m2"),
    "model:deepseek-v4.1-flash:v1": ("deepseek-ai/DeepSeek-V4.1-Flash", "m0"),
}
API_TO_ABS = {api: abs_id for api, abs_id in OBS.values()}


def write_cache(cache_dir: Path, prefixes, *, extra=()):
    """写 verdicts.jsonl / runs.jsonl；``extra`` = 额外 prefix（可忽略）。"""
    verdict_lines, run_lines = [], []
    for i, pid in enumerate(list(prefixes) + list(extra)):
        for (obs, (api, abs_id)) in OBS.items():
            # 让 p0 的 m0 是 None（未判定，不猜），其余 True/False 交替。
            correct = None if (pid == "p0" and abs_id == "m0") else (i % 2 == 0)
            verdict_lines.append(json.dumps({
                "prefix_id": pid, "model_id": obs, "benchmark": "mtrag",
                "correct": correct, "timestamp": "2026-11-30T00:00:00+00:00",
            }))
            run_lines.append(json.dumps({
                "prefix_id": pid, "model_id": obs, "api_model": api,
                "status": "ok", "input_tokens": 100 + i, "output_tokens": 50 + i,
                "timestamp": "2026-11-30T00:00:00+00:00",
            }))
    (cache_dir / "verdicts.jsonl").write_text("\n".join(verdict_lines) + "\n", encoding="utf-8")
    (cache_dir / "runs.jsonl").write_text("\n".join(run_lines) + "\n", encoding="utf-8")


def make_answer_table(prefixes):
    """裸 {prefix: {m?: {fp16: {correct, tokens_in, tokens_out}}}}。"""
    table = {}
    for pid in prefixes:
        table[pid] = {
            m: {"fp16": {"correct": None, "tokens_in": 0, "tokens_out": 0}}
            for m in ("m0", "m1", "m2")
        }
    return table


# ---------------------------------------------------------------------------
# 映射交叉核对
# ---------------------------------------------------------------------------

def test_map_observables_via_api_model(tmp_path):
    write_cache(tmp_path, ["p0", "p1"])
    runs = load_runs(tmp_path)
    obs_to_abs = map_observables(runs, API_TO_ABS)
    assert obs_to_abs == {
        "model:qwen2.5-7b:v1": "m1",
        "model:qwen2.5-32b:v1": "m2",
        "model:deepseek-v4.1-flash:v1": "m0",
    }


def test_map_observables_rejects_unknown_api_model(tmp_path):
    write_cache(tmp_path, ["p0"])
    runs = load_runs(tmp_path)
    with pytest.raises(ValueError, match="不在 candidates"):
        map_observables(runs, {"only-known": "m0"})


def test_map_observables_rejects_incomplete_tiers(tmp_path):
    # 三个 api_model 都在映射里，但两档撞到同一抽象 id → 三档不齐 → 拒绝。
    write_cache(tmp_path, ["p0"])
    runs = load_runs(tmp_path)
    collapsed = {
        "Qwen/Qwen2.5-7B-Instruct": "m1",
        "Qwen/Qwen2.5-32B-Instruct": "m1",  # 撞档 → 只剩 {m0, m1}
        "deepseek-ai/DeepSeek-V4.1-Flash": "m0",
    }
    with pytest.raises(ValueError, match="未齐三档"):
        map_observables(runs, collapsed)


# ---------------------------------------------------------------------------
# 回填
# ---------------------------------------------------------------------------

def test_backfill_correct_and_tokens(tmp_path):
    write_cache(tmp_path, ["p0", "p1"])
    table = make_answer_table(["p0", "p1"])
    verdicts = load_verdicts(tmp_path)
    runs = load_runs(tmp_path)
    obs_to_abs = map_observables(runs, API_TO_ABS)
    stats = backfill(table, verdicts, runs, obs_to_abs)

    assert stats["n_correct_backfilled"] == 6
    assert stats["n_tokens_backfilled"] == 6
    assert stats["missing_cells"] == 0
    # p0 的 m0 correct 保留 None（不猜）。
    assert table["p0"]["m0"]["fp16"]["correct"] is None
    # p0 的 m1 = True（i=0 偶数）；p1 的 m1 = False（i=1 奇数）。
    assert table["p0"]["m1"]["fp16"]["correct"] is True
    assert table["p1"]["m1"]["fp16"]["correct"] is False
    # tokens 已回填。
    assert table["p0"]["m1"]["fp16"]["tokens_in"] == 100
    assert table["p1"]["m1"]["fp16"]["tokens_in"] == 101


def test_backfill_skips_extra_prefix(tmp_path):
    write_cache(tmp_path, ["p0"], extra=["extra_x"])
    table = make_answer_table(["p0"])
    verdicts = load_verdicts(tmp_path)
    runs = load_runs(tmp_path)
    obs_to_abs = map_observables(runs, API_TO_ABS)
    stats = backfill(table, verdicts, runs, obs_to_abs)
    assert stats["skipped_extra"] == 3  # extra_x × 3 模型
    assert stats["n_correct_backfilled"] == 3


# ---------------------------------------------------------------------------
# 端到端 run（含写文件 + meta.backfill 溯源）
# ---------------------------------------------------------------------------

def test_run_end_to_end(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    write_cache(cache, ["p0", "p1"])
    at = tmp_path / "answer_table.json"
    at.write_text(json.dumps({"meta": {}, "table": make_answer_table(["p0", "p1"])}), encoding="utf-8")

    report = run(cache, at, out_path=at, dry_run=True)
    assert report["n_prefix"] == 2
    assert report["total_cells"] == 6
    assert report["n_correct_backfilled"] == 6
    assert report["remaining_unjudged"] == 1  # p0/m0 的 None 保留

    # dry-run 不落盘。
    doc = json.loads(at.read_text(encoding="utf-8"))
    assert doc["table"]["p0"]["m0"]["fp16"]["correct"] is None

    report = run(cache, at, out_path=at)
    doc = json.loads(at.read_text(encoding="utf-8"))
    assert doc["table"]["p0"]["m1"]["fp16"]["correct"] is True
    assert doc["table"]["p1"]["m1"]["fp16"]["tokens_in"] == 101
    assert "backfill" in doc["meta"]
    assert doc["meta"]["backfill"]["mapping"] == {
        "model:qwen2.5-7b:v1": "m1",
        "model:qwen2.5-32b:v1": "m2",
        "model:deepseek-v4.1-flash:v1": "m0",
    }
    assert report["wrote"] == str(at)
