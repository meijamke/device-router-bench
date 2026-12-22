# DeviceRouterBench 整体架构设计

> 本文记录**设计原则与决策原因**，作为日后回顾/调整的基准，避免跑偏。

## 1. 背景与目标

对 NVIDIA PAIR 多机路由做 benchmark。现状（Async-ABCD）已经完成了
「设备级」观测（每步路由到哪台设备 + 耗时 + 逐 case 时间轴）。目标是把它泛化到
「设备 + 模型」两级路由，支撑未来「不同设备不同模型、一设备多模型」的场景。

## 2. 核心问题：路由单元是什么

- 早期：每台设备只部署一个模型、所有设备模型相同 → 「设备」就够了。
- 未来：不同设备不同模型、一设备多模型 → 「设备」不足以表达"同一台设备上强/弱两个模型"。

## 3. 三层抽象（模型 / 设备 / 端点）

| 层 | 承载维度 | 决策原因 |
|---|---|---|
| **model** | 能力 + 成本（正确率、单价） | 正确率差异来自**模型**，不是硬件 |
| **device** | 位置（延迟、负载、在线） | 物理机只决定"在哪跑"，不决定"对不对" |
| **endpoint** = (device, model) | 路由器每步选的目标 | 完整路由决策的最小单元 |

**关键决策**：`capability` 挂 `model`，**不挂 `device`**。因为"强 vs 弱"是模型属性；
同一设备挂多个模型时，设备没有固定能力。

## 4. 统一数据 + 两层分析（不是二选一）

**同一份 step-level 数据**永远记录完整观测（每步：设备 + 模型 + 耗时 + 前缀）。
在此之上叠两层分析：

- **第 1 层：设备×模型观测**（**任何场景都做，地基**）——设备占比、每 agent 各设备上各模型累计耗时、墙钟、负载均衡。看"位置/调度"质量。
- **第 2 层：capability 打分**（**异模型时叠加，增强**）——target_model + RowPass/TrajPass/CostSave。看"能力选择"质量。

**决策原因**：设备观测在任何场景都有意义（哪怕同模型也要看负载/调度）；
capability 打分只在模型有正确率差异时才有意义（同模型时"选错能力"不存在，退化成"永远选最便宜设备"）。

## 5. 关键设计决策与原因

| 决策 | 原因 |
|---|---|
| `capability` 挂 model | 正确率是模型属性，设备只决定位置 |
| `seconds` = 单次调用端到端延迟（原始记录） | 时间轴 + 聚合都从它派生；含排队+生成+网络，不含工具时间 |
| 聚合维度 = agent × device × model | 一设备多模型时"每设备"会混淆强/弱模型的耗时 |
| 抽象 id（m0/d0/e0/s0）不绑具体名 | 解耦：换设备/换模型/换场景不改代码 |
| 设备观测永远做、capability 打分条件做 | 见 §4 |

## 6. 与 Async-ABCD 的关系

- Async-ABCD = 三层抽象在「每设备单模型、同模型」下的**退化**（设备≈端点≈模型）。
- DeviceRouterBench 是**超集**：单模型时退化为设备观测，多模型时启用 capability 打分。
- 旧数据可映射为「每设备 = 1 model = 1 endpoint」导入，不丢失。

## 7. 演进路径

1. **现在（同模型）**：第 1 层设备×模型观测（模型维度退化，等价设备观测）。
2. **未来（异模型）**：叠加第 2 层 capability 打分。

## 8. 工程约束（红线）

1. 独立 git 仓，自包含：历史 Async-ABCD 数据已归档 `data/legacy_pair/`（不再读外部路径）；采集脚本副本在 `upstream/` 里改。
2. 每个小步改完就 git commit（版本管理、可回溯）。
3. 解耦：代码/配置不含具体设备名/型号/组名；model/device/endpoint/场景/路径全走配置。
4. 数据格式永远含 `device_id` + `model_id`（同模型时 model 也是常量，不省略）。

## 9. 第 2 层 capability 打分（异模型叠加，同模型退化）

- 指标：`RowPass`（单步 `correct == True`）、`TrajPass`（instance 内全步通过）、
  `CostSave`（`成本(target) − 成本(actual)`，用 `models.json` 占位价）。
- **生效条件**：数据里 `model_id` 与 `target_model_id` 合并后 ≥ 2 种模型（异模型）；否则 `score()` 返回 `None`。
- `target_model_id` 由降级验证回填：`score.label_target_model` 选「最便宜且 `correct == True`」的候选；
  `score.fill_target_model` 把候选回填到每一行（真实 answer_table 按 prefix 更细粒度，smoke 用 instance 粒度）。
- **同模型退化不改**：EdgeRouter 各设备部署同一模型时无「选错能力」问题，第 2 层不输出（见 §4）。

## 10. adapter 契约（统一产出 device_bank.jsonl）

- 一个路由算法接入对比**只产出同一份 `device_bank.jsonl` step 行**即可（`adapters/contract.py` 的
  `TrajectoryProducerAdapter` Protocol），不共享继承体系、不引入插件框架（避免过度抽象）。
- 硬约束：`device_id ∈ devices.json`、`model_id ∈ models.json`、`(device_id, model_id) ∈ endpoints.json`；
  解耦红线（adapter 代码不含具体设备名/画像名，映射全在 `adapters/*_map.json`）；
  上云/复合无 `(device, model)` 端点 → 如实标 `is_cloud`/`is_composite` + `device_id`/`model_id` 置 null。
- 两个实现：`adapters/agentrouter_adapter.py`（异模型，画像→m?，latency_ms→seconds）、
  `adapters/edgerouter_adapter.py`（同模型，model_id 由设备经 `endpoint_by_device` 反查恒 m0）。

## 11. 延迟口径标记（实测 vs 估算）

- `seconds` 永远是裸的端到端墙钟原始记录；口径与实测/估算用可选字段区分，不改既有字段：
  `latency_kind`（`wall_s`/`model_ms`/`ttft_ms`）+ `latency_measured`（bool）+ 可选 `latency_ms`/`ttft_ms`。
- `wall_s`=实测；`model_ms`=tokens/tps 估算；`ttft_ms`=当前两边都不可得，需新采集。
- EdgeRouter 的 step `seconds` 当前是占位 → `latency_measured=false`（如实标注，不冒充实测）。

## 12. 如何加一个新路由算法

1. 在根配置登记新算法的设备/模型抽象 id（`models.json`/`devices.json`），`(device, model)` 组合登记进
   `endpoints.json`，可路由端点集登记进 `scenarios.json`（与已有算法解耦或复用已有抽象 id）。
2. 新增 `adapters/<alg>_map.json`，把「观测名 → 抽象 id」写进配置层，具体名不进代码。
3. 实现 `TrajectoryProducerAdapter.convert_step`（观测 → device_bank 行，过 `device_schema.json`）。
4. 仿 `tests/test_e2e_smoke.py` 跑通 `adapter → schema → analyze → score` 收尾。
