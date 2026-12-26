# DeviceRouterBench 整体架构设计

> 本文记录**设计原则与决策原因**，作为日后回顾/调整的基准，避免跑偏。
> 路径/行号/数字以 master `626e115`（2026-12-23）为准；代码级 4+1 视图见
> [`docs/4+1视图.md`](docs/4+1视图.md)，架构/设计视图见
> [`docs/架构视图与设计视图.md`](docs/架构视图与设计视图.md)。

## 1. 背景与目标

对 NVIDIA PAIR 多机路由做 benchmark。历史来源 Async-ABCD 已完成「设备级」观测
（每步路由到哪台设备 + 耗时 + 逐 case 时间轴）；其旧数据（h-A/B/C/D-results.json +
cases20.txt）已归档进本仓 `data/legacy_pair/`，**只是历史来源、不再是运行时依赖**。
目标是把它泛化到「设备 + 模型」两级路由，支撑未来「不同设备不同模型、一设备多模型」的场景。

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

## 4. scenario / N 参数化测试（只有一种测试方式）

测试方式只有一种：**在 eligible endpoint 集上路由**。`scenario` = 每次路由的
eligible 端点集，`N = |eligible| ≥ 1`（`scenarios.json` L2-L8）：

- `N = 1`：没有路由选择的**退化基线**，测单端点的性能（latency / 吞吐），如 `s0`/`s1`。
- `N ≥ 2`：出现路由选择，测路由器的选择质量，如 `s2`（N=2）/ `s3`（N=3）。
- 增删设备 = 换一条 `eligible_endpoint_ids` 不同的 scenario，**不是新增测试类别**。

`s0/s1`（N=1）、`s2`（N=2）、`s3`（N=3）只是历史 PAIR 数据的四个实例，**不是四个类别**
（`scenarios.json` L4-L7；旧文件名 → scenario 的归类见 `scenario_map.json` L3-L6）。
`s4` = AgentRouter 异模型（e3+e4+e5，`scenarios.json` L8）。

「ABCD」不再当分类：`upstream/run_abcd.py` 的 A/B/C/D 四组只是跑 H 组时换了 eligible
节点集（A 单机、B 单机、C 双机、D 三机，`run_abcd.py` L97-L108），分别对应
`s0/s1/s2/s3` 这四个 N 不同的历史实例。

## 5. 统一数据 + 两层分析（不是二选一）

**同一份 step-level 数据**永远记录完整观测（每步：设备 + 模型 + 耗时 + 前缀）。
在此之上叠两层分析：

- **第 1 层：设备×模型观测**（**任何场景都做，地基**）——设备占比、每 agent 各设备上各模型累计耗时、墙钟、负载均衡。看"位置/调度"质量。
- **第 2 层：capability 打分**（**异模型时叠加，增强**）——target_model + RowPass/TrajPass/CostSave。看"能力选择"质量。

**决策原因**：设备观测在任何场景都有意义（哪怕同模型也要看负载/调度）；
capability 打分只在模型有正确率差异时才有意义（同模型时"选错能力"不存在，退化成"永远选最便宜设备"）。

## 6. 关键设计决策与原因

| 决策 | 原因 |
|---|---|
| `capability` 挂 model | 正确率是模型属性，设备只决定位置 |
| `seconds` = 单次调用端到端延迟（原始记录） | 时间轴 + 聚合都从它派生；含排队+生成+网络，不含工具时间 |
| 聚合维度 = agent × device × model | 一设备多模型时"每设备"会混淆强/弱模型的耗时 |
| 抽象 id（m0/d0/e0/s0）不绑具体名 | 解耦：换设备/换模型/换场景不改代码 |
| 设备观测永远做、capability 打分条件做 | 见 §5 |

## 7. 与 Async-ABCD 的关系（历史来源，不再是依赖）

- Async-ABCD = 三层抽象在「每设备单模型、同模型」下的**退化**（设备≈端点≈模型）。
- DeviceRouterBench 是**超集**：单模型时退化为设备观测，多模型时启用 capability 打分。
- 旧数据可映射为「每设备 = 1 model = 1 endpoint」导入，不丢失（`scenario_map.json` 归类 + `adapters/convert_to_bank.py`）。
- **历史来源 ≠ 依赖**：Async-ABCD 的旧数据已拷贝进 `data/legacy_pair/`（自包含），转换命令
  用 `--input-dir data/legacy_pair`（`README.md` L95），**不再读外部 Async-ABCD / Async-test 路径**。

## 8. 演进路径

1. **现在（同模型）**：第 1 层设备×模型观测（模型维度退化，等价设备观测）。
2. **未来（异模型）**：叠加第 2 层 capability 打分。

## 9. 工程约束（红线）

1. 独立 git 仓，自包含：历史 Async-ABCD 数据已归档 `data/legacy_pair/`（不再读外部路径）；采集脚本副本在 `upstream/` 里改。
2. 每个小步改完就 git commit（版本管理、可回溯）。
3. 解耦：代码/配置不含具体设备名/型号/组名；model/device/endpoint/场景/路径全走配置。 红线只约束 benchmark/分析层（`constants.py`、`adapters/`、`analyze.py`、`score.py` 与根配置）；`upstream/` 采集脚本副本允许出现真实设备名/IP/模型名。
4. 数据格式永远含 `device_id` + `model_id`（同模型时 model 也是常量，不省略）。

## 10. 采集端（upstream/）：顺序匹配

`upstream/sandbox_agent.py` 已删除 admission / direct 提交模式，**只剩顺序匹配**
（`llm` L169-L186）：`ORDER_SEQ` 取号 + 并发提交，跑完后按 seq ↔ createdAt 配出 node
（`match_nodes_by_order` L313-L326；`run_case_dag` L303 调用）。`ORDER_LOCK`/`DEVICE_LOCK`
只护计数/日志，不串行化请求：

- `ORDER_LOCK`（L33）只对 `ORDER_SEQ`（L32）自增取号（L176-L178），请求仍并发提交；
- `DEVICE_LOCK`（L25）只护 `DEVICE_LOG.append`（L183-L185）这个内存计数/日志；
- 请求 → node 的配对延迟到跑完后：按请求 seq 升序 ↔ daemon job createdAt 升序一一配对。

`upstream/run_abcd.py` 只跑 H 组（`run_h` L72-L91，A/B/C/D 各换一次 eligible 节点集），
CASES 指向内置 `data/legacy_pair/cases20.txt`（L19），输出到 `runs/abcd/`（L95）；
未迁移的 P1/P2 调用已移除。PAIR 旧数据无轨迹的根因 = PAIR 是网关路由（部署在网关上、
不在本仓 `sandbox_agent` 里跑），只产 `device_log` 日志、无 messages（见 §7 与
`README.md` L103）。

## 11. 第 2 层 capability 打分（异模型叠加，同模型退化）

- 指标：`RowPass`（单步 `correct == True`）、`TrajPass`（instance 内全步通过）、
  `CostSave`（`成本(target) − 成本(actual)`，用 `models.json` 占位价）。
- **生效条件**：数据里 `model_id` 与 `target_model_id` 合并后 ≥ 2 种模型（异模型）；否则 `score()` 返回 `None`（`score.py` L131-L134）。
- `target_model_id` 由降级验证回填：`score.label_target_model` 选「最便宜且 `correct == True`」的候选；
  `score.fill_target_model` 按 prefix（`instance_id@step_index`）回填 `target_model_id`：候选是中性文件 `{"instance@step": [{model_id, correct}, ...]}`（由各算法自己的 exporter 产出）；`score.py --candidates <json>` 会自动 fill 后再打分。
- **同模型退化不改**：EdgeRouter 各设备部署同一模型时无「选错能力」问题，第 2 层不输出（见 §5）。

## 12. adapter 契约（统一产出 device_bank.jsonl）

- 一个路由算法接入对比**只产出同一份 `device_bank.jsonl` step 行**即可（`adapters/contract.py` 的
  `TrajectoryProducerAdapter` Protocol），不共享继承体系、不引入插件框架（避免过度抽象）。
  根 `adapter.py` → `collect_prefix_probe.py` 已删除（无调用方、未接入 convert），现在「adapter」
  只指 `adapters/` 的这一契约概念。
- 硬约束：`device_id ∈ devices.json`、`model_id ∈ models.json`、`(device_id, model_id) ∈ endpoints.json`；
  解耦红线（adapter 代码不含具体设备名/画像名，映射全在 `adapters/*_map.json`）；
  上云/复合无 `(device, model)` 端点 → 如实标 `is_cloud`/`is_composite` + `device_id`/`model_id` 置 null。
- 三个转换实现：`adapters/convert_to_bank.py`（legacy PAIR-only，旧 h-*.json 同模型）、
  `adapters/agentrouter_adapter.py`（异模型，画像→m?，latency_ms→seconds）、
  `adapters/edgerouter_adapter.py`（同模型，model_id 由设备经 `endpoint_by_device` 反查恒 m0）。

## 13. 延迟口径标记（实测 vs 估算）

- `seconds` 永远是裸的端到端墙钟原始记录；口径与实测/估算用可选字段区分，不改既有字段：
  `latency_kind`（`wall_s`/`model_ms`/`ttft_ms`）+ `latency_measured`（bool）+ 可选 `latency_ms`/`ttft_ms`/`itl_ms`。
- `wall_s`=实测；`model_ms`=tokens/tps 估算；`ttft_ms`/`itl_ms`=首 token / token 间时延，由 T9 真机延迟采集回填。
- EdgeRouter 的 step `seconds` 当前是占位 → `latency_measured=false`（如实标注，不冒充实测）。
- T9 追加 `state_snapshot`（热降频余量/电量/负载/网络 RTT）与 `deployment_id`/`quant_id` 作延迟修正项
  与部署归属；采集脚本 `upstream/capture_latency.py` + 回填 `latency_backfill.py`（预算有上限、不编造），
  口径见 `docs/延迟采集与state快照-口径说明.md`。真机未接时数值保持占位。

## 14. 如何加一个新路由算法

1. 在根配置登记新算法的设备/模型抽象 id（`models.json`/`devices.json`），`(device, model)` 组合登记进
   `endpoints.json`，可路由端点集登记进 `scenarios.json`（与已有算法解耦或复用已有抽象 id）。
2. 新增 `adapters/<alg>_map.json`，把「观测名 → 抽象 id」写进配置层，具体名不进代码。
3. 实现 `TrajectoryProducerAdapter.convert_step`（观测 → device_bank 行，过 `device_schema.json`）。
4. 仿 `tests/test_e2e_smoke.py` 跑通 `adapter → schema → analyze → score` 收尾。

## 15. 成本模型（统一折算 + 两行记账，T4）

`cost_model.py` 统一成本折算与两行记账，见 [`docs/cost-model-统一折算与两行记账.md`](docs/cost-model-统一折算与两行记账.md)：

- **统一折算**：`cost(step)` 上云 = `price_usd_per_mtok × tokens`（API $）；端侧 =
  `amort_usd_per_s × seconds + wh_per_s × seconds`（设备摊销 + 电费）。
- **两行记账**：`模型成本`（`model_cost_usd`）与 `router_overhead`（`router_overhead_usd`，路由决策
  自身开销）分开记；`net_cost = model_cost + router_overhead`。
- **CostSave 先扣再画前沿**：`cost_save_net(gross, router_overhead)` = 模型成本差 − router_overhead；
  T5 画帕累托前必须套用，否则「路由优势」虚高（`docs/对话查漏补缺-2026-12-25.md` P0）。
- **router_overhead 实际记账（P0-3）**：每个算法（per-step / per-query / per-subtask 共 10 个）
  的决策自身开销登记在 `router_overhead.json`（决策时间 ms / token / 调用 + status + 来源），
  `harness/runner.cost_metrics` 先扣 overhead 再算净 CostSave，并并列 gross→net contrast；
  本机计时脚手架见 `benchmarks/bench_router_overhead.py`（`docs/router_overhead-实际记账.md`）。
- **8 种成本口径**（`docs/评估12算法-缺口审视.md` G8）：`$-token`/`USD-query` 直接进 $ 主轴、
  `GPU-hours`/`GPU-seconds` 补 GPU 租赁单价可折算；`占比`/`云调用次数`/`激活参数×token`/`κ`
  标「相对值」不入主前沿。
- **占位如实标注**：`price_usd_per_mtok` 仍占位、`amort_usd_per_s`/`wh_per_s` 为 null（未定价），
  不假装已定价；待真实单价/摊销价/电价回填（T9/T10/T11）。

## 16. routeability 门禁 + baseline 集（横比前必过，T6）

横比前必过一道门禁（`docs/横向可比性审视.md` §C6 / §5.4 工单 ⑤），防「路由有增益」
虚高（R5/R2）：

- **routeability 门禁**（`routeability.py`）：在组内共同评测集（T1 的 `answer_table`）上算
  `headroom = oracle_acc − single_best_acc`（oracle = 每 prefix 任一模型对；single_best = 最强单模型）。
  `headroom < 阈值` → 判 **not-routeable**，横比停在这里（G15）。实现参考
  `meijamke/edge-router/src/routeability.py`（`audit` / `should_deploy`）。
- **部署承诺（MARC）**：只在 `headroom ≥ 阈值 + margin` 时部署（`routeability.should_deploy`），
  不在审计边界上部署（2611.20417）。
- **baseline 集固化**（`baselines.py`）：**SBS + 随机路由 + always-cloud + always-edge + Oracle**
  五个无学习对照，每单元缺一不可（`BASELINE_SET` 元组）。always-cloud/always-edge 在质量矩阵
  语境下 = 「永远选最强/最弱档列」（T1 `answertable/candidates.json` 的 `tier` weak/medium/strong，
  列键 `model@quant`；无 candidates 时回退 `models.json` 的 `capability` 最强/最弱档）；真正的
  部署层 cloud/edge 折算（成本/延迟轴）在 T4 cost_model 与 T5 harness 落地。
- **报告顺序固定**：先报 routeability 门禁（headroom）→ 再报 baseline 集增益（vs SBS），见
  `baselines.evaluate`（返回键序 `routeability` → `baselines`）。Oracle 的 gain = headroom，
  即路由能拿到的最大增益。

`answer_table` 三种单元格形态都可吃（`routeability.to_evals` 归一）：裸 `True/False/None`、
完整单元格 `{"correct": ...}`、带 quant 维度的 `{model: {quant: {"correct": ...}}}`（展开为
`model@quant` 列，对齐 T1 的 `AnswerEntry` / `CandidateSpec.column_key`）。`correct is None`
（未判定）不猜，按未通过处理（与 `score.py` RowPass 一致）。离线文件两种形态都可读
（`routeability.load_answer_table`）：T1 的 `{"meta": {...}, "table": {...}}`（默认按
`meta.split.test` 评测，`routeability.select_split`），或裸 `{prefix: {...}}` 表。

## 17. 统一评测 harness（组内帕累托 + 单值度量 + 分单元表头，T5）

`harness/` 落地「一键横评 + 组内帕累托 + AIQ/hypervolume + L-DCG + C5 分单元表头」，
见 [`docs/harness-统一评测.md`](docs/harness-统一评测.md)：

- **评测单元是第一级分类**（`harness/units.py`）：14 算法 → 7 单元（per-query / per-step /
  per-request / per-subtask / per-patch / service / theory），**不做跨单元总排名**（跨单元
  最多定性描述，`docs/横向可比性审视.md` §0）。
- **组内帕累托 + 单值度量**（`harness/metrics.py` 纯函数）：非支配点集 `pareto_front`、
  `aiq`（质量-成本前沿归一化下面积，RouterBench §3.3）、`hypervolume`（支配体积，任意维）、
  `latency_ratio`/`acc_at_1_l`/`l_dcg`（RouterWorld Eq.3 延迟加权）、`bootstrap_ci`（§4 CI）。
- **统一 runner**（`harness/runner.py`）：新算法只「写 adapter + 产出一份 device_bank 行」
  即可入榜；逐算法第 1/2 层打分 → 成本两行记账（CostSave 先扣 `router_overhead`，接 §15）
  → 组内帕累托；`harness/table.py` 渲染 C5 分单元表头（缺项写「缺失/相对值/N/A」）。
- 占位如实标注：当前质量矩阵 `correct` 全 None、成本价为占位 → harness 输出如实标
  「缺失/相对值」，不假装已定价；真实三轴数字待 T8/T9/T10/T11 采集回填。

## 18. 真机能耗采集 + 状态快照（T10）

- step 行新增可选扩展（不新增 required）：`energy_j`（本步能耗 J，真机不插电实测，与
  `(device, model, deployment)` 关联）、`deployment_id`（部署配置 id，指向
  `device_model_table`）、`state_snapshot = { thermal_headroom, battery_pct, load, network_rtt_ms }`
  （热/电量/负载/网络时变快照）。口径对齐 `EVAL_METHODS` §11 HybridInfer「真机不插电」先例，
  与 §13「标称 ≠ 实测」同构：`energy_j` 实测落 step 行，`energy_j_per_tok` 标称回填静态谱。
- 采样预算有上限（`max_steps`/`max_tokens`/`max_wall_s`，防 R1）；多 seed + 状态快照 + CI（防 R2）。
- 采集脚本 `upstream/energy_capture.py` + 回填 `upstream/energy_backfill.py`；完整口径见
  `docs/真机能耗采集-口径说明.md`。
- ⚠️ 无真机环境不产真实数值：`energy_j_per_tok` 保持 null/placeholder，交付脚本 + 口径（不编造）。

