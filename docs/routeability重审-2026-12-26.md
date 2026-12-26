# routeability 重审（P0-1）

> 日期：2026-12-26　·　数据源：`data/answertable/answer_table.json`　·　bootstrap 10000 次（前缀级，seed=42，percentile 95% CI）

## 1. 复现 T8 门禁 + 三轴切片

headroom = oracle_acc − single_best_acc（`routeability.py` 口径，None 不猜）。

### 1.1 split（全池三档 m0/m1/m2）

| slice | n | SBS | oracle | headroom | 95% CI | 判决@0.05 |
|---|---|---|---|---|---|---|
| train | 267 | 0.962547 | 0.992509 | 0.029963 | [0.0112, 0.0524] | not-routeable |
| test | 71 | 0.929577 | 0.971831 | 0.042254 | [0.0000, 0.0986] | not-routeable |
| all | 338 | 0.955621 | 0.988166 | 0.032544 | [0.0148, 0.0533] | not-routeable |

### 1.2 dataset（全池三档）

| slice | n | SBS | oracle | headroom | 95% CI | 判决@0.05 |
|---|---|---|---|---|---|---|
| mtrag | 193 | 0.989637 | 0.994819 | 0.005181 | [0.0000, 0.0155] | not-routeable |
| qmsum | 145 | 0.910345 | 0.979310 | 0.068966 | [0.0345, 0.1103] | routeable |

### 1.3 model pool（test split 上，m0 强/m1 弱/m2 中）

单模型 headroom 恒为 0（oracle = 该模型本身）；看「m0 + 更多模型」的边际增益：

> 注：m1+m2 高 headroom 是因为**去掉了强模型 m0**，SBS 掉到中档 m2 的 0.62——
> 不是真实部署态（m0 在池中），只作「强模型已近 oracle」的对照。

| slice | n | SBS | oracle | headroom | 95% CI | 判决@0.05 |
|---|---|---|---|---|---|---|
| m0 | 71 | 0.929577 | 0.929577 | 0.000000 | [0.0000, 0.0000] | not-routeable |
| m1 | 71 | 0.478873 | 0.478873 | 0.000000 | [0.0000, 0.0000] | not-routeable |
| m2 | 71 | 0.619718 | 0.619718 | 0.000000 | [0.0000, 0.0000] | not-routeable |
| m0+m1 | 71 | 0.929577 | 0.943662 | 0.014085 | [0.0000, 0.0423] | not-routeable |
| m0+m2 | 71 | 0.929577 | 0.957746 | 0.028169 | [0.0000, 0.0704] | not-routeable |
| m1+m2 | 71 | 0.619718 | 0.788732 | 0.169014 | [0.0845, 0.2535] | routeable |
| m0+m1+m2 | 71 | 0.929577 | 0.971831 | 0.042254 | [0.0000, 0.0986] | not-routeable |

## 2. 阈值敏感性（0.03/0.04/0.05/0.06/0.07）

判决 = 点 headroom 与阈值比（≥ → routeable）；括号内为 bootstrap P(headroom≥阈值)。
R=routeable，N=not-routeable。

| slice | 0.03 | 0.04 | 0.05 | 0.06 | 0.07 |
|---|---|---|---|---|---|
| train | N (0.42) | N (0.18) | N (0.03) | N (0.00) | N (0.00) |
| test | R (0.58) | R (0.58) | N (0.35) | N (0.18) | N (0.18) |
| all | R (0.54) | N (0.21) | N (0.05) | N (0.00) | N (0.00) |

| slice | 0.03 | 0.04 | 0.05 | 0.06 | 0.07 |
|---|---|---|---|---|---|
| mtrag | N (0.00) | N (0.00) | N (0.00) | N (0.00) | N (0.00) |
| qmsum | R (0.98) | R (0.94) | R (0.79) | R (0.67) | N (0.41) |

| slice | 0.03 | 0.04 | 0.05 | 0.06 | 0.07 |
|---|---|---|---|---|---|
| m0 | N (0.00) | N (0.00) | N (0.00) | N (0.00) | N (0.00) |
| m1 | N (0.00) | N (0.00) | N (0.00) | N (0.00) | N (0.00) |
| m2 | N (0.00) | N (0.00) | N (0.00) | N (0.00) | N (0.00) |
| m0+m1 | N (0.08) | N (0.08) | N (0.02) | N (0.00) | N (0.00) |
| m0+m2 | N (0.32) | N (0.32) | N (0.14) | N (0.05) | N (0.05) |
| m1+m2 | R (1.00) | R (1.00) | R (1.00) | R (1.00) | R (1.00) |
| m0+m1+m2 | R (0.58) | R (0.58) | N (0.35) | N (0.18) | N (0.18) |

## 3. 结论

- **整体（all 338）不 routeable，且是结构性不可能**：headroom=0.032544，而 headroom 上界 ceiling=1−SBS=0.044379 < 0.05——即使 oracle 被无限弱模型顶到 1.0，最多也只能拿到 0.044379，到不了阈值。test（71）headroom=0.042254 → not-routeable@0.05（复现 T8 的 0.042254）。
- **dataset 分化明显**：mtrag（193）headroom=0.005181，ceiling=0.010363（强模型 m0 已 0.9896，几乎饱和 oracle）→ not-routeable；qmsum（145）headroom=0.068966，95% CI [0.0345, 0.1103] → 唯一跨过 0.05 阈值的 slice（@0.05 routeable）。
- **加弱模型扩 headroom 的空间很小**：headroom = ceiling − beta，ceiling=1−SBS 是「加再多模型」的天花板。test 上 m0 单模型 0.929577，m0+m1 边际 +0.0141，m0+m2 边际 +0.0282，全池 0.042254；ceiling=0.070423，当前 beta=0.028169（仅 2/71 prefix 三模型全错）。要把它顶到 0.05，需新增模型解决这 2 个共同失败 prefix 之一——手头 m0/m1/m2 之外没有该观测。

### 建议（给 lead）

1. **分数据集报告**：整体/mtrag/train/test 的 ceiling 都贴阈值下限，整体 ceiling=0.0444 甚至 <0.05，加模型或扩样都救不回「整体可 routeable」；唯一有 headroom 的是 qmsum（0.069 跨 0.05，但 ceiling=0.0897、共同失败仅 3 个，bootstrap CI 偏宽、对个别前缀敏感）——不建议据此宣布「qmsum 可 routeable」，需扩样确认。
2. **扩样方向**：qmsum 要稳过 0.05（headroom 置信下界 ≥ 阈值）需要更多 qmsum 前缀；mtrag/整体加弱模型边际收益极小（m0 已近 oracle，ceiling 已低于阈值），扩模型池不如扩 qmsum 样本。
3. **所需数据（若没有更多 answer_table 数据）**：①更多 qmsum 前缀（含同 meeting 绑定组，防泄漏）的 m0/m1/m2 三档真实 correct；②若仍想在 test/整体压 beta，需新增一个「与 m0 失败集互补」的弱模型的真实观测。仅靠现有 m0/m1/m2 无法把整体 headroom 提到 0.05（ceiling 已不足）。

结构化结果：`results/routeability_audit.json`（脚本 `routeability_audit.py`，门禁口径复用 `routeability.py`）。
