# T9 真机延迟采集 — d0

真机窗口（2026-12-26 20:00 – 27 08:00 Asia/Shanghai）内对 **d0（jiuwen，Apple M5 Pro / Metal，约 51.8 GB VRAM）**
上的 `m0 = qwen3.6:35b-a3b-q4_K_M`（36B MoE，Q4_K_M，ollama）做流式延迟采集。

## 结果（warm，n=6）

| 指标 | 中位数 | 范围 |
| --- | --- | --- |
| `ttft_ms` | 12233.73 | 6307.453 – 19889.925 |
| `itl_ms_per_tok` | 13.937 | 13.874 – 14.973 |
| `tps`（=1000/itl） | 71.751 | — |

- 总输出 token：164
- 采集方式：Ollama OpenAI 兼容 `/v1/chat/completions`（`stream=true`）流式计时，经 SSH 隧道连到设备
  `127.0.0.1:11435`（`OLLAMA_NUM_PARALLEL=1`、`OLLAMA_KEEP_ALIVE=30m`，模型已预热 = warm）。
- state 快照：`load`（2.22–3.07，`sysctl -n vm.loadavg`）与 `network_rtt_ms`（3–72，沙盒→设备 RTT）真实采集；
  `thermal_headroom`/`battery_pct` 为 null（Mac 桌面端无电池、无 sudo powermetrics 数值）。

## 覆盖

仅 **d0** 可达并回填 `device_model_table.json`（`d0/m0/q4km` → `nominal`）。
**d1（synco）/ d2（admin）窗口内不可达**（ping 失败、SSH 22 端口关闭），保持 `placeholder`，未编造数值。

## 复现

```bash
python upstream/capture_latency.py --config validation/capture_latency_config.json \
    --output validation/latency_samples.jsonl
python latency_backfill.py --samples validation/latency_samples.jsonl \
    --output-bank validation/latency_bank.jsonl --update-table
```

`t9_latency_capture_d0.json` 含 6 个原始样点（`samples`，含时间/endpoint/device/model/deployment/ttft/itl/total/
state 快照）+ 6 条过 `device_schema.json` 的 `device_bank_rows`（`latency_measured=true`、`latency_kind=wall_s`、
`seconds`、`ttft_ms`、`itl_ms`、`state_snapshot`/`deployment_id`/`quant_id` 落位）。
