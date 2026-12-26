# cost_model 统一折算 + 两行记账（模型成本 vs router_overhead）

> 日期：2026-12-25（P0-2 成本轴补全更新 2026-12-26）
> 工单：T4（issue #40，`docs/端侧统一评测-风险登记.md` 工单映射 T4）；P0-2（issue #65：真实云价 + 设备摊销/电价假设 → CostSave/帕累托）。
> 对齐：`docs/LLMRouterBench经验-端侧统一评测.md` C.2(4) / B.3 的成本契约 + Top 建议 4（两行记账）；
> `docs/横向可比性审视.md` §5.4 工单 ③ 的成本部分；`docs/评估12算法-缺口审视.md` G8/G9；`docs/对话查漏补缺-2026-12-25.md` P0（成本口径漏 router_overhead）。
> 落地代码：`cost_model.py`；配置：`models.json`（`price_usd_per_mtok_in/out`）/ `devices.json`（`amort_usd_per_s`、`wh_per_s`）；单测：`tests/test_cost_model.py`。

---

## 0. 一句话结论

**成本 = 模型成本 + router_overhead 两行分开记；上云步折算 API $，端侧步折算「设备摊销 + 电费」；无法折算 $ 的 8 种口径如实标「相对值」不入主前沿；CostSave 必须先扣 router_overhead 再画帕累托，否则「路由优势」虚高。**

---

## 1. 统一折算公式（`cost_model.py`）

```
cost(step) = is_cloud
  ? tokens_in/1M × price_usd_per_mtok_in + tokens_out/1M × price_usd_per_mtok_out   # 上云步：API $（输入/输出分开）
  : amort_usd_per_s × seconds + wh_per_s × seconds                                    # 端侧步：设备摊销 + 电费
```

| 分支 | 量 | 来源 | 单位 | 当前状态（P0-2 后） |
|---|---|---|---|---|
| 上云步 | `price_usd_per_mtok_in` | `models.json` | USD / 百万 token | **真实官方价**：m0（DeepSeek-V4.1-Flash）输入 $0.15/输出 $0.6（off-peak cache-miss）；m1/m2（Qwen2.5 7B/32B）已下架 → **null** |
| 上云步 | `price_usd_per_mtok_out` | `models.json` | USD / 百万 token | 同上（输出价，peak=2× off-peak，见 `models.json.price_details`） |
| 上云步 | `tokens_in` / `tokens_out` | answer_table 的 `tokens_in` / `tokens_out`（T1） | token | 已回填（`perstep/perquery/persubtask_align.join_answer_table`） |
| 端侧步 | `amort_usd_per_s` | `devices.json`（设备摊销单价） | USD / 秒 | **可配置假设**（标 `assumption: true`，公式见下） |
| 端侧步 | `wh_per_s` | `devices.json`（电费单价 = 电价 $/kWh × 功耗 kW ÷ 3600） | USD / 秒 | **可配置假设**（标 `assumption: true`） |
| 端侧步 | `seconds` | step 行 `seconds`（端到端延迟） | 秒 | 已有（合成行当前占位 `0.0`、`latency_measured=false`） |

**端侧假设公式（devices.json `_assumptions.formulas`，无真机数据，全部标 assumption）**：

```
amort_usd_per_s = device_cost_usd / (lifespan_years × 365.25 × 24 × 3600 × utilization)
wh_per_s        = power_w / 1000 × electricity_usd_per_kwh / 3600
```

默认假设：`lifespan_years=3`、`utilization=1.0`、`electricity_usd_per_kwh=$0.12`；硬件三类
（edge-small $800/150W、edge-gpu $3000/350W、compute-node $8000/600W）。敏感范围：电价
$0.06–0.30/kWh、年限 2–5 年、利用率 0.5–1.0 → amort+wh 约 0.5×–3× 基准，量级 ~1e-5 $/s，
不影响结论方向（端侧 $/s 远低于云 token 成本量级）。

> `cost_model[model_id|device_id] = { price_usd_per_mtok_in, price_usd_per_mtok_out | amort_usd_per_s, wh_per_s }`
> 由 `cost_model.load_cost_model()` 从 `models.json` + `devices.json` 派生（`m?` 键 → 云侧单价（输入/输出），
> `d?` 键 → 端侧摊销/电费；命名空间不重叠，放同一 dict）。未定价（m1/m2 已下架）→ None，不编造。

---

## 2. 两行记账（模型成本 vs router_overhead）

```
net_cost(step) = model_cost(step) + router_overhead(step)
```

| 行 | 含义 | `cost_model.py` | 落位 |
|---|---|---|---|
| **模型成本** | 模型回答本身的成本（上云 = API $；端侧 = 摊销 + 电费） | `model_cost_usd(step)` | 由 `cost(step)` 公式算 |
| **router_overhead** | 路由决策自身开销（决策的 token / 延迟 / 算力） | `router_overhead_usd(step)` | answer_table 契约新增字段 |

### 2.1 router_overhead 落位字段（验收 ②）

answer_table 契约（T1 落地）**新增 `router_overhead` 字段**，其值为路由决策自身开销折算后的 $
（含决策 token / 延迟 / 算力；三者是 router_overhead 的**构成**，落位时统一折算成 $）：

```
answer_table[prefix_id][model_id] = {
  correct, tokens_in, tokens_out,
  router_overhead_usd,   # ← T4 新增：路由决策自身开销（$），CostSave 先扣
}
```

本仓在 step 行/answer_table 单元格上接受两种形态（`cost_model.router_overhead_usd` 读取）：

- 扁平：`"router_overhead_usd": 0.00012`；
- dict（带诊断）：`"router_overhead": {"usd": 0.00012, "tokens": 32, "seconds": 0.0005}`。

**未记录 = None（不假设为 0）**：调用方如实标「未记」，而不是把「没扣开销」当成「省了」。

> P0-3（issue #66）落地了「实际记账」：每个路由算法的决策自身开销（决策时间 ms / token /
> 调用次数 + status + 来源）登记在 `router_overhead.json`，折算算子与 harness 集成见
> `docs/router_overhead-实际记账.md`。本文的 per-step ``router_overhead_usd`` 契约仍成立；
> 当 step 行未落位时，`harness/runner.cost_metrics` 回退到登记表折算的 per-decision 开销
> 扣进 CostSave。

### 2.2 CostSave 先扣再画前沿（验收 ②）

```
cost_save_net(gross_model_saving, router_overhead) = 成本(target) − 成本(actual) − router_overhead
```

- `gross_model_saving` = `token_cost(target) − token_cost(actual)`（P0-2 起用真实 token 成本：
  answer_table `tokens_in/out` × 云价，`cost_model.model_token_cost_usd` / `cost_model.cheapest_correct_model`
  选 target；取代占位标量 `score.cost_save`）；
- `router_overhead` = `cost_model.router_overhead_usd(step)`；
- 任一为 None → 返回 None（不算、不猜），**避免把「未扣 router 开销」当成「省了」**。

**P0-2 如实说明**：仅 m0 有真实价（m1/m2=Qwen2.5 系列已下架 → null）→ gross CostSave 多为 0 或 None
（target 也是 m0，无可比的更便宜替代）；net CostSave 需先扣 `router_overhead`，合成行未记 → 暂缺失。
**不得**据此夸大「路由省钱」。

T5（统一 harness + 组内帕累托）画前沿前必须套用该算子：`cost_save_net(score.cost_save(step), router_overhead)`。
否则 CostSave 只记模型成本差、不计路由自身开销，帕累托上的「路由优势」会虚高（Eval-Escalation 的
5 种自欺之一，`docs/对话查漏补缺-2026-12-25.md` P0）。

---

## 3. 8 种成本口径 → $ 折算判定（验收 ③）

12 篇 baseline 的成本口径共 **8 种**（`docs/评估12算法-缺口审视.md` G8）。`cost_model.COST_DIMENSIONS`
逐口径判定能否折算进 $ 主轴：

| 口径 | 单位 | 能否折算 $ | 处理 |
|---|---|---|---|
| **$-token** | USD/token | ✅ 直接 | 进 $ 主轴（本仓 `price_usd_per_mtok_in/out`，输入/输出分开） |
| **USD-query** | USD/query | ✅ 直接 | 进 $ 主轴（HybridInfer） |
| **GPU-hours** | GPU·h | ✅ 补单价 | 有 GPU 租赁价（$/h）可折算，需补单价 |
| **GPU-seconds** | GPU·s | ✅ 补单价 | 有 GPU 租赁价（$/s）可折算（BABR 的 A10 按 $0.203/h） |
| **占比** | 无量纲 | ❌ 相对值 | 不入主前沿（Hybrid-LLM） |
| **云调用次数** | 次 | ❌ 相对值 | 不入主前沿（Hera RL 成本） |
| **激活参数×token** | param·token | ❌ 相对值 | 算力非货币，不入主前沿（ConsRoute） |
| **κ** | 无量纲 | ❌ 相对值 | 抽象边际成本 gate 参数，不入主前沿（Feasibility-Condition） |

- 4 种可折算进 $ 主轴（`cost_model.dollar_convertible_dimensions()`）：`$-token` / `USD-query`（直接）、
  `GPU-hours` / `GPU-seconds`（补 GPU 租赁单价后）。
- 4 种标「相对值」不入主前沿（`cost_model.relative_dimensions()`）：`占比` / `云调用次数` /
  `激活参数×token` / `κ`。

> 与 `docs/横向可比性审视.md` C3 一致：货币 $ 为主轴，算力（GPU-seconds/FLOPs）与能耗（Wh）并列
> 第二/第三轴；无法折算 $ 的如实标「相对值」不入主前沿（G8）。

---

## 4. 数据契约与文件范围

| 文件 | 变更 |
|---|---|
| `cost_model.py` | **新增**：统一折算 + 两行记账 + 8 口径目录 + `cost_save_net` 算子；P0-2 增 `amort_usd_per_s`/`wh_per_s`/`model_token_cost_usd`/`cheapest_correct_model` + 输入/输出分开 |
| `devices.json` | 每设备回填 `amort_usd_per_s` / `wh_per_s`（可配置假设，标 `assumption: true`）+ `_assumptions` 公式/默认值/敏感范围 |
| `models.json` | `price_usd_per_mtok` → `price_usd_per_mtok_in` / `price_usd_per_mtok_out`（m0 真实官方价 + 溯源；m1/m2 已下架 → null + 说明） |
| `constants.py` / `score.py` | `price_in_map`/`price_out_map` + 代表性 `price_map`（输出占比加权，仅标量排序）；`label_target_model` 处理未定价（无穷贵） |
| `harness/runner.py` / `*_align.py` | `cost_metrics` 用真实 token 成本算 model_cost/gross CostSave；join 回填 `tokens_in/out` + `target_*` |
| `tests/test_cost_model.py` 等 | **更新/新增**：输入/输出分开 + 端侧假设公式 + 真实 token 成本算子 + 未定价边界 |
| `docs/cost-model-统一折算与两行记账.md` | 本文档 |

**不动的文件**：`score.py` 的 `cost_save`（「模型成本差」gross 标量算子，保留作代表性排序回退，净算子在
`cost_model.cost_save_net`）。

---

## 5. 验收对照

- [x] **回填真实单价或明确标注仍为占位**：`price_usd_per_mtok_in/out` 已回填 m0 真实官方价（DeepSeek
  API 定价页，URL+抓取日期在 `models.json`），m1/m2（Qwen2.5 系列）已下架 → null 并说明不编造；
  `amort_usd_per_s`/`wh_per_s` 回填可配置假设（公式 + 默认值 + 敏感范围，标 `assumption: true`）。
- [x] **`router_overhead` 有落位字段 + CostSave 先扣再画前沿**：answer_table 契约增 `router_overhead_usd`
  字段（§2.1）；`cost_model.cost_save_net` 实现「先扣 router 开销」算子（§2.2）。
- [x] **8 种口径无法折算 $ 的标「相对值」不入主前沿**：`cost_model.COST_DIMENSIONS` + `relative_dimensions()`
  （§3），4 种相对值口径明确不入主前沿。
- [x] **routeability 门禁**：仍 not-routeable（headroom≈0.042 < 0.05）→ 结果只报成本轴数值与假设，不声称
  leaderboard 结论（见 `results/perstep_align.md` / `perquery_align.md` / `persubtask_align.md`）。

> 依赖说明（工单原文）：本工单「先定模型」；CostSave 真正算数依赖 T1 的 answer_table（token 计费 +
> `router_overhead_usd` 落位），帕累托绘制依赖 T5 的 harness。T4 只交付成本模型定义 + 字段回填 +
> 扣减算子，不含 harness/前沿绘制。
