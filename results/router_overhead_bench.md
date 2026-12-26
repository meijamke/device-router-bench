# router_overhead 本机计时（结构替身，非论文真实 score）

## 1. 结构替身计时（median / p95，ms/次决策）

| 决策函数（结构替身） | median_ms | p95_ms | min_ms | max_ms |
|---|---|---|---|---|
| agentrouter_ranking_score_ms | 0.0007923 | 0.0008581 | 0.0007664 | 0.0009451 |
| edgerouter_pick_one_ms | 0.0007324 | 0.0007335 | 0.0007315 | 0.0007338 |
| agentrouter_adapter_convert_step_ms | 0.0067 | 0.007098 | 0.006543 | 0.008643 |

## 2. 登记表交叉对照（权威值）

| 算法 | 登记 status | 决策时间 | source |
|---|---|---|---|
| agentrouter | public | 0.095–0.134ms | AgentRouter score 前向 0.095–0.134ms（docs/对话查漏补缺-2026-12-25.md §2.1，转引自 baseline-papers/BENCHMARKS.md §2.2） |
| edgerouter | unknown | unknown | 无公开决策时延，不编造（本仓 seconds 亦为占位 latency_measured=false） |

> 计时对象 = 本仓结构替身决策函数 + adapter convert_step（非论文真实 score 前向）。登记表 router_overhead.json 的 status 才是权威：AgentRouter=public (0.095–0.134ms)、EdgeRouter=unknown。接入真实 score 前向后把替身换成真函数即可得 measured 数字。