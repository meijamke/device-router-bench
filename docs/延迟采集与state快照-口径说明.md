# T9 真机延迟采集 + state 快照：口径说明

> 日期：2026-12-25
> 工单：issue #45（T9）。前置已合入：T2 #38（signals/输出规范化）、T3 #39（device_model_table 静态谱）。
> 对齐：`docs/三轴对比-质量成本延迟.md` §3（三分延迟口径）、`docs/延迟能耗静态谱-口径说明.md`（T3 标称谱）。

---

## 0. 诚实状态（如实标注，不编造）

**本仓当前没有真机/采集条件**：`device_model_table.json` 的数值字段仍为 `null` 占位
（`status=placeholder`），EdgeRouter step 行仍 `latency_measured=false`。本工单交付的是：

1. **采集脚本** `upstream/capture_latency.py`（流式测 `ttft_ms`/`itl_ms`/`total` + state 快照，
   采样预算有上限）；
2. **回填脚本** `latency_backfill.py`（采样 → device_bank 实测行 + device_model_table 标称回填）；
3. **schema/adapter 落位**：`state_snapshot` / `itl_ms` / `deployment_id` / `quant_id` 已进
   `device_schema.json`，`edgerouter_adapter.py` 在收到实测延迟时置 `latency_measured=true`；
4. **本口径文档**。

真实数值待真机运行采集脚本后回填；在采到之前，**不编造任何 ttft/itl/state 数值**。

---

## 1. 定位：实测延迟轴 + 状态修正项

- `device_model_table`（T3）只承诺**离线标称**静态谱（`ttft_ms` / `itl_ms_per_tok` / `tps`）。
- 真实运行由 **state 快照修正**：热降频、后台负载 → 延迟上调；电量低 → 切省电档。
  本工单把「实测延迟 + state 快照」采回来，落在 **step 行**（`seconds`/`latency_ms`/`ttft_ms`/
  `itl_ms` + `state_snapshot`），并把聚合的**标称值**回填进 `device_model_table`（置 `nominal`）。

「标称 ≠ 实测」的区分保持 T3 不变：实测进 step 行，标称进静态谱表。

---

## 2. 采集脚本 `upstream/capture_latency.py`

对每个 `(device_id, model_id, deployment_id)` 端点，向真实推理引擎（默认 Ollama OpenAI
兼容 `/v1/chat/completions`，`stream=true`）发固定探针 prompt，流式读逐 token 到达时刻：

| 量 | 定义 |
|---|---|
| `ttft_ms` | 提交 → 第一个内容 token（含排队 + prefill + 网络） |
| `itl_ms` | token 间平均时延（单 token 时为 `null`） |
| `total_ms` | 提交 → 最后一个 token（端到端） |
| `n_tokens` | 输出 token 数（按内容 chunk 计） |
| `state_snapshot` | 在线状态快照（见 §3） |

- **采样预算有上限（防 R1 失控）**：`--max-samples-per-endpoint`（默认 20）与
  `--max-total-samples`（默认 100）两个硬上限，脚本任何情况下不超限。
- **state 探针**：默认全 `null`（未采集）；真机在配置 `state_probes` 挂 subprocess 命令，
  失败/未配置 → `null`，不编造。
- 采集端（`upstream/`）允许真实设备名/IP/模型名；示例配置见
  `upstream/capture_latency_config.example.json`。

## 3. `state_snapshot` 语义（延迟修正项）

schema 新增可选 `state_snapshot` 对象，四个命名字段均 `number | null`（`null` = 未采集）：

| 字段 | 含义 |
|---|---|
| `thermal_headroom` | 热降频余量（°C，低于降频阈值的余量） |
| `battery_pct` | 电量百分比 0-100 |
| `load` | 归一化负载 0-1（CPU/GPU 占用，时变修正项） |
| `network_rtt_ms` | 网络往返时延 ms |

与同行的 `latency_ms`/`ttft_ms`/`itl_ms` 同处一行 → **延迟与状态关联可查**。设备差异允许
额外探针字段（schema `additionalProperties: true`）。

## 4. 回填脚本 `latency_backfill.py`

消费采集采样 JSONL，做两件事：

1. **回填 device_bank 行（实测）**：每条采样 → 一条 step 行，`latency_measured=true`、
   `seconds=total_ms/1000`、`latency_ms=total_ms`、`ttft_ms`/`itl_ms`、`state_snapshot`、
   `deployment_id`/`quant_id` 落位（`benchmark=latency_probe`、`scenario_id` 可配）。
2. **回填 device_model_table 标称（T3 口径）**：按 `(device, model, deployment)` 聚合，
   `ttft_ms=中位数(ttft_ms)`、`itl_ms_per_tok=中位数(itl_ms)`、`tps=1000/itl_ms_per_tok`；
   `ttft_ms` 与 `itl_ms_per_tok` **两者齐备**才置 `status=nominal`。

**不编造红线**：缺失/负值/非数值采样直接 `ValueError` 拒绝；只回填采样确实覆盖且已在表里
的条目；未采样条目保持 `status=placeholder`；单 token 采样（`itl_ms=null`）不置 `nominal`。

```bash
# 真机采（在目标设备上，预算有上限）
python upstream/capture_latency.py --config upstream/capture_latency_config.json \
  --output results/latency_samples.jsonl --max-samples-per-endpoint 20 --max-total-samples 100

# 回填 device_bank 实测行 + 标称谱（--dry-run 先预览）
python latency_backfill.py --samples results/latency_samples.jsonl \
  --output-bank results/latency_bank.jsonl --update-table --dry-run
python latency_backfill.py --samples results/latency_samples.jsonl \
  --output-bank results/latency_bank.jsonl --update-table
```

## 5. 数据契约

- **输入**：采集采样 JSONL（`upstream/capture_latency.py` 输出，含 `ttft_ms`/`itl_ms`/
  `total_ms`/`n_tokens`/`state_snapshot`/`deployment_id`/`quant_id`）。
- **输出**：① device_bank step 行（实测延迟 + state 快照）；② device_model_table 标称回填
  （`status=nominal`）。

## 6. 验收对照

| 验收标准 | 落点 |
|---|---|
| 真实 ttft/itl 采回，`latency_measured=true` 覆盖采样端点 | `capture_latency.py` 流式测量 + `latency_backfill.py` 回填 step 行 `latency_measured=true`；`edgerouter_adapter.py` 收到实测字段置 `true` |
| state 快照字段落位，延迟与状态关联可查 | `device_schema.json` 新增 `state_snapshot`（4 字段）+ `itl_ms`，与延迟同处一行 |
| 采样预算有上限（防 R1 失控） | `capture_latency.py` 的 `--max-samples-per-endpoint` / `--max-total-samples` 硬上限 |
