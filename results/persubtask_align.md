# per-subtask 组结构级对齐（T12）

## 1. routeability 门禁（先报，横比前必过）

- headroom=0.042254，判决=not-routeable；单模型最优=0.929577，oracle=0.971831
- baseline 集（vs SBS 增益）：SBS=0.929577；Random=0.676056；always-cloud=0.929577；always-edge=0.478873；Oracle=0.971831

## 2. per-subtask 组一张表（learned vs harness 分开描述；两行成本）

| 算法 | 范式 | 决策语义 | RowPass | 路由正确率 | 模型成本 | router_overhead | net | L-DCG | 判决 |
|---|---|---|---|---|---|---|---|---|---|
| RSI-Router | learned（注入规则 · 能力上限对照） | pick-one（子任务粒度） | 0.6761 | 0.6761 | 缺失 | unknown / 未定价 | 缺失 | 缺失 | 真比 |
| Delegent | harness（确定性角色映射 · 非 learned） | 委派（确定性角色映射） | 0.7324 | 0.7324 | 缺失 | unknown / 未定价 | 缺失 | 缺失 | 参考 |

## 3. 组内帕累托（+ L-DCG，见第 2 列表）

- 无可用点（成本轴占位/未定价 → 帕累托暂缺，结构级如实标注）

## 4. CostSave 扣与不扣（contrast：gross → net）

| 算法 | gross CostSave（未扣） | router_overhead | net CostSave（已扣） |
|---|---|---|---|
| RSI-Router | 缺失 | unknown / 未定价 | 缺失 |
| Delegent | 缺失 | unknown / 未定价 | 缺失 |

> 质量矩阵判定覆盖：judged 213 / unjudged 0（correct 已回填，None 保留不猜）
> RowPass/路由正确率 = 真实值；routeability 门禁 headroom=0.042254 → not-routeable
> learned vs harness 分开描述、不硬比：RSI-Router=learned（注入规则跑能力上限对照），Delegent=harness（确定性角色映射，无路由信号可评）
> Delegent frontier 委派折算为强档 m0（与 RSI large 同轴），slm 委派为端侧 m1；两算法结论按范式分开叙述
> router_overhead 实际记账（P0-3）：决策时间/token/调用已登记（per-subtask 组均 unknown 不编造）；折算 $ 单价未定价 → overhead $ 暂缺
> 成本轴仍占位：云价 price_usd_per_mtok 为占位相对值、端侧 amort/wh 为 null → 帕累托暂缺（成本轴占位，非结构缺失；tokens_in/out 已回填，待真实单价回填即可折算 $）