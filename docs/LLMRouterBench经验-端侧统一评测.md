# LLMRouterBench 统一评测经验 → 端侧模型路由统一评测框架设计

> 日期：2026-12-25
> 请求（issue #34，lead 转达用户指令，2026-12-25）：**为什么 LLMRouterBench 可以统一评估云侧模型路由算法？从这个成功经验里，怎么给端侧模型路由算法做统一评测框架？**
> 本轮只新增这一份 docs，不改代码。
>
> **证据依据**：
> - LLMRouterBench 论文 **arXiv 2601.07206**（§1 / §3 框架 / §3.1 模型池 / §3.4 metrics / §4 / §4.2.2 latency / Limitations）。
> - 仓库 **ynulihao/LLMRouterBench**（`README.md` / `README_zh.md` / `baselines/README.md` / `config/baseline_config.yaml` / `LICENSE`，逐条给文件路径；本文件写作时已实际读取上述文件）。
> - `meijamke/baseline-papers`：`notes/2601.07206-LLMRouterBench.md`、`BENCHMARKS.md` §1.3、`EVAL_METHODS.md`（12 篇评测方法对照）。
> - 本仓：`README.md` / `ARCHITECTURE.md` / `device_schema.json` / `docs/横向可比性审视.md`（v2）/ `docs/评估12算法-缺口审视.md` / `docs/对话查漏补缺-2026-12-25.md` / `docs/三轴对比-质量成本延迟.md`。
>
> **一句话结论**：LLMRouterBench 能「统一」的本质，是它把云侧路由退化成了一张**可离线复算的 `(query × model)` outcome 矩阵**——同一批题目、同一候选模型池、同一正确性标签、同一 `$` 价格表，于是任何路由器的「选哪个模型」决策都能在同一张矩阵上离线打分，无需重跑模型。端侧做不到这一点，因为「一次路由决策」的结果不再只由 `(query, model)` 决定，而是由 **`(query, model, device, 部署配置, 硬件状态)`** 共同决定：质量（正确率）维度大体可移植为离线矩阵，但**延迟、能耗、热/负载、成本口径**四个维度是端侧新增且无法离线预计算的。端侧统一评测框架因此不能照搬「一张二维矩阵」，而要把矩阵**按维度拆开**：可预计算的质量矩阵继续离线，延迟/能耗/状态走真机在线采集，成本走「设备摊销 + 电费 + 云端 API $」的统一折算模型。
>
> 全文区分【已确认】（有论文/仓库原文或本仓实测）与【推测/待核实】（推理或引用待二次核实的第三方）。

---

## A. 拆解：LLMRouterBench 的「统一」为什么成立

### A.1 它到底统一了哪些要素

逐项列「统一了什么 + 证据（论文章节 / 仓库文件路径）」，这是回答「为什么统一成立」的第一层。

| # | 统一要素 | LLMRouterBench 的做法 | 证据 |
|---|---|---|---|
| 1 | **数据集 / 实例** | 21 个数据集、400K+ 实例、~1.8B tokens，统一收进 `results/bench/<dataset>/<split>/<model>/<timestamp>.json` | 论文 §3；`README.md` L45「33 models / 21+ datasets / 10 routing algorithms / 400K+ instances / ~1.8B tokens」；结果目录结构 `README.md` L394-L411 |
| 2 | **候选模型池** | 两套固定模型池：performance 20 个轻量开源 ~7B、performance-cost 13 个旗舰专有（含输入/输出单价） | 论文 §3.1；`README.md` L308-L357（Model Pools 两张表，performance-cost 表带 `Input/Output Price`） |
| 3 | **质量正确性标签** | 每 dataset 一个统一 scorer（regex 或 LLM-judge），产出逐实例 `score`（0/1） | 论文 §3.4；`README.md` L62「Standardized Data Fields」含 `ground_truth / score`；`evaluation/` 模块（`README.md` L232-L241「Dataset-Specific Modules / Diverse Scoring logic」） |
| 4 | **成本（货币）** | 统一 `$` 口径，`cost information collected from OpenRouter and official APIs`，逐实例记 `cost` 与 `prompt_tokens/completion_tokens` | 论文 §3.1（Table 8）/§3.4；`notes/2601.07206-LLMRouterBench.md` L6；`README.md` L62、结果 JSON `cost/prompt_tokens/completion_tokens`（L411-L435） |
| 5 | **指标** | 质量-成本两套：`AvgAcc / Gain@b / Gap@O`（质量导向）+ `CostSave / ParetoDist / Pareto frontier`（质量-成本权衡） | 论文 §3.4，Eq.11/15/16/30/43；`README.md` L76-L95（Metric 说明） |
| 6 | **train/test 切分** | `split_by_dataset_then_prompt()`：按 dataset 分组、再按 prompt 切分，同一 prompt 的所有模型评估绑在一起进 train 或 test，防泄漏；OOD dataset 整体进 test | `baselines/README.md` L112-L142（方法签名 + 「Key Features」4 条，L135-L142 明言「prevents data leakage」） |
| 7 | **评测接口 / harness** | 三模块 **Collector（统一 LLM API：缓存/重试/成本追踪/token 计数）→ Evaluator（dataset 级打分）→ Adaptor（算法级格式转换 + 统一切分）** | 论文 §3 框架；`README.md` L64、L214-L261（Core Components）；`data_collector/README.md`、`evaluation/README.md`、`baselines/README.md` |
| 8 | **baseline 实现** | 10 个代表性路由 baseline（RouterDC/EmbedLLM/MODEL-SAT/Avengers/HybridLLM/FrugalGPT/RouteLLM/GraphRouter/Avengers-Pro/OpenRouter），8 个有 adaptor；新增算法走「copy 到 `baselines/` + 写 `<alg>_adaptor.py`」 | `README.md` L60-L61、L254-L261；`baselines/README.md` L449-L461（Supported Algorithms 表）、L663-L711（Integrating New Algorithms） |
| 9 | **结果提交 / 榜单** | 在线 leaderboard（llmrouterbench.github.io），开放 router submissions（issue 模板） | `README.md` L11（Leaderboard badge）、L35（News：leaderboard open for submissions） |

**统一数据的原子行**（`baselines/README.md` L352-L390 `BaselineRecord`）：`dataset_id / split / model_name / record_index / origin_query / prompt / prediction / raw_output / ground_truth / score / prompt_tokens / completion_tokens / cost`。这一行就是「某 query 在某 model 上的 outcome」，是整个统一框架的最小单元。

### A.2 为什么这些统一在云侧可行（核心机制：outcome matrix）

【已确认】云侧可行性的根因是一条结构事实：**云端模型是「无状态、可重复调用、统一 API、统一计价」的**，于是「query × model」的笛卡尔积可以被**完整地、离线地**预采集成一张 outcome 矩阵，之后任何 router 的决策都能在这张矩阵上**离线打分**，不需要再跑模型。

- 矩阵行 = query（统一 prompt、统一切分）；矩阵列 = 候选模型（统一模型池）；矩阵单元 = `{score, cost, prompt_tokens, completion_tokens}`（统一标签 + 统一 `$`）。`config/baseline_config.yaml` L29/L33 用白名单把 datasets 与 models 钉死，L65-L73 只取 `dataset_id/split/model_name/record_index/prompt/score/cost` 七列——这正是「矩阵」的列选择。
- 因为 prompt 固定、模型云端可重复调用，同一 `(query, model)` 的 `score/cost` 是**可离线复算的定值**（对多数 benchmark 用 0-shot 单次采样，见 §A.3 的采样方差保留）。所以「router 选了哪个 model」→「该 model 在该 query 上的 outcome」这一映射不需要任何在线执行，`BaselineAggregator` 直接对记录算 `AvgAcc / Cost / Pareto`（`baselines/README.md` L166-L345）。
- 结论可直接复用：**任何「pick-one-model」型路由算法，只要它的输出能被表达成「query → 一个 model_id」，就能在这张矩阵上被统一、离线、公平地打分。** 这正是本仓 `docs/横向可比性审视.md` C1 里 `answer_table[prefix_id][model_id] = {correct, tokens, latency_ms, ttft_ms, cost_usd}` 的同构物，也是 AgentRouter 已采用的 `answer_table`（`docs/对话查漏补缺-2026-12-25.md` L49：mtrag/qmsum 共 338 prefix）。

### A.3 它没有统一 / 只近似的部分

【已确认】以下维度是 LLMRouterBench **没有**统一、或只做了近似的，正是端侧要重设计的缺口：

| 维度 | 状态 | 证据 |
|---|---|---|
| **延迟** | 近似第三轴，**非正式指标**：token 数 × OpenRouter 吞吐（TTFT/tokens-per-second）估算，论文自认「indicative rather than definitive」 | 论文 §4.2.2 / Limitations；`notes/2601.07206-LLMRouterBench.md` L8-L9；`BENCHMARKS.md` §1.3「延迟仅估算」 |
| **设备 / 硬件状态** | 无 device 层、无硬件状态（无 SoC/内存/热/电量/后台负载） | `notes/...LLMRouterBench.md` L10「非端边云，无 device/edge 层」 |
| **能耗** | 无 | 全文无 energy 维度（`BENCHMARKS.md` §1.3 未列能耗） |
| **网络** | 无（云端 API 调用，网络仅隐含在延迟估算里） | 同上 |
| **采样方差** | 多数 benchmark 0-shot 单次采样，`score` 是单样本定值；未系统控制 LLM 采样随机性对矩阵的影响 | `README.md` L263-L306 各 dataset 标 `0-shot`；`notes` L12 存疑点③「SWE-Bench 是 single-query Pass@1（无 agent scaffold）」 |
| **license 归属** | 数据里嵌入了第三方数据集，license 需分属（代码/自建数据 MIT，第三方数据沿用原 license） | `LICENSE` L23-L25「Third-party datasets… retain their original licenses」 |

> 一处勘误：`docs/对话查漏补缺-2026-12-25.md` L57 曾记「LLMRouterBench NOASSERTION（license 不明）」。本轮实际读取仓库 `LICENSE`，**代码/自建数据是 MIT**，仅第三方数据集需沿用各自 license（`LICENSE` L1、L23-L25）。【已确认】

### A.4 统一成功的条件清单

从 A.1–A.3 反推出「为什么它能统一」的充分条件，作为端侧「能不能照抄」的对照清单：

1. **决策对象是「选模型」，且候选模型池固定**：一次决策 = 在固定模型池里挑一个 model，输出空间是离散且封闭的（`config/baseline_config.yaml` L33 白名单钉死 20/13 个模型）。
2. **outcome 可离线预采集且可复算**：`(query, model) → (score, cost, tokens)` 是确定可重复的，无需在线执行（云端模型无状态、可重复调用）。
3. **质量有统一标签**：每 dataset 一个统一 scorer，产出二值/数值 `score`（`evaluation/` 模块）。
4. **成本有统一 `$` 口径**：OpenRouter/官方 API 价 + token 计费（论文 §3.1）。
5. **切分统一且防泄漏**：`split_by_dataset_then_prompt()` 保证同一 prompt 的全部模型评估不进两边（`baselines/README.md` L135-L142）。
6. **harness + adaptor 契约统一**：Collector/Evaluator/Adaptor 三模块 + 「写一个 adaptor 就接入一个算法」（`baselines/README.md` L663-L711）。
7. **路由有 headroom（前提成立）**：模型强互补，否则「统一评测路由」本身无意义（论文 §4 核心发现「No single model rules every domain」，`README.md` L70-L71）。

**端侧要问的核心问题**：这 7 条里，哪几条在端侧还成立、哪几条崩塌——见 B。

---

## B. 端侧（on-device / edge）哪些条件不成立、需重设计

### B.1 逐项失效点

A.4 的 7 条条件在端侧逐条体检。结论：**第 1、3、5、6、7 条大体可移植（但语义要改），第 2、4 条崩塌，且新增了 3 个 LLMRouterBench 完全没有的维度（延迟·真测、能耗、硬件状态）。**

| A.4 条件 | 端侧状态 | 为什么 / 要改成什么 |
|---|---|---|
| 1 固定候选模型池 | ⚠️ 部分成立 | 「模型池」在端侧是 `(model, 量化档, 引擎/运行时)` 的三元组，不是裸 model：同一模型 int4/int8/fp16 正确率与延迟都不同（本仓 `docs/评估12算法-缺口审视.md` §2.1 HybridInfer/SAU/BABR 均见量化差异）。候选集要换成「部署配置集」。 |
| 2 outcome 可离线预采集且可复算 | ❌ 崩塌（部分） | 质量 `score` 维度仍可离线（同 query、同部署配置 → 正确率大致可复算）；但**延迟/能耗/热/负载**由 device + 状态决定，**不能离线预采集成定值**，必须真机在线采样或建动态模型。 |
| 3 统一质量标签 | ✅ 可移植 | 正确性标签是 (query, model) 的函数，端侧可沿用统一 judge/scorer。注意量化会改变正确率，标签须挂在 `(model, 量化档)` 上。 |
| 4 统一 `$` 成本口径 | ❌ 崩塌 | 端侧没有 OpenRouter/官方 API 价；端侧成本 = 设备摊销 + 电费 + 时间机会成本 + （上云时）API $，是无统一价的异构量（本仓 `docs/评估12算法-缺口审视.md` G8：12 篇成本口径 8 种）。要新造「统一成本折算模型」。 |
| 5 统一切分防泄漏 | ✅ 可移植 | `split_by_dataset_then_prompt` 的「同一 prompt 全模型绑一起」纪律照搬。端侧再加一条「同一 (device, 状态) 采样要覆盖多 seed」。 |
| 6 harness + adaptor 契约 | ✅ 可移植（改语义） | 本仓已有 `adapters/contract.py` 的 `TrajectoryProducerAdapter` 契约（`README.md` L121-L143），是 LLMRouterBench Adaptor 的端侧同构物。 |
| 7 headroom 前提 | ✅ 可移植 | 本仓已有 `routeability` 门禁（`docs/横向可比性审视.md` C6：`headroom = oracle_acc − single_best_acc`）。 |

**端侧新增的三个 LLMRouterBench 完全没有的维度**（都是「一次决策结果」的新决定因子）：

| 新维度 | 为什么端侧必有 | 证据（本仓已识别的缺口） |
|---|---|---|
| **设备异构 + 硬件状态** | SoC/内存/散热/电量/后台负载不同 → 同一 model 同一 query 的延迟/能耗/可用性不同 | `docs/评估12算法-缺口审视.md` L6（L6：抽象设备无拓扑）、G7（热裕量/负载信号缺） |
| **网络** | 端-边-云三层有带宽/抖动/离线，直接影响「该不该上云」 | 同上 G14（无真实端边云拓扑） |
| **能耗/热** | 手机/边缘设备能耗是第一性约束（不插电），LLMRouterBench 全文无 energy | `docs/评估12算法-缺口审视.md` G7；`EVAL_METHODS.md` §11 HybridInfer「真机不插电」 |
| **动态性/可复现性** | 同一硬件状态难复现（热/负载随时间漂移）→ 延迟/能耗测量有噪声 | `docs/评估12算法-缺口审视.md` G16（无 seed/可复现约定） |
| **隐私/数据采集** | 端侧 prompt 不能无限制上传云端 → outcome 矩阵的「query」采集受隐私约束 | 端侧评测的结构性约束（本仓未显式列，标记【推测/待核实】） |

### B.2 对照本仓 per-step 组 + `横向可比性审视.md` v2：哪些可移植、哪些必须改

per-step 组 = Hera、AgentRouter、EdgeRouter、BABR（`docs/横向可比性审视.md` §0.2）。

| 算法 | 决策语义 | LLMRouterBench 经验里**可直接移植**的部分 | 端侧**必须改/新增**的部分 |
|---|---|---|---|
| **AgentRouter** | ranking（每步两层排序） | 已有 `answer_table`（338 prefix）＝ LLMRouterBench outcome 矩阵同构；ranking 可折算成「选中模型正确率」（v2 §3.2） | 只排模型、无 device 层；需把「模型排序」扩展为「(device, model) 排序」并接真机延迟/能耗 |
| **EdgeRouter** | pick-one 设备路由（同模型） | `routeability.py` 的 headroom + MARC 门禁照搬（v2 C6）；Collector/Adaptor 三模块契约照搬 | 同模型 = 模型维退化，LLMRouterBench 的「模型矩阵」用不上；只有 device 维，需补「(device, model) 矩阵 + 延迟谱」 |
| **Hera** | pick-one 二值 device/cloud | step 级与端侧 step 行天然对齐（`docs/评估12算法-缺口审视.md` §2.1③） | 二值 device/cloud 是「多设备多模型矩阵」的退化；需扩展为多 device/多 model 输出 |
| **BABR** | cascade commit/continue/defer | 信号离线可算（无 hidden/logprob 降级），fidelity 最高（`docs/评估12算法-缺口审视.md` §2.1④） | 无 device 层；defer-human 端点的「defer 成本 h」是端侧成本折算的一部分 |

v2 五对齐 + routeability（`docs/横向可比性审视.md` §2、C0–C6）里，**可直接移植**的是 C1（answer_table 契约）、C2（统一 correct 标签）、C5（分单元表头）、C6（headroom 门禁）；**必须改**的是 C3（成本/延迟换算：v2 的「$/token 主轴 + 算力/能耗并列」要落成端侧真实的「设备摊销 + 电费 + 上云率」）、C4（组内帕累托：从「质量-成本」二维扩到「质量-成本-延迟-能耗」多维）。

### B.3 端侧能不能做 answer_table 式预计算矩阵？——能，但要按维度拆

【已确认部分 + 推测部分分开】这是本文档的核心设计判断。

**结论：不能照搬一张二维 `(query × model)` 矩阵，但可以「按维度拆矩阵」——质量维度离线预计算，延迟/能耗/状态维度真机在线采集，成本维度走折算模型。**

理由：LLMRouterBench 的矩阵之所以能离线，是因为它的每个 cell `(query, model)` 的 outcome 只由 query 和 model 决定。端侧的 outcome 由 `(query, model, device, 部署配置, 硬件状态)` 五个因子决定：

- **质量 `correct`**：主要由 `(query, model, 量化档)` 决定，device/状态影响小（同一部署配置下，正确率基本是 model+量化 的属性）。→ **可离线预计算**，代价是把矩阵的「列」从 `model` 换成 `(model, 量化档)`。【已确认：量化改变正确率，见 `docs/评估12算法-缺口审视.md` §2.1 多篇量化差异】
- **延迟 `ttft/itl/total`**：由 `(device, model, 部署配置, 硬件状态)` 决定，且状态是时变的。→ **不可离线预计算成定值**；只能离线预采集「部署静态谱」（`device_model_table[device][model][deployment] = {ttft_ms, itl_ms/tok, ...}` 的标称值），真实运行时叠加 `state` 修正，或直接真机在线采样。【已确认：本仓 `docs/三轴对比-质量成本延迟.md` §3 已把延迟口径三分为 `wall_s/model_ms/ttft_ms` 并标实测/估算】
- **能耗 `energy_j`**：由 `(device, model, state)` 决定，且要真机不插电采。→ **真机在线采集**。【已确认：EVAL_METHODS §11 HybridInfer 真机不插电；本仓 G7 热裕量/能耗缺位】
- **成本 `cost`**：端侧无统一价。→ **折算模型**：端侧 = 设备摊销 + 电费 + 时间机会成本；上云步 = API $（本仓已有 `is_cloud` 标记，`device_schema.json` L44）。【已确认：`models.json` 现价是占位，`docs/评估12算法-缺口审视.md` G8/G9】

**`(device × model) outcome table + 状态/上下文` 的定义**（v1 蓝图的数据契约雏形，详见 C.2）：

```
answer_table[prefix_id][model_id][quant_id] = { correct }                       # 离线预计算（质量矩阵）
device_model_table[device_id][model_id][deployment_id] = {                      # 离线静态谱（延迟/能耗标称）
  ttft_ms, itl_ms_per_tok, energy_j_per_tok, tps, peak_mem_gb }
state[device_id][t] = { thermal_headroom, battery_pct, load, network_rtt_ms, online }  # 在线状态（时变）
cost_model[model_id|device_id] = { price_usd_per_mtok | amort_usd_per_s, wh_per_s }    # 成本折算（可配置）
```

四个结构合起来，才能回答「router 选了 endpoint=(device, model) 后，这一步的真实 outcome 是什么」。其中只有 `answer_table` 是 LLMRouterBench 能直接给的；其余三个是端侧新增。

---

## C. 设计：端侧模型路由的统一评测框架（DeviceRouterBench v1 蓝图）

### C.1 核心抽象

在现有三层（model / device / endpoint）之上，端侧统一评测需要**五层抽象**（前两层不变，后两层是新增，endpoint 语义扩展）：

| 层 | 承载维度 | 相对现有抽象的变化 |
|---|---|---|
| **model** | 能力 + 云端成本（$） | 不变（`README.md` L5-L9） |
| **quant / deployment**（新增） | 量化档 + 引擎/运行时（决定同 model 在端侧的真实能力与延迟） | 新增：质量矩阵的「列」从 model 细化为 `(model, quant)` |
| **device** | 位置 + **硬件状态**（热/电量/负载/网络） | 扩展：从「纯位置」扩为「位置 + 时变状态」（`ARCHITECTURE.md` §3 原只记位置） |
| **endpoint = (device, model, deployment)** | 路由器每步真正选的目标 | 扩展：加 deployment 维，`(device, model)` 三元组不足表达「同 device 同 model 不同量化」 |
| **state / context**（新增） | 每次决策时的热/负载/电量/网络快照 | 新增：延迟/能耗/成本三轴的「上下文修正项」 |

> 红线不变：具体设备名/模型名/量化配置仍只出现在配置层（`README.md` L49-L53 的解耦红线），抽象 id 承载语义。

### C.2 数据契约

**（1）answer_table（质量矩阵，离线预计算）**——LLMRouterBench outcome 矩阵的端侧移植：

```
answer_table[prefix_id][model_id][quant_id] = { correct, tokens_in, tokens_out }
```

- 与 LLMRouterBench 的 `BaselineRecord` 同构（`baselines/README.md` L352-L390），把列从 `model_name` 换成 `(model_id, quant_id)`，加 `quant_id` 因为量化改变正确率。
- 与 `docs/横向可比性审视.md` C1 的 `answer_table[prefix_id][model_id] = {correct, tokens, latency_ms, ttft_ms, cost_usd}` 一致，仅把 `latency_ms/ttft_ms/cost_usd` 从「矩阵单元」里**摘出去**（它们端侧不可离线预计算，见 B.3），矩阵单元只保留离线可得的质量/tokens。

**（2）device_model_table（延迟/能耗静态谱，离线标称 + 在线修正）**：

```
device_model_table[device_id][model_id][deployment_id] = {
  ttft_ms, itl_ms_per_tok, energy_j_per_tok, tps, peak_mem_gb, quant_id, engine
}
```

- 延迟口径统一照搬 RouterWorld Eq.1：`latency = TTFT + (N−1)·ITL`（`BENCHMARKS.md` §1.2；本仓 `docs/横向可比性审视.md` C3 已引用）。
- `ttft_ms/itl_ms` 是**标称静态谱**，真实运行叠加 `state` 修正项（热降频、后台负载 → 延迟上调；电量低 → 可能切换省电档）。

**（3）step 行（观测，永远含 device + model + deployment + state 快照）**：

在 `device_schema.json` 现有 required 字段（`device_id/model_id/seconds/...`）之上，v1 需**可选扩展**（不新增 required，旧 7960 行仍过校验，`docs/评估12算法-缺口审视.md` G2/G3 同一思路）：

```
device_id, model_id, (新增) deployment_id, (新增) quant_id,
correct/output, latency_kind/latency_ms/ttft_ms,
(新增) energy_j, (新增) state_snapshot = { thermal_headroom, battery_pct, load, network_rtt_ms },
is_cloud/is_composite, target_model_id
```

**（4）成本契约（统一折算模型）**：

```
cost(step) = is_cloud
  ? price_usd_per_mtok × tokens                       # 上云步：API $（LLMRouterBench 口径，可复用）
  : amort_usd_per_s × seconds + wh_per_s × seconds    # 端侧步：设备摊销 + 电费
```

- 端侧「货币成本」用「设备摊销 + 电费」折算进 `$` 主轴；算力（FLOPs/GPU-seconds）、能耗（Wh/J）、上云率并列作第二/第三轴（`docs/横向可比性审视.md` C3 的口径）。
- **必须扣路由自身开销**：`router_overhead`（路由决策的 token/延迟/算力）从 CostSave 里扣掉再画前沿，否则「路由优势」虚高（`docs/对话查漏补缺-2026-12-25.md` P0 之一，Eval-Escalation 的 5 种自欺）。

### C.3 统一指标

| 轴 | 指标（v1） | 出处 / 复用 |
|---|---|---|
| **质量** | `RowPass / TrajPass`（step/轨迹级正确率，本仓第 2 层）；`AvgAcc / Gain@b / Gap@O`（相对 best/Oracle，LLMRouterBench Eq.11/15/16） | `score.py`；`BENCHMARKS.md` §1.3/§4 |
| **成本** | `CostSave = 1 − Cost(θ†)/Cost(B)`（扣 router_overhead 后）；上云率 `esc/n` 并列 | LLMRouterBench Eq.30；`docs/三轴对比-质量成本延迟.md` §2 |
| **延迟** | `latency = TTFT + (N−1)·ITL`（per-endpoint 谱）；`L-DCG / Acc@1-L`（延迟加权质量） | RouterWorld Eq.1/Eq.3（`BENCHMARKS.md` §1.2/§4） |
| **能耗（新增）** | `energy_j / 每正确答案`、`wh_per_s`；与上云率并列 | 端侧新增（本仓 G7 落地） |
| **预算 / 帕累托** | `AIQ`（质量-成本前沿下面积）+ `hypervolume`（质量-成本-延迟-能耗多维）+ `ParetoDist` | RouterBench AIQ / VidRouteBench hypervolume / LLMRouterBench Eq.43 |
| **门禁（先报）** | `headroom = oracle_acc − single_best_acc`（+ MARC margin），低于阈值判 not-routeable | `docs/横向可比性审视.md` C6 |

报告顺序固定（沿用 `docs/对话查漏补缺-2026-12-25.md` L129）：**routeability 门禁 → 一张表（成本两行：模型成本 + router_overhead）→ 一张帕累托（+ L-DCG）**；baseline 必含 **SBS + 随机路由 + always-cloud + always-edge**。

### C.4 统一 harness / adapter / baseline 清单 / 提交榜单

- **harness**：把 LLMRouterBench 三模块移植为**「采集器（真机/云）→ 判题器（统一 judge/scorer）→ adapter（算法轨迹 → device_bank 行）」**（对照 `README.md` L64 的 Collector/Evaluator/Adaptor；本仓 `README.md` L121-L143 已有 adapter 契约）。
- **adapter 接口**：沿用 `adapters/contract.py` 的 `TrajectoryProducerAdapter`，新增一条硬约束——**非 pick-one 输出（排序/拒答/三态/defer）必须规范化为 `decision + selected_endpoint + (可选) rank/abstained/defer`**（`docs/评估12算法-缺口审视.md` G3；`docs/横向可比性审视.md` C2）。
- **baseline 清单**：per-step 组先接（Hera/AgentRouter/EdgeRouter/BABR），再 per-query 组（`docs/横向可比性审视.md` §5.1 顺序）；**SBS / Random / always-cloud / always-edge / Oracle** 作为每单元必含的无学习对照（`docs/对话查漏补缺-2026-12-25.md` P1）。
- **提交榜单**：按**评测单元分榜**（per-query / per-step / … 各自一张表），不做跨单元总排名（`docs/横向可比性审视.md` C0/C5）；提交者只需「实现 adapter + 产出一份 device_bank 行 + 跑统一 harness」，与 LLMRouterBench 的「写一个 adaptor 接入榜单」同构。

### C.5 哪些必须真机在线采集、哪些可离线预计算

| 可离线预计算 | 必须真机在线采集 | 可配置/折算 |
|---|---|---|
| 质量矩阵 `answer_table[prefix][model][quant]`（正确率 + tokens） | 延迟 `ttft/itl/total`（含状态修正） | 成本折算模型（设备摊销 + 电费 + API $） |
| 部署静态谱 `device_model_table` 的**标称** ttft/itl/tps | 能耗 `energy_j`（不插电） | 模型单价 / 设备摊销价 / 电费单价 |
| train/test 切分、统一 judge 离线判 `correct` | 热/电量/负载/网络状态快照 `state` | — |
| router 自身开销（决策 token/延迟/算力） | 动态路由决策轨迹（真机 step 行） | — |

### C.6 v0 最小可行路径 + 开放问题

**v0 做什么（最小闭环，与 `docs/评估12算法-缺口审视.md` 阶段 0→1、`docs/对话查漏补缺-2026-12-25.md` 建议下一步一致）：**

1. **先做 per-step 组**（成员最多、最贴近本仓 step 行语义，`docs/横向可比性审视.md` §5.1）：先 AgentRouter / EdgeRouter（已有 adapter + smoke），再 Hera / BABR（写 adapter + 合成信号替身）。
2. **先复现质量维度**：借 TwinRouterBench 静态 track 的 mtrag/qmsum **338 prefix**（AgentRouter 已有 answer_table）作共同 workload，跑通「4 个 per-step 算法在同一质量矩阵上的结构级对比」——这一步是 LLMRouterBench「outcome matrix 离线打分」经验在端侧的**最小落地**。
3. **再接真机三轴**：在质量矩阵之上，为 (device, model) 端点补「延迟/能耗/状态」真机采集（先 EdgeRouter 的延迟轴，当前 `seconds` 占位、`latency_measured=false`，`docs/三轴对比-质量成本延迟.md` §3）。
4. **成本折算 + 门禁**：落地 C.2 成本模型 + `router_overhead` 扣除 + headroom/MARC 门禁。

**量级/工期粗估（【推测/待核实】，非承诺）：**

| 步骤 | 内容 | 量级粗估 |
|---|---|---|
| 1 | per-step 组结构级对比（质量矩阵 + 4 adapter） | 复用已有 smoke 成果起步，先出结构级；Hera/BABR 需新写 adapter，阶段 1 量级（非「1–2 周」，`docs/对话查漏补缺-2026-12-25.md` L68 已纠正） |
| 2 | 真机延迟/能耗采集（含状态快照） | 需真机 + 采集脚本，与步骤 1 并行，阶段 2 量级 |
| 3 | 成本折算 + harness + 分单元榜单 | 阶段 0「评测地基」的 ①③④⑤ 工单（`docs/横向可比性审视.md` §5.4） |

**开放问题（需后续决策或核实）：**

1. 端侧「质量矩阵」的量化档粒度取多细（int4/int8/fp16 是否都建列）？——决定 answer_table 规模。
2. 延迟/能耗的「状态修正」用显式 `state_snapshot` 字段还是隐式随机重采样？——决定可复现性协议。
3. 设备摊销价怎么定（按 $/s？按 $/token？按设备折旧周期？）——端侧货币成本目前无现成统一价。
4. 隐私约束下，端侧 prompt 能否上传云端建质量矩阵（还是只能在设备本地判 `correct`）？——决定 answer_table 的采集方式。【推测/待核实】
5. per-step 组的 ranking/cascade 折算（AgentRouter ranking→选中正确率、BABR defer→defer 成本 h）还没落成统一算子（`docs/横向可比性审视.md` §3.2 已指出）。

### C.7 「LLMRouterBench 成功经验 → 端侧可抄 / 必须不一样」

**可抄 5 条：**

1. **outcome 矩阵 + 离线打分**：把「选模型」决策映射到统一 outcome 矩阵上离线打分，是统一评测的地基（A.2）。端侧把「选 endpoint」决策映射到 `answer_table + device_model_table` 上。
2. **统一标签 + 统一 scorer**：每 dataset 一个 scorer 产出统一 `correct`（A.1#3），端侧照搬。
3. **防泄漏的统一切分**：`split_by_dataset_then_prompt`（同一 prompt 全模型绑一起），端侧照搬（A.1#6）。
4. **三模块 harness + adaptor 契约**：Collector/Evaluator/Adaptor + 「写一个 adaptor 接入一个算法」，端侧已有同构物（A.1#7、C.4）。
5. **headroom/门禁 + 好 baseline**：先报「路由可行性」再报增益，baseline 含 SBS/Random/Oracle（A.4#7、C.3）。

**必须不一样 5 条：**

1. **矩阵维度**：二维 `(query × model)` → 四维 `(query × (device, model, deployment) × state)`，且质量/延迟/能耗/成本四维要**拆开处理**（B.3）。
2. **成本口径**：统一 API `$` 价 → 「设备摊销 + 电费 + 上云 API $」的折算模型，且要扣 `router_overhead`（B.1、C.2）。
3. **延迟从「近似第三轴」升为「真测第一性轴」**：LLMRouterBench 延迟是「indicative」，端侧延迟/能耗是核心差异化，必须真机采（A.3、B.1）。
4. **可复现性纪律**：LLMRouterBench 云端可重复调用，端侧硬件状态时变，须加「多 seed 重采 + 状态快照 + 置信区间/McNemar」（B.1、`docs/对话查漏补缺-2026-12-25.md` P0）。
5. **决策单元/拓扑**：云端只「选模型」，端侧是「选 (device, model) 端点」的 step 级决策 + 端边云三层拓扑，输出含排序/拒答/defer 等非 pick-one（B.2、`docs/评估12算法-缺口审视.md` G3/G14）。

---

## D. 结论 + 建议

**Top 建议（若从 0 开始做端侧统一评测）：**

1. **别造「一张统一矩阵」，造「四张按维度拆开的表」**（answer_table 质量 + device_model_table 延迟/能耗静态谱 + state 在线快照 + cost_model 折算），否则会重蹈 LLMRouterBench「延迟只能估算」的覆辙，且无法表达端侧的真实约束。
2. **先用质量维度跑通最小闭环，再补真机三轴**：借 TwinRouterBench 338 prefix 的 answer_table，把 per-step 组 4 个算法在「质量矩阵」上先对齐（LLMRouterBench 经验的可移植部分），真机延迟/能耗并行新采（差异化部分）。这比「先搭完整三轴框架」更快出可发表结果。
3. **把评测纪律前置**：routeability 门禁（headroom）、baseline 含 SBS/Random/always-X、seed 多跑 + 显著性、license 逐个核实，作为 harness 的强制步骤而非事后补。
4. **成本模型显式两行记账**：`模型成本` 与 `router_overhead` 分开，CostSave 先扣 router 开销再画帕累托，否则「端侧路由省电/省钱」的结论会虚高。

**Top 风险：**

1. **维度灾难 / 采集成本失控**：`(query × model × device × deployment × state)` 全矩阵不可行；若不加「按维度拆 + 状态随机采样」的约束，真机采集量会爆炸。
2. **可复现性崩塌**：端侧硬件状态时变，若无「多 seed + 状态快照 + 置信区间」协议，同一算法两次跑不出可比数字，榜单失去公信力。
3. **成本口径无共识**：端侧「设备摊销 + 电费」没有像 OpenRouter 那样的统一价，折算模型若不定死，跨算法成本横比会退回「8 种口径各自为政」的老问题。
4. **旧真机数据救不回质量闭环**：本仓 7960 行全同模型 m0 + correct 缺位，只能做设备观测底账；per-step 质量-成本-延迟闭环必须**新采**多模型 + correct + 真延迟数据（`docs/对话查漏补缺-2026-12-25.md` §2.2），不能指望补标。
5. **「统一」的过度承诺**：即使最小统一，仍隐含共享 harness + judge + 成本模型（`docs/评估12算法-缺口审视.md` 阶段 0 的量级），不是「薄协议」零成本；第一版只承诺「结构级横比」，不承诺「复现各论文数值」（G17）。

---

## 附：证据速查

**LLMRouterBench 论文 arXiv 2601.07206**：§1（成本、API 依赖）、§3（三模块框架）、§3.1（模型池 + OpenRouter/官方价）、§3.4（AvgAcc/Gain@b/Gap@O/CostSave/ParetoDist，Eq.11/15/16/30/43）、§4（核心发现：模型互补、Gap@O 主因 model-recall）、§4.2.2（延迟近似第三轴）、Limitations（延迟 indicative）。

**ynulihao/LLMRouterBench 仓库**：
- `README.md` L45（规模）、L62（标准字段）、L64/L214-L261（Collector/Evaluator/Adaptor）、L76-L95（指标）、L308-L357（模型池 + 单价）、L263-L306（数据集）、L361-L435（结果 JSON 结构）、L394-L411（`results/bench/<dataset>/<split>/<model>/<timestamp>.json`）。
- `baselines/README.md` L352-L390（`BaselineRecord` 13 字段）、L112-L142（`split_by_dataset_then_prompt` 防泄漏）、L449-L461（8 个 adaptor）、L663-L711（新增算法步骤）。
- `config/baseline_config.yaml` L29（datasets 白名单）、L33（models 白名单）、L65-L73（七列选择）。
- `LICENSE` L1（MIT）、L23-L25（第三方数据沿用原 license）。

**meijamke/baseline-papers**：`notes/2601.07206-LLMRouterBench.md`（全文级口径）、`BENCHMARKS.md` §1.2（RouterWorld Eq.1/3）、§1.3（LLMRouterBench）、§4（指标速查）；`EVAL_METHODS.md`（12 篇评测方法 + 横向小结）。

**本仓 device-router-bench**：`README.md` L5-L9（三层）、L121-L143（adapter 契约）、`ARCHITECTURE.md` §3/§6（三层 + 决策）、`device_schema.json`（step 行 required + 可选扩展）、`docs/横向可比性审视.md`（v2：单元分组 + C0-C6 + answer_table）、`docs/评估12算法-缺口审视.md`（G1-G17 + 阶段 0-3）、`docs/对话查漏补缺-2026-12-25.md`（P0 漏项 + 建议下一步）、`docs/三轴对比-质量成本延迟.md`（三轴口径）。
