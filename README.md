# DeviceRouterBench — 设备级 step routing 数据集 + 双评测模式

## 定位

借鉴 TwinRouterBench 的 **step-level 数据格式**（每步前缀 + 轨迹分组），针对**设备路由**。
设备路由分两种形态，本仓**同时支持**：

| 形态 | 设备上的模型 | 评测方式 |
|---|---|---|
| **当前** | 同模型（qwen3.6:35b 跑在 M5/M4 上） | **观测分析**（负载/时序/设备占比） |
| **未来** | 不同模型（不同设备挂不同模型） | **capability 打分**（TwinRouterBench 式） |

## 核心数据格式（两种形态共用）

step-level 行（一次 LLM 调用）：

```
id, benchmark, instance_id, scenario_id, step_index, total_steps,
role, turn, messages(prefix),
device(观测到的设备→抽象 id), scheduledOn(UUID), seconds, t0,
target_device(抽象 id, 仅异模型打分时填), target_device_id
```

## 设备配置（解耦）

`devices.json`：`[{id, model, capability, price_usd_per_mtok, label?, uuid?, legacy_name?}]`

- `id` = 抽象路由键。
- `model` = 该设备跑的模型（元数据，决定"同模型/异模型"形态）。
- `capability` = **可配置的正确性档位**（抽象数字，越大越强）；异模型打分用它，同模型时忽略。
- `price` = 成本（CostSave 用）。
- `label/uuid/legacy_name` = 观测元数据（旧数据名、PAIR UUID）。

## 两种评测模式

### 模式 A：观测分析（同模型）
设备占比、每 agent 各设备累计耗时、墙钟分布、负载均衡度。
→ 不涉及 capability 正确性，因为同模型正确性相同。

### 模式 B：capability 打分（异模型）
- `target_device` = 「最低 capability 仍能保住轨迹成功的设备」（降级重放验证）。
- `RowPass` = pred capability ≥ target capability；`TrajPass` = 整条轨迹每步都够；`CostSave` = 相对 always-high 的成本节省。
- 前提：不同设备 capability 不同（不同模型），降级才会导致失败。
- 实现依赖一个「把某步固定到某设备重放」的 runner，此能力在异模型场景落地时一并实现。

## 约束

- 本仓独立，只读 Async-ABCD；脚本拷贝到 `upstream\` 再改，不碰 Async-ABCD。
- 每小步改完 git 提交。
- 解耦红线：代码/配置不含具体设备名/型号/组名；capability/场景/路径全走配置。