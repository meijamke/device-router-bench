# 统一评测 harness：组内帕累托 + AIQ/hypervolume + L-DCG + 分单元表头（T5）

> 日期：2026-12-25
> 工单：issue #41「[拆解·阶段0] T5 统一 harness + 组内帕累托 + AIQ/hypervolume + 分单元表头」
> 复用：`docs/横向可比性审视.md` §5.4 工单 ④（C1/C4/C5）+ 补 `docs/对话查漏补缺-2026-12-25.md`
> 遗漏的延迟加权指标 L-DCG/Acc@1-L。
> 依赖：T1 answer_table（`data/answertable/answer_table.json`）、T3 静态谱
> （`device_model_table.json`）、T4 cost_model（`cost_model.py`）、各算法 adapter 产出的
> `device_bank.jsonl` 行。

## 0. 一句话结论

一键「跑任意算法 → device_bank → 第 1/2 层 → 组内帕累托 + AIQ/hypervolume + L-DCG →
分单元表头」。**新算法只「写 adapter + 产出一份 device_bank 行」即可入榜**；按评测单元
分组各自出一张表，**不做跨单元总排名**（跨单元只定性描述）。

---

## 1. 入口与数据契约

```bash
python -m harness run \
  --algorithms '{"agentrouter": {"unit": "per-step", "bank": "results/agentrouter_bank.jsonl"},
                  "edgerouter": {"unit": "per-step", "bank": "results/edgerouter_bank.jsonl"}}' \
  --answer-table data/answertable/answer_table.json \
  --out results/harness.json --report results/harness.md --plot-dir results/plots
```

- `--algorithms`：JSON 对象 `{算法 key: {unit, bank}}` 或指向该 JSON 的文件路径；
  `bank` = adapter 产出的 `device_bank.jsonl`（每行过 `device_schema.json`）。
- `--answer-table`：T1 离线质量矩阵（可选；用于 routeability 门禁 + baseline 集）。
- `--out`：结构化报告 JSON；`--report`：分单元表头 markdown；`--plot-dir`：组内帕累托 SVG。
- `--cost-model`：成本模型覆盖 JSON（测试/真实价；默认读 `models.json`/`devices.json`，
  当前为占位 → 端侧摊销/电费为 null → 端侧步成本如实标「相对值/未定价」）。

模块划分：`harness/units`（14 算法 → 7 单元登记）、`harness/metrics`（纯函数度量）、
`harness/runner`（统一 runner）、`harness/table`（C5 分单元表头）、`harness/plot`（零依赖 SVG）。

---

## 2. 指标口径（纯函数、零依赖、零硬编码）

全部在 `harness/metrics.py`，调用方显式传点集/参考点/最大化方向（可单测、可配置计算）。

### 2.1 组内帕累托前沿（非支配点集）

`pareto_front(points, maximize)`：`maximize` = 每维最大化方向的 bool 元组。一个点被另一个
支配 ⇔ 所有目标不劣于且至少一个严格优于。组内（同一评测单元）才画前沿，跨单元不画一张总图。

### 2.2 AIQ（质量-成本归一化前沿下面积，RouterBench §3.3）

```
AIQ = 1/(c_max − c_min) · ∫ q̃ dc
```

`q̃` = 前沿上包络（step function）：按 cost 升序取「迄今最高 quality」。返回值 ∈ [0,1]。
退化：空集 → `None`；所有点 cost 相同 → 最高 quality。例：`[(0.5,1),(1.0,2)]` → `0.5`。

### 2.3 hypervolume（多目标支配体积，VidRouteBench §7 / PISA）

`hypervolume(points, reference)`（2D quality×cost）/ `hypervolume_nd`（任意维）。Lebesgue
测度 = 被至少一个点支配的区域体积（相对参考点）。递归切片算法（等价 HSO），O(n^d) 最坏，
组内点集规模（≤ 数十）足够。runner 的 2D 参考点 = `(0, max_cost)`（最差质量 0 + 最贵成本；
恰在参考边界上的点贡献 0 体积，为如实标注）。

### 2.4 L-DCG / Acc@1-L（延迟加权，RouterWorld Eq.3）

- 延迟加权比 `ℓ_min/ℓ_m*`：`latency_ratio(selected, candidates)`；无候选延迟数据 → `1.0`
  （不折扣，如实说明）；选中延迟无效 → `None`（不参与聚合）。
- **Acc@1-L** = 逐决策 `correct · ratio` 的均值（correct `None` 未判定不猜，计 0）。
- **L-DCG** = 逐决策 `correct · ratio · 1/log2(rank+1)` 的均值（pick-one `rank=1` 时
  折扣 = 1，退化为 Acc@1-L）。

### 2.5 bootstrap 95% CI（`docs/评测纪律-可复现性与显著性.md` §4）

`bootstrap_ci(values, n_boot=2000, seed=0, alpha=0.05)`：固定 seed 的分位 CI，RowPass/
TrajPass 点估计带 CI，不报裸点估计。

---

## 3. 成本（两行记账，CostSave 先扣 router_overhead）

`harness/runner.cost_metrics` 接 T4 `cost_model`：

- `model_cost_mean` = 模型成本（上云 `price×tokens`；端侧 `(amort+wh)×seconds`）。
- `net_cost_mean` = 前沿成本轴 = 模型成本 + `router_overhead`（**未记 overhead 的步按 0 计**，
  用 `router_overhead_recorded` 计数标注，不把「没扣开销」冒充「省了」）。
- `cost_save_net_mean` = **CostSave 先扣 `router_overhead`**（`cost_model.cost_save_net`）
  再入账，否则「路由优势」虚高（`docs/对话查漏补缺-2026-12-25.md` P0）。
- 当前 `price_usd_per_mtok` 为占位相对值、`amort_usd_per_s`/`wh_per_s` 为 null → 端侧步
  无法折算 $，如实标「相对值/未定价」，不入真实 $ 主前沿。

---

## 4. 分单元表头（C5）

`harness/table.py` 按 `harness/units.py` 的 7 个评测单元各自出一张表，固定列：

| 列 | 含义 |
|---|---|
| algorithm / paradigm / 决策语义 | 算法名、路由范式（pick-one/ranking/委派/cascade/gate）、决策语义子类 |
| dataset | 组内共同 workload（answer_table） |
| quality | RowPass/TrajPass（`correct is None` 未判定不猜，如实标注 `n_judged`） |
| cost | 净成本 $/步（模型成本 + router_overhead）+ 净 CostSave |
| latency | 端到端墙钟 `seconds`（口径 + 实测/估算标记） |
| L-DCG | 延迟加权 DCG（Acc@1-L 在 runner 结果里并列） |
| routeability | headroom + routeable/not-routeable（组内共同 workload 的共享性质，随表头报） |
| verdict | 组内真比 / 参考 / gate |

- 任何缺项如实写「缺失 / 相对值 / N/A」，不猜。
- singleton 组（per-request / per-patch / service / theory）不产 leaderboard，只出
  「描述 + 对 oracle 比 / gate」单页。
- **不产跨单元总排名**；报告顺序固定：routeability 门禁 → 分单元表头 → 组内帕累托。

---

## 5. 验收对照（issue #41）

| 验收标准 | 落点 |
|---|---|
| 一键横评：新算法只「写 adapter + 产出一份 device_bank 行」即可入榜 | `harness/runner.run` + `harness/cli.py` |
| 组内帕累托 + AIQ/hypervolume + L-DCG 落地 | `harness/metrics.py` §2 + `harness/runner._pareto` |
| 分单元表头落地，不产跨单元总排名 | `harness/units.py` + `harness/table.py` §4 |
| CostSave 先扣 router_overhead 再画前沿 | `harness/runner.cost_metrics` §3（`cost_save_net`） |

测试：`tests/test_harness.py`（32 项）覆盖 metrics（前沿/AIQ/hypervolume/L-DCG/CI）、
units 归类、runner 端到端（含真实折算成本模型）、table 渲染、SVG 图。
