# singleton · per-request · Pro-Router（只描述 + 对 oracle 比，不进排名）

> 日期：2026-12-25
> 工单：issue #49「[拆解·阶段3] T13 singleton 组只描述/对 oracle 比/gate」
> 复用：`docs/横向可比性审视.md` §3.3（per-request 组）+ §5.3（singleton 组处理）+
> `docs/评估12算法-缺口审视.md` §2.1 ⑤（Pro-Router 逐篇）+ §3 G17（结构正确性 vs 论文数值可比性）。
> 本文档只出「描述 + 对 oracle 比」单页，**不进排名**、不产 leaderboard、不承诺复现论文数值。

## 0. 一句话结论

Pro-Router 是 per-request 组唯一成员（singleton），组内无可比对象；只作「描述 + 对 oracle 比」
（诊断轴 AUROC / AUARC / PGR），**不进跨组排名**。verifier 权重只训于 Qwen2.5-VL-7B 不可迁移、
成本轴论文未定义、真实 logprobs 依赖 GPU——故对 oracle 比的数值默认 **N/A**，只承诺「决策结构
正确性」。

## 1. 归类与决策语义

| 维度 | 值 |
|---|---|
| arXiv | 2608.28726 |
| 评测单元 | per-request（singleton，组内唯一成员） |
| 路由范式 | cascade（升级）+ pick-one tier |
| 决策语义子类 | 每请求「边缘先答 + token-aware verifier 升级 small→large」 |
| 判决档（harness） | `参考`（对 oracle 比） |

## 2. 描述（输入 / 输出 / 训练 / 口径）

- **输入**：多模态 prompt（文本 + 图像）+ per-token logprobs 四特征
  （`chosen_logprob` / `max_prob` / `neg_entropy(top-20)` / `position_frac`）。
  官方 Router 可读真 logprobs，本仓 demo 用 `_fake_logprobs` 合成。
- **输出**：`pick-one tier {small, large}` + score + threshold + latency_s。
- **训练**：supervised verifier（AUARC + AUACC）+ τ 校准；train/serving 需 Ray + vllm + GPU，未实测。
- **口径**：
  - 质量 = AUROC + shipping acc + PGR（论文报告，非本仓统一 `correct` 轴）；
  - **成本 = 论文未定义（成本轴缺位）**；
  - 延迟 = 独立轴（verifier 2–3ms / 端到端 / 吞吐 / RTT 鲁棒）。

## 3. 对 oracle 比（诊断轴）

组内只有它一个，唯一有意义的对照是「对 oracle 比」：用 verifier 的路由决策与理想 oracle 比
正确率，报告 **AUROC / AUARC / PGR** 三个诊断指标（不并入本仓统一 `correct` 主对比轴）。

- 当前无真实 logprobs、verifier 权重不可迁移、无共同 per-request 评测集 → 三个指标数值 **N/A**。
- 该对照只作诊断轴，**不产生任何排名**。

## 4. 结构正确性 vs 论文数值可比性（G17 两栏）

| 维度 | 算法结构正确性（本仓能断言） | 与论文数值可比性（默认 N/A） |
|---|---|---|
| 决策结构 | 「边缘先答 + verifier 升级」的 cascade 决策链可从论文转写 | N/A |
| 质量 | AUROC / AUARC / PGR 指标定义已登记为诊断轴 | N/A（无真 logprobs + 无共同评测集） |
| 成本 | 论文未定义，本仓如实标「成本轴缺位」 | N/A |
| 延迟 | 独立轴（verifier 2–3ms / 端到端 / 吞吐 / RTT） | N/A（无真实延迟谱） |

## 5. 缺项（先补什么）

1. 真实 logprobs（否则四特征用 `_fake_logprobs` 合成）。
2. 成本轴定义（或明确不进成本轴）。
3. verifier 权重可迁移或重训（当前只训于 Qwen2.5-VL-7B）。

## 6. 不进排名声明

- **per-request 组不产 leaderboard，不产跨单元总排名。**
- 本页仅「描述 + 对 oracle 比」，任何缺项如实标 N/A，不猜、不编造数值。
