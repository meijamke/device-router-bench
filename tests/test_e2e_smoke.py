"""端到端 smoke：adapter → device_schema 校验 → analyze（第 1 层）→ score（第 2 层）。

两算法各自的小样 fixture（AgentRouter ``step_to_dict`` 形态 / EdgeRouter
``RoutingDecision``+``DeviceLogRow``+``Step`` 形态）完整跑通「转换→校验→第 1 层→第 2 层」：
AgentRouter 异模型出第 2 层（RowPass / TrajPass / CostSave）；EdgeRouter 同模型第 2 层
退化不输出（score 返回 None）。对应 W5 目标 2。

运行方式（仓库根目录）：
    pytest tests/test_e2e_smoke.py
"""

import json
import sys
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import analyze  # noqa: E402
import score  # noqa: E402
from adapters.agentrouter_adapter import (  # noqa: E402
    AgentRouterAdapter,
    convert_file as agentrouter_convert_file,
)
from adapters.edgerouter_adapter import (  # noqa: E402
    EdgeRouterAdapter,
    convert_file as edgerouter_convert_file,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCHEMA_PATH = ROOT / "device_schema.json"

# AgentRouter 降级验证的 answer_table 候选（smoke 为简化按 instance 聚合的「每模型是否正确」；
# 调用 score.fill_target_model 前再展开成 prefix 键 "instance@step"）。
AGENTROUTER_CANDIDATES = {
    "agent-a": [
        {"model_id": "m0", "correct": False},
        {"model_id": "m1", "correct": True},
        {"model_id": "m2", "correct": False},
    ],
    "agent-b": [
        {"model_id": "m0", "correct": True},
        {"model_id": "m1", "correct": True},
        {"model_id": "m2", "correct": False},
    ],
    "agent-c": [
        {"model_id": "m0", "correct": False},
        {"model_id": "m1", "correct": False},
        {"model_id": "m2", "correct": False},
    ],
    "agent-d": [{"model_id": "m3", "correct": True}],
}


def validator() -> jsonschema.Draft7Validator:
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_agentrouter_e2e_smoke(tmp_path):
    """AgentRouter 异模型：adapter → schema → analyze → target 回填 → score 出第 2 层。"""
    out = tmp_path / "agentrouter_bank.jsonl"
    total = agentrouter_convert_file(FIXTURES / "agentrouter_steps.jsonl", out, AgentRouterAdapter())
    rows = read_jsonl(out)
    assert total == len(rows) == 7

    # 1) adapter 输出每行过 device_schema（含 cloud/composite 的合法 null）。
    v = validator()
    for r in rows:
        v.validate(r)

    # 2) 第 1 层：任何场景都出（设备/模型占比非空）。
    analysis = analyze.analyze(rows)
    assert analysis["device_ratio"]
    assert analysis["model_ratio"]

    # 3) 第 2 层：异模型（m0/m1/m2/m3 并存）→ 回填 target 后出三指标。
    by_prefix = {f"{r['instance_id']}@{r['step_index']}": AGENTROUTER_CANDIDATES[r["instance_id"]]
                 for r in rows if r["instance_id"] in AGENTROUTER_CANDIDATES}
    score.fill_target_model(rows, by_prefix)
    result = score.score(rows)
    assert result is not None
    assert {"RowPass", "TrajPass", "CostSave"} <= set(result)
    assert result["RowPass"]["total"] == 7
    assert result["CostSave"]["n"] >= 1


def test_edgerouter_e2e_smoke(tmp_path):
    """EdgeRouter 同模型：adapter → schema → analyze 出第 1 层，score 退化不输出。"""
    out = tmp_path / "edgerouter_bank.jsonl"
    total = edgerouter_convert_file(FIXTURES / "edgerouter_steps.jsonl", out, EdgeRouterAdapter())
    rows = read_jsonl(out)
    assert total == len(rows) == 4

    v = validator()
    for r in rows:
        v.validate(r)

    # 第 1 层照常输出。
    analysis = analyze.analyze(rows)
    assert analysis["device_ratio"]
    assert analysis["model_ratio"]

    # 同模型：非 cloud 行 model_id 恒 m0（设备 → endpoints 反查）；cloud 行 null。
    assert {r["model_id"] for r in rows if r["model_id"] is not None} == {"m0"}
    # 第 2 层：同模型退化不输出。
    assert score.score(rows) is None
