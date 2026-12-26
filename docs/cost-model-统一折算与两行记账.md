# cost_model 统一折算 + 两行记账（模型成本 vs router_overhead）

> 日期：2026-12-25
> 工单：T4（issue #40，`docs/端侧统一评测-风险登记.md` 工单映射 T4）。
> 对齐：`docs/LLMRouterBench经验-端侧统一评测.md` C.2(4) / B.3 的成本契约 + Top 建议 4（两行记账）；
> `docs/横向可比性审视.md` §5.4 工单 ③ 的成本部分；`docs/评估12算法-缺口审视.md` G8/G9；`docs/对话查漏补缺-2026-12-25.md` P0（成本口径漏 router_overhead）。
> 落地代码：`cost_model.py`；配置：`models.json`（`price_usd_per_mtok`）/ `devices.json`（`amort_usd_per_s`、`wh_per_s`）；单测：`tests/test_cost_model.py`。

---

## 0. 一句话结论

**成本 = 模型成本 + router_overhead 两行分开记；上云步折算 API $，端侧步折算「设备摊销 + 电费」；无法折算 $ 的 8 种口径如实标「相对值」不入主前沿；CostSave 必须先扣 router_overhead 再画帕累托，否则「路由优势」虚高。**

---

## 1. 统一折算公式（`cost_model.py`）

```
cost(step) = is_cloud
  ? price_usd_per_mtok × tokens                      # 上云步：API $（云端模型价）
  : amort_usd_per_s × seconds + wh_per_s × seconds   # 端侧步：设备摊销 + 电费
```

| 分支 | 量 | 来源 | 单位 | 当前状态 |
|---|---|---|---|---|
| 上云步 | `price_usd_per_mtok` | `models.json` | USD / 百万 token | **占位相对值**（0.2/0.5/1.0/1.2，非真实价） |
| 上云步 | `tokens` | answer_table 的 `tokens_in + tokens_out`（T1） | token | 待 T1 answer_table 落地 |
| 端侧步 | `amort_usd_per_s` | `devices.json`（设备摊销单价） | USD / 秒 | **null = 未定价占位** |
| 端侧步 | `wh_per_s` | `devices.json`（电费单价 = 电价 $/kWh × 功耗 kW ÷ 3600） | USD / 秒 | **null = 未定价占位** |
| 端侧步 | `seconds` | step 行 `seconds`（端到端延迟） | 秒 | 已有（EdgeRouter 当前占位、`latency_measured=false`） |

**占位如实标注（验收 ①）**：`price_usd_per_mtok` 仍是占位相对值、`amort_usd_per_s`/`wh_per_s` 为
null（未采集真实摊销价/电价）。**不假装已定价**：端侧货币成本当前无法折算 $，如实标「相对值」；
待真实模型单价 + 设备摊销价 + 电价回填（T9/T10/T11 真机采集）后再进 $ 主轴。

> `cost_model[model_id|device_id] = { price_usd_per_mtok | amort_usd_per_s, wh_per_s }`
> 由 `cost_model.load_cost_model()` 从 `models.json` + `devices.json` 派生（`m?` 键 → 云侧单价，
> `d?` 键 → 端侧摊销/电费；命名空间不重叠，放同一 dict）。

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

- `gross_model_saving` = `score.cost_save(step)`（模型成本差，现有算子）；
- `router_overhead` = `cost_model.router_overhead_usd(step)`；
- 任一为 None → 返回 None（不算、不猜），**避免把「未扣 router 开销」当成「省了」**。

T5（统一 harness + 组内帕累托）画前沿前必须套用该算子：`cost_save_net(score.cost_save(step), router_overhead)`。
否则 CostSave 只记模型成本差、不计路由自身开销，帕累托上的「路由优势」会虚高（Eval-Escalation 的
5 种自欺之一，`docs/对话查漏补缺-2026-12-25.md` P0）。

---

## 3. 8 种成本口径 → $ 折算判定（验收 ③）

12 篇 baseline 的成本口径共 **8 种**（`docs/评估12算法-缺口审视.md` G8）。`cost_model.COST_DIMENSIONS`
逐口径判定能否折算进 $ 主轴：

| 口径 | 单位 | 能否折算 $ | 处理 |
|---|---|---|---|
| **$-token** | USD/token | ✅ 直接 | 进 $ 主轴（本仓 `price_usd_per_mtok`） |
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
| `cost_model.py` | **新增**：统一折算 + 两行记账 + 8 口径目录 + `cost_save_net` 算子 |
| `devices.json` | 每设备新增 `amort_usd_per_s` / `wh_per_s`（null = 未定价占位）+ `_comment` 说明 |
| `models.json` | `_comment` 补 `price_usd_per_mtok` 单位（美元/百万 token）+ 成本模型定位（仍占位） |
| `tests/test_cost_model.py` | **新增**：公式/两行记账/口径判定/占位 null 折算失败共 19 例 |
| `docs/cost-model-统一折算与两行记账.md` | 本文档 |

**不动的文件**：`device_schema.json`（step 行契约，本工单不动；`router_overhead` 落在 answer_table
契约、非 step 行 schema）、`score.py`（现有 `cost_save` 是「模型成本差」gross 算子，保持不变，净算子在
`cost_model.cost_save_net`）。

---

## 5. 验收对照

- [x] **回填真实单价或明确标注仍为占位**：`price_usd_per_mtok` 仍标占位相对值、`amort_usd_per_s`/
  `wh_per_s` 为 null（未定价），`models.json`/`devices.json` `_comment` 与本文 §1 均明确「不假装已定价」。
- [x] **`router_overhead` 有落位字段 + CostSave 先扣再画前沿**：answer_table 契约增 `router_overhead_usd`
  字段（§2.1）；`cost_model.cost_save_net` 实现「先扣 router 开销」算子（§2.2）。
- [x] **8 种口径无法折算 $ 的标「相对值」不入主前沿**：`cost_model.COST_DIMENSIONS` + `relative_dimensions()`
  （§3），4 种相对值口径明确不入主前沿。

> 依赖说明（工单原文）：本工单「先定模型」；CostSave 真正算数依赖 T1 的 answer_table（token 计费 +
> `router_overhead_usd` 落位），帕累托绘制依赖 T5 的 harness。T4 只交付成本模型定义 + 字段回填 +
> 扣减算子，不含 harness/前沿绘制。
