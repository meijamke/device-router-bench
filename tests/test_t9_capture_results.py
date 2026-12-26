"""校验 results/t9_latency_capture_d0.json 归档（T9 真机延迟采集证据）。

- 样点字段齐备且 measured=true；
- device_bank 示例行过 device_schema.json（latency_measured/latency_kind/seconds/ttft/itl/state_snapshot 落位）；
- summary 与 device_model_table.json 的 d0/m0/q4km nominal 回填一致。
"""
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = ROOT / "results" / "t9_latency_capture_d0.json"
SCHEMA_PATH = ROOT / "device_schema.json"
TABLE_PATH = ROOT / "device_model_table.json"


def load_results() -> dict:
    return json.loads(RESULTS_PATH.read_text(encoding="utf-8"))


def test_results_file_exists_and_meta():
    assert RESULTS_PATH.exists()
    r = load_results()
    assert r["meta"]["capture"] == "t9_latency_capture"
    assert r["meta"]["endpoint_id"] == "d0-m0-q4km"
    assert r["meta"]["device_id"] == "d0"
    assert r["meta"]["model_id"] == "m0"
    assert r["meta"]["deployment_id"] == "q4km"
    assert r["meta"]["quant_id"] == "q4_K_M"
    assert r["meta"]["n_samples"] == 6
    assert r["meta"]["condition"] == "warm"


def test_six_samples_measured_with_required_fields():
    r = load_results()
    samples = r["samples"]
    assert len(samples) == 6
    for s in samples:
        for k in (
            "prompt_id", "endpoint_id", "device_id", "model_id", "deployment_id",
            "quant_id", "t0", "t0_iso", "ttft_ms", "itl_ms", "total_ms",
            "n_tokens", "state_snapshot", "measured",
        ):
            assert k in s, f"样点缺 {k}"
        assert s["measured"] is True
        assert s["endpoint_id"] == "d0-m0-q4km"
        assert s["ttft_ms"] >= 0
        assert s["itl_ms"] >= 0
        assert s["total_ms"] >= 0
        for k in ("thermal_headroom", "battery_pct", "load", "network_rtt_ms"):
            assert k in s["state_snapshot"], f"state_snapshot 缺 {k}"


def test_state_snapshot_load_and_rtt_measured_thermal_battery_null():
    r = load_results()
    for s in r["samples"]:
        snap = s["state_snapshot"]
        assert isinstance(snap["load"], (int, float)) and snap["load"] is not None
        assert isinstance(snap["network_rtt_ms"], (int, float)) and snap["network_rtt_ms"] is not None
        assert snap["thermal_headroom"] is None
        assert snap["battery_pct"] is None


def test_device_bank_rows_pass_schema():
    r = load_results()
    rows = r["device_bank_rows"]
    assert len(rows) == 6
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft7Validator(schema)
    for row in rows:
        assert row["latency_measured"] is True
        assert row["latency_kind"] == "wall_s"
        assert row["deployment_id"] == "q4km"
        assert row["quant_id"] == "q4_K_M"
        assert "state_snapshot" in row
        validator.validate(row)


def test_summary_matches_device_model_table_d0():
    r = load_results()
    table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    entry = next(
        p for p in table["device_model_table"]
        if (p["device_id"], p["model_id"], p["deployment_id"]) == ("d0", "m0", "q4km")
    )
    assert entry["status"] == "nominal"
    assert entry["ttft_ms"] == pytest.approx(r["summary"]["ttft_ms_median"])
    assert entry["itl_ms_per_tok"] == pytest.approx(r["summary"]["itl_ms_median"])
    assert entry["tps"] == pytest.approx(r["summary"]["tps"])


def test_samples_and_bank_rows_consistent():
    r = load_results()
    bank_by_prompt = {row["id"].rsplit("-", 1)[-1]: row for row in r["device_bank_rows"]}
    for s in r["samples"]:
        row = bank_by_prompt[str(s["prompt_id"])]
        assert row["ttft_ms"] == s["ttft_ms"]
        assert row["itl_ms"] == s["itl_ms"]
        assert row["seconds"] == pytest.approx(s["total_ms"] / 1000.0)
