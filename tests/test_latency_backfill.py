"""T9 回填脚本 `latency_backfill.py`：采样校验 / device_bank 行 / 标称聚合（不编造红线）。

无真机：用合成采样（clearly-synthetic）验证数据契约与回填逻辑，不把合成值当真实
数值落库。
"""
import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import latency_backfill as lb  # noqa: E402

SCHEMA_PATH = ROOT / "device_schema.json"


def validator():
    return jsonschema.Draft7Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def make_sample(**overrides):
    s = {
        "device_id": "d0",
        "model_id": "m0",
        "deployment_id": "q4km",
        "quant_id": "q4_K_M",
        "prompt_id": 0,
        "ttft_ms": 120.0,
        "itl_ms": 20.0,
        "total_ms": 700.0,
        "n_tokens": 30,
        "t0": 1735000000.0,
        "state_snapshot": {
            "thermal_headroom": 15.0,
            "battery_pct": 80,
            "load": 0.4,
            "network_rtt_ms": 12.0,
        },
        "measured": True,
    }
    s.update(overrides)
    return s


# ---- 采样校验（不编造红线） ----------------------------------------------------

def test_validate_sample_rejects_missing_total():
    with pytest.raises(ValueError):
        lb.validate_sample(make_sample(total_ms=None))


def test_validate_sample_rejects_negative_ttft():
    with pytest.raises(ValueError):
        lb.validate_sample(make_sample(ttft_ms=-1))


def test_validate_sample_rejects_negative_itl():
    with pytest.raises(ValueError):
        lb.validate_sample(make_sample(itl_ms=-0.5))


def test_validate_sample_rejects_bad_state_snapshot():
    with pytest.raises(ValueError):
        lb.validate_sample(make_sample(state_snapshot="hot"))


# ---- 采样 → device_bank 行 ----------------------------------------------------

def test_sample_to_row_measured_and_passes_schema():
    row = lb.sample_to_row(make_sample(), total_steps=3)
    validator().validate(row)
    assert row["latency_measured"] is True
    assert row["seconds"] == pytest.approx(0.7)
    assert row["latency_ms"] == 700.0
    assert row["ttft_ms"] == 120.0
    assert row["itl_ms"] == 20.0
    assert row["deployment_id"] == "q4km"
    assert row["quant_id"] == "q4_K_M"
    assert row["state_snapshot"]["thermal_headroom"] == 15.0


def test_sample_to_row_single_token_itl_omitted():
    row = lb.sample_to_row(make_sample(itl_ms=None, n_tokens=1), total_steps=1)
    assert "itl_ms" not in row
    validator().validate(row)


def test_samples_to_rows_total_steps_by_group():
    rows = lb.samples_to_rows(
        [make_sample(prompt_id=0), make_sample(prompt_id=1), make_sample(prompt_id=0, device_id="d1")]
    )
    by_id = {r["id"]: r for r in rows}
    assert by_id["d0-m0-q4km-0"]["total_steps"] == 2
    assert by_id["d1-m0-q4km-0"]["total_steps"] == 1


# ---- 标称聚合（T3 中位数口径） --------------------------------------------------

def test_aggregate_nominal_median_and_tps():
    nominal = lb.aggregate_nominal(
        [
            make_sample(ttft_ms=100.0, itl_ms=10.0),
            make_sample(ttft_ms=120.0, itl_ms=20.0),
            make_sample(ttft_ms=110.0, itl_ms=15.0),
        ]
    )
    agg = nominal[("d0", "m0", "q4km")]
    assert agg["n"] == 3
    assert agg["ttft_ms"] == 110.0
    assert agg["itl_ms_per_tok"] == 15.0
    assert agg["tps"] == pytest.approx(1000.0 / 15.0, abs=0.001)  # 四舍五入到 3 位小数


def test_aggregate_nominal_single_token_no_itl():
    agg = lb.aggregate_nominal([make_sample(itl_ms=None, n_tokens=1)])[("d0", "m0", "q4km")]
    assert agg["ttft_ms"] == 120.0
    assert agg["itl_ms_per_tok"] is None
    assert agg["tps"] is None


# ---- 标称回填 device_model_table（不编造） -------------------------------------

def _table():
    return {
        "device_model_table": [
            {"device_id": "d0", "model_id": "m0", "deployment_id": "q4km",
             "ttft_ms": None, "itl_ms_per_tok": None, "tps": None, "status": "placeholder"},
            {"device_id": "d1", "model_id": "m0", "deployment_id": "q4km",
             "ttft_ms": None, "itl_ms_per_tok": None, "tps": None, "status": "placeholder"},
        ]
    }


def test_backfill_table_only_covered_and_sets_nominal():
    nominal = {("d0", "m0", "q4km"): {"ttft_ms": 110.0, "itl_ms_per_tok": 15.0, "tps": 66.667, "n": 3}}
    new_table, changed = lb.backfill_table(_table(), nominal)
    assert changed == 1
    d0, d1 = new_table["device_model_table"]
    assert d0["ttft_ms"] == 110.0 and d0["status"] == "nominal"
    assert d1["ttft_ms"] is None and d1["status"] == "placeholder"  # 未覆盖保持占位


def test_backfill_table_incomplete_does_not_set_nominal():
    # 单 token 采样只有 ttft、无 itl → 不置 nominal。
    nominal = {("d0", "m0", "q4km"): {"ttft_ms": 120.0, "itl_ms_per_tok": None, "tps": None, "n": 1}}
    new_table, changed = lb.backfill_table(_table(), nominal)
    assert changed == 0
    assert new_table["device_model_table"][0]["status"] == "placeholder"
