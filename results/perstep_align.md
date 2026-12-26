# per-step 组结构级对齐（T8）

## 1. routeability 门禁（先报，横比前必过）

- headroom=0.042254，判决=not-routeable；单模型最优=0.929577，oracle=0.971831
- baseline 集（vs SBS 增益）：SBS=0.929577；Random=0.676056；always-cloud=0.929577；always-edge=0.478873；Oracle=0.971831

## 2. per-step 组一张表（两行成本：模型成本 / router_overhead / net + defer）

| 算法 | 决策语义 | RowPass | TrajPass | 路由正确率 | 模型成本 | router_overhead | net | defer(n/h) | L-DCG | 判决 |
|---|---|---|---|---|---|---|---|---|---|---|
| Hera | pick-one（二值 device/cloud） | 0.7324 | 0.7324 | 0.7324 | 0.00019 | unknown / 未定价 | 0.00019 | 0/0 | 缺失 | 真比 |
| AgentRouter | ranking（两层排序） | 0.7324 | 0.7324 | 0.7324 | 0 | 0.095–0.134ms / 公开 / 未定价 | 0 | 0/0 | 缺失 | 参考 |
| EdgeRouter | pick-one（+fallback） | 0.9296 | 0.9296 | 0.9296 | 0 | unknown / 未定价 | 0 | 0/0 | 缺失 | 真比 |
| BABR | cascade + defer-human | 0.7708 | 0.7708 | 0.7708 | 0 | unknown / 未定价 | 0 | 23/0 | 缺失 | 参考 |

## 3. 组内帕累托（+ L-DCG，见第 2 列表）

- hera: quality=0.7323943661971831, cost=0.00019001408450704225
- agentrouter: quality=0.7323943661971831, cost=0.0
- edgerouter: quality=0.9295774647887324, cost=0.0（前沿）
- babr: quality=0.7708333333333334, cost=0.0
- AIQ=0.9295774647887323，hypervolume=0.00017663281095020827

## 4. CostSave 扣与不扣（contrast：gross → net）

| 算法 | gross CostSave（未扣） | router_overhead | net CostSave（已扣） |
|---|---|---|---|
| Hera | 0 | unknown / 未定价 | 缺失 |
| AgentRouter | 0 | 0.095–0.134ms / 公开 / 未定价 | 缺失 |
| EdgeRouter | 0 | unknown / 未定价 | 缺失 |
| BABR | 0 | unknown / 未定价 | 缺失 |

> 质量矩阵判定覆盖：judged 213 / unjudged 0（correct 已从 AgentRouter 缓存回填，None 保留不猜）
> RowPass/TrajPass/路由正确率 = 真实值；routeability 门禁 headroom=0.042254 → not-routeable
> ranking/defer 折算已落地：AgentRouter→选中模型正确率、BABR defer→defer 成本 h（占位 0.0）
> router_overhead 实际记账（P0-3）：决策时间/token/调用已登记（AgentRouter 公开 0.095–0.134ms，其余 unknown 不编造）；折算 $ 单价未定价 → overhead $ 暂缺，CostSave 先扣逻辑已落地、数值待单价回填
> 成本轴已回填真实云价（m0=DeepSeek-V4.1-Flash $0.15/$0.6 per M；m1/m2=Qwen2.5 已下架→null）+ 端侧摊销/电费假设；云步 model_cost 用 answer_table tokens 折算，端侧步 seconds 仍占位（0）→ 端侧成本≈0、如实标 assumption
> CostSave 仅 m0 有真实价（m1/m2 已下架）→ gross 为 0/缺失（target 也是 m0，无可比的更便宜替代）；net 需先扣 router_overhead（overhead $ 暂缺）→ 暂缺失，不夸大「路由省钱」