"""校验 device_schema.json：旧 bank 全量通过、新样例通过、非法字段被拒。

运行方式（仓库根目录）：
    pytest tests/test_device_schema.py
"""

import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "device_schema.json"
BANK_PATH = ROOT / "device_bank.jsonl"
SAMPLE_PATH = ROOT / "sample_device_bank.jsonl"


def load_validator() -> jsonschema.Draft7Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return jsonschema.Draft7Validator(schema)


def load_rows(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def minimal_row(**overrides) -> dict:
    """一条满足 required 的抽象行，用于 negative/optional 用例。"""
    row = {
        "id": "t1",
        "benchmark": "async_rbench",
        "instance_id": "i0",
        "scenario_id": "s0",
        "step_index": 0,
        "total_steps": 1,
        "role": "worker",
        "turn": 0,
        "messages": [],
        "device_id": "d0",
        "model_id": "m0",
        "scheduledOn": "00000000-0000-0000-0000-000000000000",
        "seconds": 1.0,
        "t0": 1.0,
    }
    row.update(overrides)
    return row


def test_device_bank_all_rows_pass():
    validator = load_validator()
    rows = load_rows(BANK_PATH)
    assert len(rows) == 7960, f"expected 7960 rows, got {len(rows)}"
    for row in rows:
        validator.validate(row)


def test_sample_bank_all_rows_pass():
    validator = load_validator()
    rows = load_rows(SAMPLE_PATH)
    assert len(rows) == 4
    for row in rows:
        validator.validate(row)


def test_new_fields_are_optional():
    # 不含任何新字段的旧式行仍通过（向后兼容，未新增 required）。
    load_validator().validate(minimal_row())


def test_new_fields_all_set_pass():
    load_validator().validate(
        minimal_row(
            correct=True,
            output="ok",
            latency_kind="wall_s",
            latency_measured=True,
            latency_ms=1234.5,
            ttft_ms=87.0,
            is_cloud=False,
        )
    )


# ---- 新增可选字段：state_snapshot + itl_ms + deployment（T9）--------------------

def test_latency_state_fields_all_set_pass():
    load_validator().validate(
        minimal_row(
            latency_measured=True,
            latency_ms=900.0,
            ttft_ms=120.0,
            itl_ms=20.0,
            state_snapshot={
                "thermal_headroom": 15.0,
                "battery_pct": 80,
                "load": 0.4,
                "network_rtt_ms": 12.0,
            },
            deployment_id="q4km",
            quant_id="q4_K_M",
        )
    )


def test_state_snapshot_null_values_pass():
    load_validator().validate(
        minimal_row(
            state_snapshot={
                "thermal_headroom": None,
                "battery_pct": None,
                "load": None,
                "network_rtt_ms": None,
            }
        )
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"itl_ms": -1},                          # itl 负数越界
        {"state_snapshot": "hot"},               # state_snapshot 必须是对象
        {"state_snapshot": {"load": "high"}},    # load 只接受 number/null
        {"deployment_id": ""},                   # deployment_id 非空
    ],
)
def test_latency_state_negative_cases_rejected(bad):
    with pytest.raises(jsonschema.ValidationError):
        load_validator().validate(minimal_row(**bad))


# ---- 新增可选字段：signals + 输出规范化（T2）----------------------------------

def test_signals_object_all_subfields_pass():
    load_validator().validate(
        minimal_row(
            signals={
                "logprobs": -2.3,
                "confidence": 0.87,
                "entropy": 1.4,
                "hidden": [0.1, -0.2, 0.3],
                "embedding": [0.5, 0.6],
                "quality": 0.92,
            }
        )
    )


def test_signals_additional_properties_and_null_pass():
    # 雏形：额外信号（如热裕量）与 null（未接）都接受，不新增 required。
    load_validator().validate(
        minimal_row(
            signals={
                "confidence": None,
                "entropy": None,
                "thermal_headroom": 5,
            }
        )
    )


@pytest.mark.parametrize(
    "overrides",
    [
        # 排序（AgentRouter ranking）：decision + selected_endpoint(device/model) + rank
        {"decision": "rank", "rank": 1},
        {"decision": "rank", "rank": ["e5", "e4", "e3"]},
        # 拒答（Self-REF abstain）：decision + abstained
        {"decision": "abstain", "abstained": True},
        # defer（BABR）：decision + defer
        {"decision": "defer", "defer": True},
        {"decision": "defer", "defer": "human"},
        # 三态 / 委派 / commit-continue 等 decision 标签为任意非空字符串
        {"decision": "local"},
        {"decision": "delegate"},
        {"decision": "commit"},
    ],
)
def test_output_normalization_fields_pass(overrides):
    load_validator().validate(minimal_row(**overrides))


@pytest.mark.parametrize(
    "bad",
    [
        {"signals": "high"},                    # signals 必须是对象
        {"signals": {"confidence": "high"}},    # 置信度只接受 number/null
        {"signals": {"entropy": "high"}},       # 熵只接受 number/null
        {"signals": {"embedding": 42}},         # embedding 只接受 array/string/null
        {"decision": ""},                       # decision 非空字符串或 null
        {"decision": 5},                        # decision 类型错误
        {"rank": 0},                            # rank 位次 1-based，0 非法
        {"rank": "top"},                        # rank 类型错误
        {"abstained": "yes"},                   # abstained 只接受 boolean
        {"defer": 5},                           # defer 只接受 boolean/string/null
    ],
)
def test_signals_and_normalization_negative_cases_rejected(bad):
    with pytest.raises(jsonschema.ValidationError):
        load_validator().validate(minimal_row(**bad))


@pytest.mark.parametrize(
    "bad",
    [
        {"latency_kind": "bogus"},          # 非法枚举值
        {"latency_kind": 123},              # 枚举字段类型错误
        {"latency_measured": "yes"},        # bool 字段类型错误
        {"correct": "yes"},                 # correct 只接受 bool/null
        {"output": 42},                     # output 只接受 string/null
        {"latency_ms": -1},                 # 负数越界
        {"ttft_ms": -0.5},                  # 负数越界
        {"is_cloud": "true"},               # bool 字段类型错误
        {"unknown_field": 1},               # additionalProperties:false
    ],
)
def test_negative_cases_rejected(bad):
    with pytest.raises(jsonschema.ValidationError):
        load_validator().validate(minimal_row(**bad))


# ---- device_id / model_id 的 null 兼容（W3：cloud / composite）-----------------

def test_cloud_step_allows_null_device_and_model():
    load_validator().validate(
        minimal_row(device_id=None, model_id=None, is_cloud=True)
    )


def test_composite_step_allows_null_device_but_requires_model():
    load_validator().validate(
        minimal_row(device_id=None, model_id="m3", is_composite=True)
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"device_id": None},                                          # 非 cloud/composite 时 device_id 不可 null
        {"model_id": None},                                           # 非 cloud 时 model_id 不可 null
        {"device_id": None, "model_id": None, "is_composite": True},  # 复合要求 model 非 null
        {"device_id": "d0", "model_id": None, "is_cloud": True},      # 上云要求 device 也 null
        {"device_id": None, "model_id": "m3", "is_composite": True, "is_cloud": True},  # 上云+复合矛盾（上云要求 model null）
    ],
)
def test_null_device_model_invalid_outside_cloud_composite(bad):
    with pytest.raises(jsonschema.ValidationError):
        load_validator().validate(minimal_row(**bad))