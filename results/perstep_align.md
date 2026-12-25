# per-step 组结构级对齐（T8）

## 1. routeability 门禁（先报，横比前必过）

- headroom=0.042254，判决=not-routeable；单模型最优=0.929577，oracle=0.971831
- baseline 集（vs SBS 增益）：SBS=0.929577；Random=0.676056；always-cloud=0.929577；always-edge=0.478873；Oracle=0.971831

## 2. per-step 组一张表（两行成本 + defer）

| 算法 | 决策语义 | RowPass | TrajPass | 路由正确率 | 模型成本 | router_overhead | defer(n/h) | L-DCG | 判决 |
|---|---|---|---|---|---|---|---|---|---|
| Hera | pick-one（二值 device/cloud） | 0.7324 | 0.7324 | 0.7324 | 缺失 | 缺失 | 0/0 | 缺失 | 真比 |
| AgentRouter | ranking（两层排序） | 0.7324 | 0.7324 | 0.7324 | 缺失 | 缺失 | 0/0 | 缺失 | 参考 |
| EdgeRouter | pick-one（+fallback） | 0.9296 | 0.9296 | 0.9296 | 缺失 | 缺失 | 0/0 | 缺失 | 真比 |
| BABR | cascade + defer-human | 0.7708 | 0.7708 | 0.7708 | 缺失 | 缺失 | 23/0 | 缺失 | 参考 |

## 3. 组内帕累托（+ L-DCG，见第 2 列表）

- 无可用点（成本轴占位/未定价 → 帕累托暂缺，结构级如实标注）

> 质量矩阵判定覆盖：judged 213 / unjudged 0（correct 已从 AgentRouter 缓存回填，None 保留不猜）
> RowPass/TrajPass/路由正确率 = 真实值；routeability 门禁 headroom=0.042254 → not-routeable
> ranking/defer 折算已落地：AgentRouter→选中模型正确率、BABR defer→defer 成本 h（占位 0.0）
> 成本轴仍占位：云价 price_usd_per_mtok 为占位相对值、端侧 amort/wh 为 null → 帕累托暂缺（成本轴占位，非结构缺失；tokens_in/out 已回填，待真实单价回填即可折算 $）