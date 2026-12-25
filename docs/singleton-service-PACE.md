# singleton · service · PACE（只描述，作延迟轴 / 服务级 cascade 代表对照，不进排名）

> 日期：2026-12-25
> 工单：issue #49「[拆解·阶段3] T13 singleton 组只描述/对 oracle 比/gate」
> 复用：`docs/横向可比性审视.md` §3.6（service 组）+ §5.3（singleton 组处理）+
> `docs/评估12算法-缺口审视.md` §2.1 ⑦（PACE 逐篇）+ §3 G17（结构正确性 vs 论文数值可比性）。
> 本文档只出「只描述」单页，**不进排名**、不产 leaderboard、不承诺复现论文数值。

## 0. 一句话结论

PACE 是 service 组唯一成员（singleton），组内无可比对象；只作**延迟轴 / 服务级 cascade 的
代表性对照**（只描述，不对 oracle 比），**不进跨组排名**。其「延迟第一性」目标（PTFR/PL）
可作统一延迟谱的参考口径，但真实 cache/retrieval 打分、真实 LLM-judge Q、真实在线 TTFT/负载
均缺——数值默认 **N/A**，只承诺「决策结构正确性」。

## 1. 归类与决策语义

| 维度 | 值 |
|---|---|
| arXiv | 2609.10372 |
| 评测单元 | service（singleton，组内唯一成员） |
| 路由范式 | cascade（服务级：cache / retrieval / LLM 三级 + filler） |
| 决策语义子类 | 每请求三级级联 `cache / retrieval / LLM` + filler 启动 |
| 判决档（harness） | `参考`（只描述，延迟轴代表性对照） |

## 2. 描述（输入 / 输出 / 训练 / 口径）

- **输入**：query + cache_score + retrieval_score + elapsed_s；在线 TTFT EWMA + 到达率 → 负载
  指数 λ；波动分类器 vol(q)；filler first_frame_time（`ScoreProvider` / `LoadMonitor` /
  `Filler` 三注入接口 + 合成替身 `HashingScoreProvider`/合成负载/`ConstantFiller(0.4)`）。
- **输出**：level/endpoint + filler_launched/shown + waiting_budget + PTFR/PL + load_index +
  thresholds。
- **训练**：无拟合参数（式(1)–(11) 逐字转写）。
- **口径**：
  - 质量 = LLM-as-judge（E[Q] ≥ Q0）；
  - 成本 = 每请求 token（bench 定价为 $，约束项）；
  - 延迟 = PTFR/PL **独立主目标轴**；真实 Q/C 离线不计算，仅留 `constraints_satisfied`。

## 3. 只描述（延迟轴 / 服务级 cascade 代表对照）

- 它在本仓的价值是「延迟第一性」代表：PTFR（first token 时间）/ PL（完成时间）可作为统一
  延迟谱的**参考口径**，与本仓 RouterWorld Eq.1 `latency = TTFT + (N−1)·ITL` 对齐。
- 决策对象是异构服务层级（cache / 检索 / LLM），与本仓「pick one (device, model) endpoint」
  的 step 行契约不直接对齐（G3）→ 只描述、不进排名、不对 oracle 比。
- 当前 cache/retrieval 打分、LLM-judge Q、在线 TTFT/负载均合成/缺位 → 延迟轴数值 **N/A**。

## 4. 结构正确性 vs 论文数值可比性（G17 两栏）

| 维度 | 算法结构正确性（本仓能断言） | 与论文数值可比性（默认 N/A） |
|---|---|---|
| 决策结构 | 三级级联 + filler 的式(1)–(11) 无拟合参数，可逐字转写 | N/A |
| 质量 | LLM-as-judge（E[Q] ≥ Q0）定义已登记 | N/A（真实 judge Q 缺位） |
| 成本 | 每请求 token（bench 定价 $，约束项） | N/A（真实 cache/retrieval 打分缺位） |
| 延迟 | PTFR/PL 独立主目标轴（可作统一延迟谱参考口径） | N/A（真实在线 TTFT/负载缺位） |

## 5. 缺项（先补什么）

1. 真实 cache/retrieval 打分。
2. 真实 LLM-judge Q。
3. 真实在线 TTFT / 负载。

## 6. 不进排名声明

- **service 组不产 leaderboard，不产跨单元总排名。**
- 本页仅「只描述」（延迟轴 / 服务级 cascade 代表对照），任何缺项如实标 N/A，不猜、不编造数值。
