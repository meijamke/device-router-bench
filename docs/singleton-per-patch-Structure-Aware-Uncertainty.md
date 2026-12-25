# singleton · per-patch · Structure-Aware-Uncertainty（只描述 + 对 oracle 比，不进排名）

> 日期：2026-12-25
> 工单：issue #49「[拆解·阶段3] T13 singleton 组只描述/对 oracle 比/gate」
> 复用：`docs/横向可比性审视.md` §3.5（per-patch 组）+ §5.3（singleton 组处理）+
> `docs/评估12算法-缺口审视.md` §2.1 ⑩（Structure-Aware 逐篇）+ §3 G17（结构正确性 vs 论文数值可比性）。
> 本文档只出「描述 + 对 oracle 比」单页，**不进排名**、不产 leaderboard、不承诺复现论文数值。

## 0. 一句话结论

Structure-Aware-Uncertainty 是 per-patch 组唯一成员（singleton），组内无可比对象；只作
「描述 + 对 oracle 比」（Pass Rate / Gap Recovery），**不进跨组排名**。真实逐 token 熵未接、
训练标签合成（RISK_SPIKE 注入）、4open.science 复现包 401、延迟全文 0 命中——故对 oracle 比的
数值默认 **N/A**，只承诺「决策结构正确性」（AST 结构为真实计算）。

## 1. 归类与决策语义

| 维度 | 值 |
|---|---|
| arXiv | 2612.22031 |
| 评测单元 | per-patch（singleton，组内唯一成员） |
| 路由范式 | pick-one（风险 gate） |
| 决策语义子类 | 每 patch `risk → local/cloud`，risk>threshold→cloud |
| 判决档（harness） | `参考`（对 oracle 比） |

## 2. 描述（输入 / 输出 / 训练 / 口径）

- **输入**：生成代码 + 逐 token 熵 H_t（全词表 p_t(v)）→ 注入/合成；AST 结构
  （11 类 × depth × reverse depth）→ stdlib `ast` 真实计算；29 特征 = 8 全局 + 9 cell 分位 +
  12 轴向；训练标签合成（RISK_SPIKE 注入）。
- **输出**：`RouteDecision{risk, endpoint ∈ {local, cloud}, routed}`；risk>threshold→cloud。
- **训练**：LR + RandomForest 平均 + 无监督分位数对齐；sklearn → stdlib 有意降级。
- **口径**：
  - 质量 = Pass Rate（功能正确率）+ Gap Recovery；
  - 成本 = 算力（cloud calls + tokens，非货币）；
  - **延迟缺位（C，全文 0 命中）**。

## 3. 对 oracle 比（Pass Rate / Gap Recovery）

组内只有它一个，唯一有意义的对照是「对 oracle 比」：用路由后的 Pass Rate 与理想 oracle 比，
报告 **Pass Rate / Gap Recovery**（相对 oracle 的功能正确率回收量）。

- 当前真实 token 熵未接、训练标签合成、复现包 401 → 两个指标数值 **N/A**。
- 该对照只作诊断轴，**不产生任何排名**。

## 4. 结构正确性 vs 论文数值可比性（G17 两栏）

| 维度 | 算法结构正确性（本仓能断言） | 与论文数值可比性（默认 N/A） |
|---|---|---|
| 决策结构 | AST 结构（真实计算）→ 风险 gate 的决策链可从论文转写 | N/A |
| 质量 | Pass Rate / Gap Recovery 指标定义已登记为诊断轴 | N/A（熵合成 + 标签合成 + 复现包 401） |
| 成本 | 算力（cloud calls + tokens，非货币），如实标「相对值」 | N/A |
| 延迟 | 论文全文 0 命中，如实标「延迟缺位」 | N/A |

## 5. 缺项（先补什么）

1. 真实逐 token 熵（否则 H_t 用合成替身）。
2. 真实训练标签（当前 RISK_SPIKE 合成注入）。
3. 延迟轴（论文全文 0 命中，需另行定义）。
4. 复现包（4open.science 401 无法下载 → 本地论文复现）。

## 6. 不进排名声明

- **per-patch 组不产 leaderboard，不产跨单元总排名。**
- 本页仅「描述 + 对 oracle 比」，任何缺项如实标 N/A，不猜、不编造数值。
