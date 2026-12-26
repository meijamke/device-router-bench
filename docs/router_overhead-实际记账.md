# router_overhead 实际记账：测/录每算法决策自身开销 → 扣进 CostSave（P0-3）

> 日期：2026-12-26
> 工单：issue #66「[P0-3] router_overhead 实际记账：测/录每算法决策自身开销 → 扣进 CostSave」。
> 落地代码：`router_overhead.json`（登记表）、`router_overhead.py`（折算算子）、
> `benchmarks/bench_router_overhead.py`（可复跑计时脚本）、`harness/runner.py`（CostSave
> 先扣 + gross/net contrast）、`harness/table.py` + 三份 align 报告（模型成本 / overhead / net 三列）。
> 单测：`tests/test_router_overhead.py`（14 例）。
> 对齐：`docs/对话查漏补缺-2026-12-25.md` P0（成本口径漏 router_overhead）、
> `docs/cost-model-统一折算与两行记账.md` §2（两行记账 + CostSave 先扣）。

---

## 0. 一句话结论

**每个路由算法的「决策自身开销」已登记进唯一配置 `router_overhead.json`（决策时间 ms /
决策 token / 调用次数 + status + 来源），harness 把 CostSave 先扣 router_overhead 再判
「省没省」（gross → net 的 contrast 直接并列在报告里）；有公开数字的注明来源（AgentRouter
score 前向 0.095–0.134ms），无实测的标 `unknown`、不编造；折算 $ 的单价（决策算力单价 /
决策 LLM 单价）当前 null = 未定价占位，待回填后进 $ 主轴。**

---

## 1. 为什么（成本口径漏了「路由自身开销」）

`docs/对话查漏补缺-2026-12-25.md` P0：CostSave/帕累托若只记「模型成本差」、不扣路由
**决策自身的开销**（决策的 token / 延迟 / 算力），「路由有增益」的结论会**虚高**——
这是 Eval-Escalation 的 5 种自欺之一。

T4（`cost_model.py`）已定「两行记账」契约：`net_cost = model_cost + router_overhead`，
并实现 `cost_save_net(gross, overhead) = 模型成本差 − router_overhead`。但此前 T8/T12
报告里 `router_overhead` 全为「缺失/占位」——**没有把每个算法的决策开销实际登记进去**。
本工单补上这块：登记 → 折算 → 扣进 CostSave → 报告显示 + contrast。

---

## 2. 登记表（`router_overhead.json`，唯一登记处）

三要素（issue #66 第 1 条）：**决策时间（ms）/ token / 调用次数** → 折算 $。

| 字段 | 含义 |
|---|---|
| `decision_time_ms` | 单次路由决策自身耗时（ms）。number=单点；`{lo,hi}`=公开区间；null=unknown |
| `decision_tokens` | 单次决策消耗的 token（仅决策本身走 LLM/编码器时）；null=未量化 |
| `calls` | 一次决策内部的子判定次数（cascade/defer 可变）；null=阶段数可变未量化 |
| `status` | `public`（公开论文实测，注明来源）/ `measured`（本机 benchmark 实测）/ `unknown`（不编造） |
| `source` / `note` | 数字来源 + 决策机制/折算口径 |

10 个算法登记现状（per-step 4 + per-query 4 + per-subtask 2）：

| 算法 | 决策机制 | decision_time_ms | status | source |
|---|---|---|---|---|
| Hera | 500M Transformer StateEncoder → 二值 device/cloud | unknown | unknown | 论文未给决策时延 |
| **AgentRouter** | 两层排序：候选 score 前向 → rank-1 | **0.095–0.134ms** | **public** | 转引自 baseline-papers/BENCHMARKS.md §2.2 |
| EdgeRouter | pick-one（+fallback）设备路由 | unknown | unknown | 无公开数字（本仓 seconds 亦占位） |
| BABR | 多阶段 cascade commit/continue/defer | unknown | unknown | A10 等值 GPU-seconds（$0.203/h）非决策时延 |
| Hybrid-LLM | DeBERTa-v3-large + BART 编码 → 阈值门 | unknown | unknown | 论文 §4.4 仅称可忽略、未给时延 |
| Self-REF | `<CN>/<UN>` 置信 token（logprobs）→ 三态 | unknown | unknown | 无公开数字 |
| ConsRoute | DLM prefill `[EOS]` 隐状态 + MLP → tier | unknown | unknown | 成本口径为激活参数×token（算力） |
| HybridInfer | 离线表格 Q-learning（15×3 查表）→ tier | unknown | unknown | 官方码 404、无法二次核实 |
| RSI-Router | 子任务预测 → large/small | unknown | unknown | 无公开数字 |
| Delegent | 确定性角色映射（非 learned） | unknown | unknown | BM25 检索可实测但未量化 |

> Pro-Router（per-request singleton）verifier **2–3ms** 是公开数字，但**不在本工单的 10 个
> 算法清单内**（issue #66 只列 per-step/per-query/per-subtask），此处仅作参考引用。

**不编造**：9/10 算法无公开决策时延 → 如实标 `unknown`，不臆造数字。这是本工单与「把
缺项填个假数」的关键区别。

---

## 3. 折算 $（`router_overhead.py`）

```
overhead_usd = compute_price_usd_per_s × (decision_time_ms/1000) × calls
             + decision_price_usd_per_mtok × decision_tokens/1e6
```

- **决策时间项**：只有「时间单点 + 决策算力单价」均可得才折算；公开区间（lo<hi）不折叠
  成单点 → `overhead_usd` 返回 None、`overhead_usd_range` 给 `(lo,hi)` 敏感区间（不假装精确）。
- **token 项**：只有「决策 token + 决策 LLM 单价」均可得才折算。
- **全部项无法折算 → None**（不假设为 0），把「没扣开销」和「省了」分开。

当前 `compute_price_usd_per_s` / `decision_price_usd_per_mtok` 均为 **null = 未定价占位**
（与 `devices.json` 的 `amort_usd_per_s`/`wh_per_s`、`models.json` 的 `price_usd_per_mtok`
同构），故 `overhead_usd` 现返回 None，报告如实标「未定价」。

---

## 4. harness：CostSave 先扣 + 报告三列 + contrast

`harness/runner.cost_metrics(rows, cm, overhead_usd)`：

- `model_cost_mean` = 模型成本（上云 API $ / 端侧摊销+电费）。
- `router_overhead` = per-decision 决策开销（step 行未落位时回退到登记表折算的
  `overhead_usd`；per-step/per-query/per-subtask 单元里一次决策 = 一步）。
- `net_cost_mean` = 模型成本 + router_overhead。
- `cost_save_gross_mean` = **未扣** router_overhead 的模型成本节约（`score.cost_save`）。
- `cost_save_net_mean` = **先扣** router_overhead 的净节约（`cost_model.cost_save_net`）。
- **gross → net 并列 = 「扣 vs 不扣」的 contrast**。

报告（`harness/table.py` 与三份 align 报告）现在按「**模型成本 / router_overhead / net**」
三列显示；router_overhead 列显示「决策时间 ms + status + $（若已定价）」；并附一张
「gross CostSave（未扣）→ net CostSave（已扣）」contrast 表。

> 当前占位价 → 三列与 contrast 的数值均为「缺失/未定价/unknown」（如实标注），但
> **机制已落地**：`tests/test_router_overhead.py::test_cost_metrics_gross_vs_net_contrast`
> 用真实成本模型验证了 gross=0.8 → net=0.5（扣 0.3 overhead）的完整链路。真实单价回填后，
> 同一机制直接出数。

---

## 5. 本机计时 benchmark（issue #66 第 2 条）

`benchmarks/bench_router_overhead.py`（`python -m benchmarks.bench_router_overhead`）：
可复跑、纯标准库、固定 seed。对**本仓现有**决策函数计时（`time.perf_counter_ns`，多批
取 median/p95）。

⚠️ **诚实边界**：本仓**不含** AgentRouter/EdgeRouter 论文的真实 score 前向实现（它们在
外部仓），故计时对象是**结构替身**（与 `perstep_align.synthetic_perstep_rows` 同构的确定性
决策逻辑）+ adapter `convert_step`。结构替身的计时结果**不冒充**论文 score；登记表的
`status` 才是权威值。真实 score 前向接入本仓后，把 `BENCH_CASES` 里的替身换成真函数即可
得 `measured` 数字。

结果见 `results/router_overhead_bench.{json,md}`。

---

## 6. 文件范围

| 文件 | 变更 |
|---|---|
| `router_overhead.json` | **新增**：10 算法决策开销登记表 + 折算单价（null 占位） |
| `router_overhead.py` | **新增**：load/profile/折算 $/summary/format（纯函数、零硬编码） |
| `benchmarks/bench_router_overhead.py` | **新增**：可复跑本机计时脚手架 |
| `harness/runner.py` | `cost_metrics` 增 `overhead_usd` + `cost_save_gross_mean`；`evaluate_algorithm` 增 `overhead` 摘要 |
| `harness/table.py` | 成本单元格改「模型/overhead/net」+ gross→net CostSave |
| `perstep_align.py` / `perquery_align.py` / `persubtask_align.py` | 报告三列 + contrast 表 |
| `tests/test_router_overhead.py` | **新增**：14 例（登记/折算/先扣/contrast/计时） |
| `results/*.md` / `*.json` | 三份 align 报告重生成 + `router_overhead_bench.*` |

**不动的文件**：`device_schema.json`（step 行契约；`router_overhead` 属 per-algorithm
登记 + answer_table 契约，非 step 行 schema，见 T4 文档）、`cost_model.py`（其
`router_overhead_usd`/`cost_save_net` 是 per-step 算子，保持不变，净算子复用）、
`adapters/`（adapter 只产出 device_bank 行，决策开销登记在配置层，不进 adapter）。

---

## 7. 验收对照（issue #66）

| 验收 | 落点 |
|---|---|
| 10 算法登记 router_overhead（时间/token/调用 → $）+ 来源/unknown | `router_overhead.json` §2 |
| 可实测：可复跑 benchmark 脚本（至少 AgentRouter/EdgeRouter score） | `benchmarks/bench_router_overhead.py` §5（结构替身 + 诚实边界） |
| harness：CostSave 先扣 + 报告「模型成本/overhead/net」+ contrast | `harness/runner.py` + `harness/table.py` + align 报告 §4 |
| 产物 docs + results + tests | 本文档 + `results/` + `tests/test_router_overhead.py` |
