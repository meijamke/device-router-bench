# license 核实清单（借用 benchmark 逐个核实）

> 日期：2026-12-25
> 工单：issue #43「T7 评测纪律：seed 多跑 + 显著性 + license 逐个核实」
> 依据：`docs/对话查漏补缺-2026-12-25.md` §2.1（license 未查）、`docs/端侧统一评测-风险登记.md` R5、
> `docs/LLMRouterBench经验-端侧统一评测.md` §A.3（LLMRouterBench LICENSE 勘误）。
> 本文档是借用 benchmark 的 license **权威核实清单**；`data/answertable/datacard.md` §5 的 license 结论联动到本表。

---

## 1. 结论速查

| benchmark | 官方仓库 | 仓库 license（SPDX） | 结论 | 说明 |
|---|---|---|---|---|
| **TwinRouterBench** | `CommonstackAI/TwinRouterBench` | **Apache-2.0** | ✅ 可借 | 静态 track 970 prefix / 520 实例；本仓已借其 mtrag/qmsum 338 prefix（T1） |
| **RouterBench** | `withmartian/routerbench` | **MIT** | ✅ 可借 | 405,467 样本 / 8 数据集；AIQ/NDCH 指标复用无需再分发数据 |
| **LLMRouterBench** | `ynulihao/LLMRouterBench` | **NOASSERTION**（API 检测）／LICENSE 实际为 MIT（代码/自建数据）+ 第三方数据沿用原 license | ⚠️ 可借（有条件） | 代码/自建数据 MIT；第三方数据集须逐个沿用各自 license（`LICENSE` L23-L25） |
| **RouterArena** | `RouteWorks/RouterArena` | **Apache-2.0** | ✅ 可借 | 活跃（2026-12 仍提交）；对应论文/维度/数据规模三项仍需单独核实 |
| **CodeRouteBench** | `sangfor-ai-infra-research/CodeRouteBench` | **MIT** | ✅ 可借 | 0★ 但 license 明确；规模小 |
| **RouteabilityBench** | `sebastianlu0414/RouteabilityBench` | **无 license** | ❌ 不可借（该仓库） | 0★、空仓库、无 license，疑似非官方/占位；headroom 门禁来自论文（RAP 五诊断），不依赖此仓库 |
| **RouterWorld** | 官方仓库 **待核实** | **待核实** | ⏳ 待核实 | 论文 2610.26511 未给官方 URL；同名 `deltanedas/routerworld`（GPL-3.0）与论文无关 |
| **RouterEval** | **待核实** | **待核实** | ⏳ 待核实 | 不在 baseline-papers 125 篇内；`test_router.py` 输出口径（mu/vb/ep）待读论文核实 |

**红线**：⏳「待核实」与 ❌「不可借」的 benchmark，借数据/复现前必须先补齐结论；未核实前不得在「外部可复现 track」上引用其数据或宣称可再分发。

---

## 2. 逐条核实记录（证据 = 2026-12-25 GitHub API 快照）

| benchmark | 仓库 | stars | license（SPDX） | 核实动作 |
|---|---|---|---|---|
| TwinRouterBench | `CommonstackAI/TwinRouterBench` | 38 | Apache-2.0 | GitHub API `license.spdx_id`；T1 `data/answertable/datacard.md` §5 已读 LICENSE |
| RouterBench | `withmartian/routerbench` | 195 | MIT | GitHub API `license.spdx_id` |
| LLMRouterBench | `ynulihao/LLMRouterBench` | 152 | NOASSERTION | GitHub API `license.spdx_id`=NOASSERTION；`docs/LLMRouterBench经验-端侧统一评测.md` §A.3 已实际读 `LICENSE`（MIT + 第三方沿用原 license） |
| RouterArena | `RouteWorks/RouterArena` | 172 | Apache-2.0 | GitHub API `license.spdx_id` |
| CodeRouteBench | `sangfor-ai-infra-research/CodeRouteBench` | 0 | MIT | GitHub API `license.spdx_id` |
| RouteabilityBench | `sebastianlu0414/RouteabilityBench` | 0 | （无） | GitHub API `license.spdx_id`=null；`docs/对话查漏补缺-2026-12-25.md` §1.1#9 |
| RouterWorld | 官方仓库待核实 | — | — | GitHub 仓库搜索仅命中 `deltanedas/routerworld`（GPL-3.0，与论文无关） |
| RouterEval | 待核实 | — | — | `docs/对话查漏补缺-2026-12-25.md` §1.1#3 |

### 2.1 底层数据集 license（TwinRouterBench 各 workload 内嵌）

| 数据集 | license | 出处 |
|---|---|---|
| mtRAG | **Apache-2.0** | `IBM/mt-rag-benchmark` |
| QMSum | **MIT** | `Yale-LILY/QMSum` |
| SWE-bench / BFCL / PinchBench（TwinRouterBench 其余 workload） | **待逐个核实** | 各自仓库 license（本轮未逐条确认，标待核实） |

> 规则：基准框架的 license 与内嵌数据集的 license **分属**——框架 Apache-2.0/MIT 不等价于数据可再分发；
> 内嵌第三方数据集须沿用其各自 license（与 LLMRouterBench `LICENSE` L23-L25 同一原则）。

---

## 3. 核实方法（可复跑）

- 逐条用 GitHub REST API `GET /repos/{owner}/{repo}` 的 `license.spdx_id` 字段核实，快照日期记入上表；
- API 检测为 `NOASSERTION`（非标准/混合 license）的，须实际读仓库 `LICENSE` 原文再下结论（LLMRouterBench 即此例）；
- 同名/疑似非官方仓库与论文官方仓库分列，官方 URL 未给的记「待核实」，不张冠李戴。

---

## 4. 与本仓其它文档的关系

- `data/answertable/datacard.md` §5：TwinRouterBench / mtRAG / QMSum 三条 license 结论，与本表一致；
- `docs/对话查漏补缺-2026-12-25.md` §2.1：LLMRouterBench「NOASSERTION」已勘误为「MIT + 第三方沿用原 license」；
- 可复现性（seed/版本冻结/结果归档）见 `docs/评测纪律-可复现性与显著性.md`。
