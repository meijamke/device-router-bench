# answer_table 质量矩阵 · 数据卡（T1）

> 日期：2026-12-25
> 工单：issue #37「T1 统一多模型评测集 + answer_table（质量矩阵）落地」
> 依据：`docs/LLMRouterBench经验-端侧统一评测.md` §C.2、`docs/端侧统一评测-风险登记.md` §1（T1）
> 离线文件：`data/answertable/answer_table.json`（由 `python -m answertable.build` 生成）

## 1. 数据契约

`answer_table[prefix_id][model_id][quant_id] = { correct, tokens_in, tokens_out }`

| 字段 | 含义 |
|---|---|
| `prefix_id` | router-visible 前缀键（TwinRouterBench 记录 `id`） |
| `model_id` | 模型抽象档位（`m0`强 / `m1`弱 / `m2`中，与 `models.json` 一致） |
| `quant_id` | 量化档（`fp16`/`int8`/`int4`；量化会改变正确率，是 T1 相对 AgentRouter answer_table 的新增列） |
| `correct` | `True`/`False`（已判定）；`None`（尚未判定，采集占位，不猜） |
| `tokens_in` / `tokens_out` | 模型输入 / 输出 token 数（API `usage`，供成本估算） |

候选列清单见 `answertable/candidates.json`（配置层，具体模型名只在这里出现）。

## 2. 覆盖范围

| workload | prefix 数 | scenario | 判分方式 |
|---|---|---|---|
| mtRAG | 193 | `rag_multiturn`（多轮 RAG，reference passages + 对话） | open-ended LLM-judge |
| QMSum | 145 | `meeting_query_summarization`（会议查询式摘要） | open-ended LLM-judge |
| **合计** | **338** | — | — |

- 来源：TwinRouterBench 静态 track `question_bank.jsonl`（Hugging Face
  `Amorph/TwinRouterBench`；GitHub `CommonstackAI/TwinRouterBench` 的
  `data/static/question_bank.jsonl` 同内容）。
- 文件 SHA-256：`7e2870b5e2e5c801f6444c05a4311c9c9010e965016f6938f0bb5abc226252d0`，
  970 行（全 5 workload）；下载 + SHA-256 + 行数三重校验（`python -m answertable.workload`）。
- 记录只含 router-visible `messages` 前缀与 gold 路由档位 `target_tier`
  （low/mid/mid_high/high → 0/1/2/3），**不含黄金参考答案**。
- 338 条为 per-step 组（Hera/AgentRouter/EdgeRouter/BABR）共同 workload，供 4 个算法
  在同一质量矩阵上做结构级对齐（验收标准 1）。

## 3. judge / scorer（统一 `correct`，逐实例可复算）

三档由 `answertable/judge.py` 的 `judge_correct` 按 workload / 显式 `method` 分派：

| 方法 | 适用 | 确定性 | 说明 |
|---|---|---|---|
| `exact_match` | 有标准答案的子集 | 确定性 | 归一化（去空白/大小写/收尾标点）后精确比对 |
| `arithmetic` | 算术答案子集 | 确定性 | 抽末尾数值按相对容差比对（TwinRouterBench 式优先）；无数值可抽返回 `None` 不猜 |
| `open_ended` | mtRAG / QMSum 开放域 | LLM-judge（固定模型 + 固定 prompt） | 沿用 TwinRouterBench `open_ended_judge_v1` 提示词，判 faithfulness / appropriateness / completeness |

- mtRAG / QMSum 均属开放域，用**同一个** judge：固定模型（`model:deepseek-v4-pro:v1`）
  + 固定 prompt rubric（`answertable/judge.py` 的 `OPEN_ENDED_JUDGE_PROMPT`，一字不差取自
  TwinRouterBench `twinrouterbench/data_generation/prompts/open_ended_judge_v1.txt`，Apache-2.0）。
- 逐实例可复算：确定性 scorer 是纯函数；LLM-judge 固定 prompt + 模型 + 协议，并把
  judge 原始结构化裁决记进 `evidence`（faithfulness/appropriateness/completeness/
  evidence_conflict/uncertain）供复算审计。
- `correct=None` 只表示「尚未判定」（无 judge client / 解析失败 / 确定性 scorer 无把握），
  不猜、不进质量对比（与 `score.py` 的 `correct is None` 语义一致）。

## 4. train/test 切分（防泄漏）

`split_by_dataset_then_prompt`（`answertable/split.py`）：

- 按 dataset 分组（mtrag / qmsum 各一层）；
- 组内按 **binding key** 切分：mtrag 的同一 conversation（`<hash>_turn_<N>` 的前缀）、
  qmsum 的同一 meeting（`<meeting_id>_<kind>_<index>` 的前缀）共享历史 / transcript，
  必须同进 train 或 test，防泄漏；
- 同一 prefix 的全模型评估天然绑一起（answer_table 以 `prefix_id` 为键）。

默认参数：`seed=0`、`train_frac=0.8`；本文件附带的离线表切分结果为
**train 267 / test 71**（binding group 共 111 个，泄漏组 0）。

## 5. license 结论（联动 T7）

借用数据集逐个核实：

| 数据集 | license | 出处 |
|---|---|---|
| TwinRouterBench（静态 track） | **Apache-2.0** | GitHub `CommonstackAI/TwinRouterBench`（LICENSE）；HF `Amorph/TwinRouterBench` 数据集卡未单列 license 字段，同源内容 |
| mtRAG | **Apache-2.0** | `IBM/mt-rag-benchmark`（Multi-Turn RAG Benchmark） |
| QMSum | **MIT** | `Yale-LILY/QMSum` |

- 本仓代码自建部分沿用仓库既有约定（见根 `README.md` / `ARCHITECTURE.md` 的红线）。
- 借用数据不下发进 git：`question_bank.jsonl` 下载到仓库外缓存
  （`~/.cache/device-router-bench/twinrouterbench/`，SHA-256 固定），离线表只落派生结构。

## 6. 采集状态与后续

- `answer_table.json` 已由 T8 用 AgentRouter 本机缓存回填（`meta.backfill` 溯源，
  `run_at=2026-12-25`）：338 prefix 全量、1014 单元格（338 × m0/m1/m2 × fp16）的
  `correct` 已回填 —— **True 729 / False 282 / None 3**（超时/失败未判定的 3 个
  原样保留，不猜成 False，与 `score.py` 的 `correct is None` 语义一致）；
  `tokens_in`/`tokens_out` 已回填 1007 个，其余 7 个为失败调用、usage 缺失保留 0。
- 回填只改 `correct`/`tokens`，不改 `meta.split`/`candidates`/`judge` 结构；
  routeability 门禁（`routeability.py`）按「仅 True 算对、None 不猜」重算，
  见 `docs/routeability重审-2026-12-26.md`。
- 结构不变，不影响 4 算法结构对齐；换数据源后重跑
  `python -m answertable.backfill --cache-dir <AgentRouter cache>` 即可。
