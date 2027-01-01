# DeviceRouterBench — 设备级 step routing 数据集 + 两层分析

## 核心抽象：模型 / 设备 / 端点 三层

| 层 | 含义 | 承载维度 |
|---|---|---|
| **model** | 具体模型（强/弱） | 能力 + 成本 |
| **device** | 物理设备 | 位置（延迟/负载/在线） |
| **endpoint** | (设备, 模型) | 路由器每步真正选的目标 |

## 统一数据 + 两层分析（不是二选一）

**同一份 step-level 数据，永远记录完整的观测**（每步路由到哪台设备 + 用了哪个模型 + 耗时 + 前缀）。
在这份数据之上，叠**两层分析**：

### 第 1 层：设备×模型观测分析（**任何场景都做，是地基**）
- 路由到哪台设备 + 哪个模型、时序、负载、设备占比、**每 agent 各设备上各模型累计耗时**。
- 同模型时（每设备单模型）退化为"每 agent 各设备耗时"；异模型时精确到 (设备, 模型)。
- 本质：看**位置/调度**质量 + 每个 (设备,模型) 端点承担了多少调用与时间。

### 第 2 层：capability 打分（**异模型时叠加，是增强**）
- `target_model` = 最便宜且够用的模型（降级验证）。
- RowPass / TrajPass / CostSave = 评"模型选得对不对、省没省"。
- 只有模型间有正确率差异时才成立。

**关系**：第 1 层**总是输出**；第 2 层在"模型维度存在差异"时**额外出**。两者不是替代，是**同一数据的两个视角**：
- 设备维度 → 调度/负载好不好（始终有意义）。
- 模型维度 → 能力选择对不对（异模型才有意义）。

## 配置（三层，解耦）

```
models.json    : [{model_id, capability, price_usd_per_mtok_in/out, label?, 价溯源?}]   ← 能力/成本（云侧单价，输入/输出分开）
devices.json   : [{device_id, label?, uuid?, legacy_name?, amort_usd_per_s?, wh_per_s?}]  ← 纯位置 + 端侧成本（摊销/电费，可配置假设）
endpoints.json : [{endpoint_id, device_id, model_id, deployment_ids?}]  ← 设备挂哪些模型（+可选延迟/能耗谱挂载）
scenarios.json : [{scenario_id, eligible_endpoint_ids}]                 ← eligible 端点集（N≥1 可变，N=1 是退化基线）
device_model_table.json : [{device_id, model_id, deployment_id, ...}]   ← 延迟/能耗静态谱（标称，待 T9/T10 回填）
```

### 成本模型（T4：统一折算 + 两行记账）

`cost_model.py` 定义统一成本折算与两行记账，见
[`docs/cost-model-统一折算与两行记账.md`](docs/cost-model-统一折算与两行记账.md)：

- 上云步 = `tokens_in/1M × price_usd_per_mtok_in + tokens_out/1M × price_usd_per_mtok_out`；
  端侧步 = `(amort_usd_per_s + wh_per_s) × seconds`。
- 两行记账：`模型成本`（`model_cost_usd`）与 `router_overhead`（`router_overhead_usd`，路由决策自身开销）
  分开记；CostSave 先扣 `router_overhead` 再画帕累托（`cost_save_net`），否则「路由优势」虚高。
- 12 篇 baseline 的 8 种成本口径按 $ 折算判定：`$-token`/`USD-query` 直接、`GPU-hours`/`GPU-seconds`
  补单价可折算；`占比`/`云调用次数`/`激活参数×token`/`κ` 标「相对值」不入主前沿。
- P0-2 起：`price_usd_per_mtok_in/out` 为真实官方价（m0=DeepSeek-V4.1-Flash；m1/m2=Qwen2.5 系列已下架 → null，
  溯源见 `models.json`）；`amort_usd_per_s`/`wh_per_s` 为可配置假设（公式/默认值/敏感范围见 `devices.json`）。

### 统一注册（算法适配，配置驱动）

根配置是**唯一登记处**，各路由算法（per-step / per-query / per-subtask）的全套映射都在这里
成立（W5 统一注册）：

| 算法（单元） | 设备抽象 id | 模型抽象 id | 端点（`endpoints.json`） | 场景 | 观测名 → 抽象 id 的映射 |
|---|---|---|---|---|---|
| EdgeRouter / PAIR（per-step，同模型） | `d0/d1/d2` | `m0`（唯一） | `e0/e1/e2` | `s0..s3` | `adapters/edgerouter_map.json` |
| AgentRouter（per-step，异模型） | `d3/d4/d5` | `m1`弱 / `m2`中 / `m0`强 / `m3`MoA 复合 | `e3/e4/e5` | `s4` | `adapters/agentrouter_map.json` |
| Hera（per-step，二值） | `d6` | `m1`（cloud 无端点） | `e6` | `s5` | `adapters/hera_map.json` |
| BABR（per-step，cascade+defer） | `d7` | `m1/m2/m0` | `e7/e8/e9` | `s6` | `adapters/babr_map.json` |
| Hybrid-LLM（per-query，阈值门） | `d8` | `m1`small / `m0`large | `e10/e11` | `s7` | `adapters/hybrid_llm_map.json` |
| Self-REF（per-query，三态+abstain） | `d9` | `m1`（cloud/abstain 折算） | `e12` | `s8` | `adapters/self_ref_map.json` |
| ConsRoute（per-query，三层 tier） | `d10` | `m1/m2`（cloud 无端点） | `e13/e14` | `s9` | `adapters/consroute_map.json` |
| HybridInfer（per-query，三层 tier） | `d11` | `m1/m2`（cloud 无端点） | `e15/e16` | `s10` | `adapters/hybridinfer_map.json` |
| RSI-Router（per-subtask，learned） | `d12` | `m0`large / `m1`small | `e17/e18` | `s11` | `adapters/rsi_router_map.json` |
| Delegent（per-subtask，harness 委派） | `d13` | `m1`（frontier 折算） | `e19` | `s12` | `adapters/delegent_map.json` |

要点：
- 每个算法的设备抽象 id **解耦**（每个算法独占自己的设备 id），避免同一抽象 id 承载多种语义；
- 每个 `(device_id, model_id)` 组合都必须登记在 `endpoints.json`（契约「合法 endpoint」硬约束）；
- cloud tier / frontier 委派没有 `(device, model)` 端点 → 如实标 `is_cloud=true` + null 设备/模型，
  其选中模型由各组对齐脚本折算为强档 `m0`；
- 解耦红线：具体设备名/画像名只出现在配置层（`label/uuid/legacy_name` 与 adapter map 的「观测名」列），
  adapter 代码零硬编码。

## 数据格式（step-level 行，永远含 device + model）

```
id, benchmark, instance_id, scenario_id, step_index, total_steps,
role, turn, messages(prefix),
device_id(观测), model_id(观测), target_model_id(capability打分时填,否则null),
scheduledOn(UUID), seconds, t0
```

**`seconds` 定义**：单次 LLM 调用的**客户端端到端延迟**（提交请求 → 收到完整响应），
含设备排队 + 模型生成 + 网络往返；**不含**工具执行时间（两次调用之间的 run_command）。
聚合时按 **agent × device × model** 三维累加（一设备多模型时"每设备"不够精确）。

**延迟口径标记**（可选字段，区分口径与实测/估算）：

| 字段 | 含义 |
|---|---|
| `latency_kind` | 口径枚举：`wall_s`（端到端墙钟，实测）/ `model_ms`（单次模型时延，tokens/tps 估算）/ `ttft_ms`（首 token） |
| `latency_measured` | `true`=实测；`false`=估算/占位（如 EdgeRouter 的 `seconds` 当前是占位） |
| `latency_ms` / `ttft_ms` / `itl_ms` | 并行值（与 `seconds` 并存，供 `model_ms`/`ttft_ms` 口径落点；`itl_ms` = token 间时延，T9 采回） |
| `state_snapshot` | 在线状态快照（热降频余量/电量/负载/网络 RTT，延迟修正项，T9 采回；与同行延迟关联） |
| `deployment_id` / `quant_id` | 命中的部署配置 id / 量化档（指向 `device_model_table` 三元组，T9 采回） |

`seconds` 永远是裸的端到端墙钟原始记录；口径与实测/估算由 `latency_kind` + `latency_measured` 标注，
不新增 required、不删改既有字段（旧 `device_bank.jsonl` 仍通过校验）。

**能耗 + 状态快照标记**（可选字段，T10，不新增 required）：

| 字段 | 含义 |
|---|---|
| `energy_j` | 本步真实能耗（J，真机**不插电**实测）；缺省 = 未采集 |
| `deployment_id` | 本步命中的部署配置 id（指向 `device_model_table.json`），把 `energy_j` 关联到 `(device, model, deployment)` |
| `state_snapshot` | `{ thermal_headroom, battery_pct, load, network_rtt_ms }` 热/电量/负载/网络时变快照；子字段 null = 未采 |

标称 ≠ 实测：`energy_j` 实测只落 step 行；`energy_j_per_tok`（每 token 能耗均值）回填
`device_model_table` 作离线标称。口径见 [`docs/真机能耗采集-口径说明.md`](docs/真机能耗采集-口径说明.md)。

## 延迟/能耗静态谱（`device_model_table`）

Top 建议 1 四表之二：离线**标称**静态谱，键 = `(device_id, model_id, deployment_id)`，
`deployment = 量化档(quant_id) + 引擎(engine)`。数值字段（`ttft_ms` / `itl_ms_per_tok` /
`tps` / `energy_j_per_tok` / `peak_mem_gb`）当前为 `null` 占位（`status=placeholder`，
待 T9 真机延迟 / T10 真机能耗采集回填后置 `nominal`）。

- 延迟口径统一 RouterWorld Eq.1：`latency = TTFT + (N−1)·ITL`，实现见
  `constants.latency_ms(ttft_ms, itl_ms_per_tok, n_tokens)`；查表便捷函数
  `constants.nominal_latency_ms(device_id, model_id, deployment_id, n_tokens)`（占位时返回 `None`）。
- **标称 ≠ 实测**：真实运行由 `state` 快照修正（热降频/后台负载 → 延迟上调），实测值在
  step 行；本表只承诺标称、不做时变建模。
- 挂载点：`endpoints.json` 每端点可选 `deployment_ids` 指向本表。

完整口径见 [`docs/延迟能耗静态谱-口径说明.md`](docs/延迟能耗静态谱-口径说明.md)。

## 真机能耗采集（T10，不插电）+ 热/电量/负载快照

真机不插电采 `energy_j`（每步/每 token），随采样一并记录热裕量/电量/负载快照，按
`(device, model, deployment)` 关联并回填 `device_model_table.energy_j_per_tok`。口径对齐
`EVAL_METHODS` §11 HybridInfer「真机不插电」先例：

```bash
# 1) 真机采能耗 + 状态快照（--backend 按平台：power_supply/rapl/nvidia_smi/null）
python upstream/energy_capture.py --backend power_supply --steps steps.jsonl --out energy_samples.jsonl

# 2) 聚合回填 device_model_table.energy_j_per_tok（先 dry-run 预览，确认后 --apply）
python upstream/energy_backfill.py --records energy_samples.jsonl --apply
```

- 采样预算有上限（`max_steps`/`max_tokens`/`max_wall_s`，防 R1）；多 seed + 状态快照 + CI（防 R2）。
- ⚠️ **无真机环境**：`energy_j_per_tok` 保持 `null`/`placeholder`，本仓只交付采集脚本 + 口径 +
  schema 契约，**不编造数值**；真实能耗待有真机时运行回填。
- 完整口径见 [`docs/真机能耗采集-口径说明.md`](docs/真机能耗采集-口径说明.md)。

## 真机延迟采集 + state 快照（T9）

T9 落地「真机三轴·延迟轴」：采真实 `ttft_ms`/`itl_ms`/`total` 替换 EdgeRouter `seconds`
占位，并采 `state_snapshot`（热降频余量/电量/负载/网络 RTT）作延迟修正项。两段式：

```bash
# 1) 真机采（在目标设备上跑，采样预算有上限，防 R1 失控）
python upstream/capture_latency.py --config upstream/capture_latency_config.json \
  --output results/latency_samples.jsonl --max-samples-per-endpoint 20 --max-total-samples 100

# 2) 回填 device_bank 实测行 + device_model_table 标称（--dry-run 先预览）
python latency_backfill.py --samples results/latency_samples.jsonl \
  --output-bank results/latency_bank.jsonl --update-table
```

- **采集脚本** `upstream/capture_latency.py`：流式测 `ttft_ms`/`itl_ms`/`total` + state 快照；
  预算硬上限 `--max-samples-per-endpoint` / `--max-total-samples`；state 探针未配置/失败 → `null`。
- **回填脚本** `latency_backfill.py`：采样 → device_bank 行（`latency_measured=true`）+
  device_model_table 标称（`ttft/itl` 中位数、`tps=1000/itl`，两者齐备才置 `nominal`）；
  缺失/负值采样直接拒绝，**不编造数值**。
- `edgerouter_adapter.py` 收到实测 `ttft_ms`/`itl_ms`/`total_ms` 时置 `latency_measured=true`、
  `seconds=total_ms/1000` 并落位 `state_snapshot`/`deployment_id`/`quant_id`；占位路径保持
  `latency_measured=false`（不冒充实测）。

⚠️ 本仓当前**没有真机/采集条件**：`device_model_table` 数值仍 `null` 占位、EdgeRouter step 行
仍 `latency_measured=false`。脚本 + 口径已交付，真实数值待真机运行后回填，不编造。
完整口径见 [`docs/延迟采集与state快照-口径说明.md`](docs/延迟采集与state快照-口径说明.md)。

## 与 Async-ABCD 的关系

- Async-ABCD = "设备即端点"的历史版（每设备单模型、同模型），是三层抽象的单模型退化。
- DeviceRouterBench 是超集：单模型时只出第 1 层（设备观测），多模型时两层都出。
- 旧数据可映射为"每设备 = 1 model = 1 endpoint"导入，不丢失。

## 约束

- 本仓自包含、与 Async-ABCD / Async-test 无运行时依赖：历史数据已归档在 `data/legacy_pair/`（h-*.json + cases20.txt）；采集脚本副本在 `upstream/`，不读外部路径。
- 每小步改完 git 提交。
- 解耦红线：代码/配置不含具体设备名/型号/组名；model/device/endpoint/场景/路径全走配置。

## 用法（当前：同模型观测）

```bash
# 1) 旧 h-*.json（已内置 data/legacy_pair/）→ step-level 行（legacy PAIR-only：同模型旧数据）
python -m adapters.convert_to_bank --input-dir data/legacy_pair --output device_bank.jsonl

# 2) 设备×模型观测分析（设备占比 / 每 agent×device×model 耗时 / 墙钟）
python analyze.py --bank device_bank.jsonl --out analysis.json
```

输出 `analysis.json` 含：`device_ratio`、`model_ratio`、`agent_device_model_time`、`avg_wall_by_scenario`。

> **PAIR 旧 `device_log` 没有轨迹（messages 为空）**：`h-*.json` 的 `device_log` 每行只有 `role / turn / seconds / t0 / seq / node` 六个字段（无 messages）。**根因**：PAIR 是网关路由（部署在网关上），不在我们的 `sandbox_agent` 里跑 → 它不记录 prompt 前缀，只能拿到路由日志。`convert_to_bank` 取 `messages: r.get("messages") or []` → step 行 `messages` 全是 `[]`。采集期 prefix 补采脚本（原 `collect_prefix_probe.py`）已删除：它无调用方、未接入 convert；PAIR 旧数据无轨迹是网关路由的结构性事实，不是补采能解决的。此路径为 legacy PAIR-only；`device_log` 足以做第 1 层观测（设备占比/耗时/墙钟）。

### 两层分析（第 1 层 + 第 2 层）

```bash
# 第 1 层：设备×模型观测（任何场景都做，地基）
python analyze.py --bank device_bank.jsonl --out analysis.json

# 第 2 层：capability 打分（异模型时叠加）
python score.py --bank device_bank.jsonl
```

- 第 2 层三指标：`RowPass`（单步 `correct == True`）、`TrajPass`（一个 instance 全步通过）、
  `CostSave`（`成本(target_model_id) − 成本(model_id)`，用 `models.json` 的占位价）。
- **两行记账（T4）**：`score.cost_save` 是「模型成本差」gross 算子；净 CostSave 用
  `cost_model.cost_save_net(gross, router_overhead)` 先扣 `router_overhead`（路由决策自身开销）
  再画帕累托，否则「路由优势」虚高（见 `docs/cost-model-统一折算与两行记账.md`）。
- **router_overhead 实际记账（P0-3）**：每个算法（per-step / per-query / per-subtask 共 10 个）
  的决策自身开销（决策时间 ms / token / 调用 + status + 来源）登记在 `router_overhead.json`，
  harness 把 CostSave 先扣 overhead 并并列 gross→net contrast；可复跑本机计时脚本见
  `python -m benchmarks.bench_router_overhead`（见 `docs/router_overhead-实际记账.md`）。
- `target_model_id` 先由降级验证回填：`score.label_target_model`（最便宜且 `correct` 的候选）
  配合 `score.fill_target_model(rows, candidates_by_prefix)`（键 `"instance@step"`；`python score.py --bank ... --candidates <json>` 会自动回填再打分，对应 W5 端到端打通）。
- **同模型退化**：数据里 model 与 target 合并后只唯一一种模型时 `score()` 返回 `None`，不把同模型数据当 capability 打分。

### routeability 门禁 + baseline 集（横比前必过）

横比前先过 routeability 门禁（`headroom = oracle_acc − single_best_acc`，低于阈值判
not-routeable 并停在此处），再报 baseline 集增益（SBS / 随机路由 / always-cloud /
always-edge / Oracle 五个无学习对照，缺一不可）：

```bash
# 先报 routeability 门禁（headroom）→ 再报 baseline 集增益（vs SBS）
# 直接吃 T1 的离线 data/answertable/answer_table.json（{meta, table}），默认按 test split 评测
python baselines.py --answer-table data/answertable/answer_table.json
```

- 输入 `answer_table.json` 支持两种形态：T1 离线文件 `{meta, table}`（默认按 `meta.split.test`
  评测，`--split test|train|all` 可切换），或裸 `{prefix: {模型列: correct|{correct,...}}}`。
  带 quant 维度时列展开为 `model@quant`。`correct ∈ {True, False, None}`，`None` 未判定按未通过处理。
- `--threshold` 是门禁阈值（headroom 低于它判 not-routeable）；`--margin` 是部署边际（MARC：
  headroom ≥ threshold+margin 才部署，见 `routeability.should_deploy`）。
- `--cloud` / `--edge` 覆盖 always-cloud / always-edge 的列（默认取 `answertable/candidates.json`
  的 strong/weak 档，即 `m0@fp16`/`m1@fp16`；无 candidates 时回退 `models.json` 最强/最弱档）。
- 纯函数库：`routeability.audit` / `routeability.should_deploy` / `baselines.baseline_accs`，
  见 [`ARCHITECTURE.md`](ARCHITECTURE.md) §15。

### adapter 契约 + 用法（把路由算法轨迹转成 device_bank 行）

统一接口见 `adapters/contract.py`（`TrajectoryProducerAdapter` Protocol + 5 条硬约束）。
每个算法各自一个 adapter，只产出同一份 `device_bank.jsonl` step 行，不共用一个类继承体系：

```bash
# AgentRouter（device_trajectory.step_to_dict 的 JSONL）
python -m adapters.agentrouter_adapter --input agentrouter_steps.jsonl --output device_bank.jsonl

# EdgeRouter（RoutingDecision + DeviceLogRow + Step 的 JSONL）
python -m adapters.edgerouter_adapter --input edgerouter_steps.jsonl --output device_bank.jsonl

# per-query / per-subtask（T12）：每个算法同样一个 adapter + map
python -m adapters.hybrid_llm_adapter --input hybrid_llm_steps.jsonl --output device_bank.jsonl
python -m adapters.self_ref_adapter  --input self_ref_steps.jsonl  --output device_bank.jsonl
python -m adapters.consroute_adapter --input consroute_steps.jsonl --output device_bank.jsonl
python -m adapters.hybridinfer_adapter --input hybridinfer_steps.jsonl --output device_bank.jsonl
python -m adapters.rsi_router_adapter --input rsi_router_steps.jsonl --output device_bank.jsonl
python -m adapters.delegent_adapter  --input delegent_steps.jsonl  --output device_bank.jsonl
```

### 扩组结构级对齐（T12：per-query 4 + per-subtask 2）

在 T8 per-step 组跑通后，`perquery_align.py` / `persubtask_align.py` 把 per-query 4 算法
与 per-subtask 2 算法在**同一份** `answer_table` 上做结构级对齐（join 统一 judge → 折算 →
routeability 门禁 → 分单元表头 → 组内帕累托 + baseline 对照）：

```bash
python -m perquery_align     # → results/perquery_align.json + .md
python -m persubtask_align   # → results/persubtask_align.json + .md
```

- **Self-REF abstain 折算落地**：拒答步 `correct` 恒 null（无矩阵判定）、refusal 率作诊断轴，
  不进质量分母（`perquery_align.selected_model_of` / `refusal_metrics`）。
- **per-subtask learned vs harness 分开描述、不硬比**：RSI-Router（learned 注入规则跑能力
  上限对照）与 Delegent（harness 确定性角色映射，无路由信号可评）按范式分开叙述。
- cloud tier / frontier 委派折算为强档 `m0`（与组内 pick-one 同轴）；成本轴仍占位
  （云价相对值、端侧摊销/电费 null）→ 帕累托暂缺，待真实单价回填。

### 如何加一个新路由算法

1. **登记配置**：把新算法的设备/模型抽象 id 加进 `models.json`/`devices.json`，其
   `(device_id, model_id)` 组合加进 `endpoints.json`，可路由的端点集加进 `scenarios.json`。
2. **写映射**：新建 `adapters/<alg>_map.json`，把该算法的「观测名 → 抽象 id」写进配置层
   （具体名只在这里出现，不进代码）。
3. **写 adapter**：实现 `TrajectoryProducerAdapter` 的 `convert_step`（观测 → device_bank 行，
   过 `device_schema.json`，cloud/composite 如实标 `is_cloud`/`is_composite` + null 设备/模型）。
4. **验证**：仿照 `tests/test_e2e_smoke.py` 跑通 `adapter → schema → analyze → score`。
5. **入榜**：把产出的 `device_bank.jsonl` 路径加进 harness 的 `--algorithms` 配置即可入榜
   （见下节「统一评测 harness」），无需改 runner/表头代码。

## 统一评测 harness（T5）

一键「跑任意算法 → device_bank → 第 1/2 层 → 组内帕累托 + AIQ/hypervolume + L-DCG →
分单元表头」；新算法只「写 adapter + 产出一份 device_bank 行」即可入榜：

```bash
python -m harness \
  --algorithms '{"agentrouter": {"unit": "per-step", "bank": "results/agentrouter_bank.jsonl"},
                  "edgerouter": {"unit": "per-step", "bank": "results/edgerouter_bank.jsonl"}}' \
  --answer-table data/answertable/answer_table.json \
  --out results/harness.json --report results/harness.md --plot-dir results/plots
```

- **分单元表头（C5）**：per-query / per-step / per-request / per-subtask / per-patch /
  service / theory 各一张表，缺项如实写「缺失/相对值/N/A」，**不做跨单元总排名**。
- **组内帕累托**：非支配点集 + 单值度量 **AIQ**（质量-成本前沿下面积）/ **hypervolume**
  （支配体积）+ 延迟加权 **L-DCG/Acc@1-L**（RouterWorld Eq.3）。
- **成本两行记账**：CostSave 先扣 `router_overhead`（`cost_model.cost_save_net`）再画前沿；
  当前占位价 → 端侧成本如实标「相对值/未定价」，不入真实 $ 主前沿。
- 指标口径 / 数据契约 / 验收对照见 [`docs/harness-统一评测.md`](docs/harness-统一评测.md)；
  代码见 `harness/`（`units` 单元登记、`metrics` 纯度量、`runner` 统一 runner、
  `table` 表头渲染、`plot` 零依赖 SVG）。

## T11 多模型真机采集 + 旧 7960 行降级

- **旧 `device_bank.jsonl`（7960 行）降级为「设备观测底账」**：逐行实测全同模型 `m0` +
  `correct` 缺位 + 无 `s4` 异模型 → 只作第 1 层设备观测，不作质量-成本-延迟闭环依据。
  机器可读登记在 [`data/provenance.json`](data/provenance.json)（`role=ledger`），
  `score.py` CLI 对 ledger bank 显式拒用于第 2 层；证据见
  [`data/device_bank.datacard.md`](data/device_bank.datacard.md)。
- **新采多模型 + correct 非空 + 真实延迟**：`capture/` 采集器（`python -m capture`）在真机
  后端上产出 `results/new_multimodel_bank.jsonl`（登记 `role=quality_loop`）。采样预算有
  硬上限（防 R1 失控）。当前无真机条件 → 交付采集脚本 + 设计，真实数值待真机执行回填，
  不编造数值；见 [`docs/多模型真机采集-设计与预算.md`](docs/多模型真机采集-设计与预算.md)。

## 三轴联合采集（issue #76：同批 run 采 correct + ttft/itl + energy_j + state）

T9（延迟）/ T10（能耗）/ T11（质量）原为三个**分轴**脚本、非同批 run。issue #76 的联合重测补上
「同一批 run 同时记录三轴」的工具链（真机端脚本，允许真实设备名/模型名，解耦红线允许）：

```bash
# 1) 真机端三轴联合采集（SSH 编排；真机窗口内执行，窗口外拒绝）
python scripts/run_joint_capture.py --secrets <本地 device_credentials.json 路径>

# 2) 三轴采样 → device_bank 行 + device_model_table 回填（也可独立跑）
python joint_backfill.py --samples results/joint_samples.jsonl \
    --output-bank results/joint_bank.jsonl --update-table
```

- `upstream/joint_capture.py`：同批采样 `correct`（judge）+ `ttft/itl/total`（流式）+ `energy_j`
  （`sudo -n powermetrics` 整机功耗按时间戳积分，AC 等效、battery null）+ `state` 快照；采样预算硬上限。
- `joint_backfill.py`：采样 → schema-valid `device_bank` 行（三轴同列，含 `served_model`/`capture_tag`）
  + `device_model_table` 标称回填（延迟中位数 + `energy_j_per_tok` 均值 → `status=nominal`，完成 #46 T10）。
- 真实数值待真机网络通路执行后回填，不编造；记录见
  [`docs/真机采集记录-2027-01-01.md`](docs/真机采集记录-2027-01-01.md)。

## answer_table 质量矩阵（T1 地基）

per-step 组共同 workload 的统一质量矩阵（LLMRouterBench「outcome 矩阵」经验的端侧移植，
issue #37）：

```
answer_table[prefix_id][model_id][quant_id] = { correct, tokens_in, tokens_out }
```

- **workload**：TwinRouterBench 静态 track 的 mtRAG(193) + QMSum(145) = **338 prefix**
  （`answertable/workload.py`，下载 + SHA-256 校验、幂等）。
- **列**：候选 `(model, quant)`（`answertable/candidates.json`；quant 是相对 AgentRouter
  answer_table 的新增维度——量化会改变正确率）。
- **`correct` 统一 judge**（`answertable/judge.py`）：有标准答案用 exact-match，算术子集用
  确定性算术打分，开放域（mtRAG/QMSum）用同一个 LLM-judge（固定模型 + 固定 prompt rubric）。
- **防泄漏切分**（`answertable/split.py`）：`split_by_dataset_then_prompt`，同一 conversation
  （mtrag）/ meeting（qmsum）的多条 prefix 同进 train 或 test。

```bash
python -m answertable.workload     # 下载并校验 TwinRouterBench 数据（到仓库外缓存）
python -m answertable.build        # 构建离线 data/answertable/answer_table.json
```

覆盖范围 / judge / 切分 / license 结论见 [`data/answertable/datacard.md`](data/answertable/datacard.md)。
当前离线表的 `correct` 为 `None` 占位（真实正确率需跑分管道采集，见 T8/T11）；结构对齐、
judge、切分、license 已落地。

## 评测纪律（seed 多跑 / 显著性 / license）

- **可复现性 + 显著性**：结果必须 seed 多跑 + 配对 McNemar + bootstrap 置信区间 + train/test 防泄漏，
  缺显著性不下结论；报告顺序 = routeability 门禁 → 一张表 → 帕累托（baseline 含 SBS/Random/always-X）。
  全文见 [`docs/评测纪律-可复现性与显著性.md`](docs/评测纪律-可复现性与显著性.md)。
- **license 逐个核实**：借用 benchmark 的 license/官方仓库逐条记录结论（可/不可/待核实），借数据前必查。
  清单见 [`docs/license核实清单.md`](docs/license核实清单.md)。
- **结果归档 + 依赖冻结**：结果落 `results/<alg>.json`（点估计带 CI + McNemar），归档入库；
  依赖钉死版本（`requirements.txt`）。归档约定见 [`results/README.md`](results/README.md)。

## 测试

```bash
pip install -r requirements-dev.txt
pytest tests
```

- `test_device_schema.py`：`device_bank.jsonl`（7960 行）全量过 `jsonschema.validate`，
  `sample_device_bank.jsonl` 带新字段样例行通过，非法枚举/类型/越界值被拒。
- `test_score.py`：`label_target_model` / RowPass / TrajPass / CostSave / `fill_target_model` + 同模型退化边界。
- `test_agentrouter_adapter.py` / `test_edgerouter_adapter.py`：三类 Selection / 三 action 映射 + 输出行过 schema。
- `test_hera_adapter.py` / `test_babr_adapter.py` / `test_hybrid_llm_adapter.py` /
  `test_self_ref_adapter.py` / `test_consroute_adapter.py` / `test_hybridinfer_adapter.py` /
  `test_rsi_router_adapter.py` / `test_delegent_adapter.py`：各算法决策语义映射（含 Self-REF
  三态 abstain、Delegent 委派）+ 输出行过 schema + 零硬编码（映射可覆盖）。
- `test_perstep_align.py` / `test_perquery_align.py` / `test_persubtask_align.py`：三组结构级
  对齐的折算纯函数 + join + 合成替身 + driver 端到端（含 abstain 折算、learned vs harness 分档）。
- `test_contract_membership.py`：10 个 adapter fixture 输出 + 配置自身引用一致性（设备/模型/端点登记）。
- `test_e2e_smoke.py`：两算法小样 fixtures 跑通 `adapter → schema → analyze → score`（W5 端到端）。
- `test_device_model_table.py`：静态谱覆盖全部端点、`deployment_ids` 挂载一致性、`status` 标记、Eq.1 延迟口径。
- `test_energy_capture.py`：能耗口径（`energy_j_per_token` / `energy_j_from_power_w`）、采样预算上限、功率积分、能耗回填聚合、schema 新增 `energy_j`/`deployment_id`/`state_snapshot`。
- `test_routeability.py`：`to_evals` 归一（裸/cell/quant 三形态）+ `audit`（headroom/判决）+ `should_deploy`（MARC）。
- `test_baselines.py`：SBS/Random/always-cloud/always-edge/Oracle 五 baseline + 报告顺序（先门禁、后增益）。
- `test_router_overhead.py`：P0-3 实际记账（登记表/折算 $/CostSave 先扣 + gross→net contrast/计时脚手架）。

三轴对比口径与结果见 [`docs/三轴对比-质量成本延迟.md`](docs/三轴对比-质量成本延迟.md) 与 [`docs/三轴对比结果.json`](docs/三轴对比结果.json)。