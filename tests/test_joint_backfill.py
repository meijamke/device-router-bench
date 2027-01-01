"""三轴联合回填 `joint_backfill.py`：采样 → device_bank 行（三轴同列）+ 静态谱回填。

- sample_to_row 产出 schema-valid 行（correct + ttft/itl + energy_j + state 同列）；
- validate_sample 拒绝缺失/负值（不编造）；
- aggregate_nominal 延迟中位数 + 能耗均值；backfill_table 只动已采样条目。
"""
import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import joint_backfill as jb  # noqa: E402


def load_validator() -> jsonschema.Draft7Validator:
    return jsonschema.Draft7Validator(
        json.loads((ROOT / "device_schema.json").read_text(encoding="utf-8"))
    )


def _sample(**overrides) -> dict:
    s = {
        "device_id": "d0",
        "model_id": "m0",
        "deployment_id": "q4km",
        "quant_id": "q4_K_M",
        "served_model": "qwen3.6:35b-a3b-q4_K_M",
        "prompt_id": 0,
        "output": "42",
        "correct": True,
        "ttft_ms": 12233.73,
        "itl_ms": 13.937,
        "total_ms": 13548.935,
        "n_tokens": 30,
        "tokens_out": 30,
        "energy_j": 45.0,
        "state_snapshot": {"thermal_headroom": None, "battery_pct": None,
                           "load": 2.3, "network_rtt_ms": 3.0},
        "t0": 1798287466.299,
        "measured": True,
    }
    s.update(overrides)
    return s


# ---- sample_to_row（三轴同列，schema-valid） -------------------------------------
def test_sample_to_row_is_schema_valid_with_all_axes():
    row = jb.sample_to_row(_sample(), total_steps=1)
    load_validator().validate(row)
    assert row["latency_measured"] is True
    assert row["correct"] is True
    assert row["ttft_ms"] == pytest.approx(12233.73)
    assert row["itl_ms"] == pytest.approx(13.937)
    assert row["energy_j"] == pytest.approx(45.0)
    assert row["deployment_id"] == "q4km"
    assert row["quant_id"] == "q4_K_M"
    assert row["served_model"] == "qwen3.6:35b-a3b-q4_K_M"
    assert row["seconds"] == pytest.approx(13.548935)


def test_sample_to_row_capture_tag_passthrough():
    row = jb.sample_to_row(_sample(capture_tag="local_unconfigured"), total_steps=1)
    load_validator().validate(row)
    assert row["capture_tag"] == "local_unconfigured"


def test_sample_to_row_energy_none_omits_field():
    row = jb.sample_to_row(_sample(energy_j=None), total_steps=1)
    load_validator().validate(row)
    assert "energy_j" not in row  # 未采集不落位（不编造 0）


def test_sample_to_row_correct_none_kept():
    row = jb.sample_to_row(_sample(correct=None), total_steps=1)
    load_validator().validate(row)
    assert row["correct"] is None


# ---- validate_sample（不编造红线） ------------------------------------------------
@pytest.mark.parametrize("bad", [
    {"device_id": ""},                     # 缺设备
    {"deployment_id": None},               # 缺部署
    {"ttft_ms": -1.0},                     # 负 ttft
    {"total_ms": None},                    # 缺 total
    {"energy_j": -3.0},                    # 负能耗
    {"state_snapshot": "hot"},             # state 非对象
])
def test_validate_sample_rejects_bad(bad):
    with pytest.raises(ValueError):
        jb.validate_sample(_sample(**bad))


def test_validate_sample_accepts_null_energy_and_itl():
    jb.validate_sample(_sample(energy_j=None, itl_ms=None))  # 单 token + 能耗未采 → 合法


# ---- aggregate_nominal（延迟中位数 + 能耗均值） -----------------------------------
def test_aggregate_nominal_median_and_mean():
    samples = [
        _sample(prompt_id=0, ttft_ms=100.0, itl_ms=10.0, energy_j=10.0, tokens_out=10),
        _sample(prompt_id=1, ttft_ms=200.0, itl_ms=20.0, energy_j=30.0, tokens_out=10),
        _sample(prompt_id=2, ttft_ms=300.0, itl_ms=30.0, energy_j=None),  # 能耗未采跳过
    ]
    agg = jb.aggregate_nominal(samples)
    key = ("d0", "m0", "q4km")
    assert agg[key]["ttft_ms"] == pytest.approx(200.0)
    assert agg[key]["itl_ms_per_tok"] == pytest.approx(20.0)
    assert agg[key]["tps"] == pytest.approx(50.0)
    assert agg[key]["energy_j_per_tok"] == pytest.approx(2.0)  # mean(1.0, 3.0)
    assert agg[key]["n"] == 3


# ---- backfill_table --------------------------------------------------------------
def test_backfill_table_sets_energy_and_nominal():
    table = {"device_model_table": [
        {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km",
         "ttft_ms": None, "itl_ms_per_tok": None, "tps": None,
         "energy_j_per_tok": None, "status": "placeholder", "note": "x"},
        {"device_id": "d1", "model_id": "m0", "deployment_id": "q4km",
         "ttft_ms": None, "itl_ms_per_tok": None, "tps": None,
         "energy_j_per_tok": None, "status": "placeholder", "note": "y"},
    ]}
    nominal = {("d0", "m0", "q4km"): {
        "ttft_ms": 100.0, "itl_ms_per_tok": 10.0, "tps": 100.0, "energy_j_per_tok": 1.5, "n": 2,
    }}
    new_table, changed = jb.backfill_table(table, nominal)
    d0 = new_table["device_model_table"][0]
    d1 = new_table["device_model_table"][1]
    assert d0["energy_j_per_tok"] == pytest.approx(1.5)
    assert d0["ttft_ms"] == pytest.approx(100.0)
    assert d0["status"] == "nominal"
    assert changed == 1
    assert d1["energy_j_per_tok"] is None  # 未采样条目不动
    assert d1["status"] == "placeholder"
