# per-step 组结构级对齐（T8）

## 1. routeability 门禁（先报，横比前必过）

- headroom=0.0，判决=not-routeable；单模型最优=0.0，oracle=0.0
- baseline 集（vs SBS 增益）：SBS=0.0；Random=0.0；always-cloud=0.0；always-edge=0.0；Oracle=0.0

## 2. per-step 组一张表（两行成本 + defer）

| 算法 | 决策语义 | RowPass | TrajPass | 路由正确率 | 模型成本 | router_overhead | defer(n/h) | L-DCG | 判决 |
|---|---|---|---|---|---|---|---|---|---|
| Hera | pick-one（二值 device/cloud） | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0/0 | 缺失 | 参考（结构级：correct 未判定，无质量结论） |
| AgentRouter | ranking（两层排序） | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0/0 | 缺失 | 参考（结构级：correct 未判定，无质量结论） |
| EdgeRouter | pick-one（+fallback） | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0/0 | 缺失 | 参考（结构级：correct 未判定，无质量结论） |
| BABR | cascade + defer-human | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 23/0 | 缺失 | 参考（结构级：correct 未判定，无质量结论） |

## 3. 组内帕累托（+ L-DCG，见第 2 列表）

- 无可用点（质量轴缺失 → 帕累托暂缺，结构级如实标注）

> 结构级先行：T1 answer_table 的 correct 全 None、tokens 0（占位）
> RowPass/TrajPass/路由正确率 = 缺失（未判定），门禁 headroom=0 → not-routeable，不声称质量结论
> ranking/defer 折算已落地：AgentRouter→选中模型正确率、BABR defer→defer 成本 h（占位 0.0）
> 真实 correct/tokens 待采集管道回填后重跑，结构不变