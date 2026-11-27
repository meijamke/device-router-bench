# DeviceRouterBench — 设备级 step routing 数据集 + 观测分析

## 定位（纠正后的设计）

DeviceRouterBench 借鉴 TwinRouterBench 的**数据格式**（step-level 行 + 轨迹分组 + router-visible prefix），
但**目标不同**：

| | TwinRouterBench | DeviceRouterBench |
|---|---|---|
| 路由对象 | 模型 tier（能力/成本序） | **设备**（负载/吞吐/eligible） |
| gold label | "最便宜仍成功"的 tier | ❌ **不适用**（3 台跑同一模型，正确性相同） |
| 核心价值 | router 打分 | **观测 + 分析**：每步路由到哪台 + 时序 + 负载 |
| 打分 | RowPass/TrajPass vs tier | ❌ 不做 capability 打分；改做**调度观测指标** |

**关键洞察**：设备场景里 3 台设备跑**同一个模型**，所以"换更便宜设备可能失败"不成立，
"capability 降级"协议在设备场景没有意义。设备路由的本质是 **eligible + 负载 + 亲和**，是动态的。

所以本仓做的是：
1. **一个 step-level 设备路由数据集**（复用 TwinRouterBench 的字段结构）。
2. **一个观测分析层**（设备占比 / 每 agent 各设备耗时 / 墙钟 / 负载分布）。

不做"target_device label 协议"（降级重放），也不做 RowPass/TrajPass 打分——那两样是模型-tier 的产物。

## 数据格式（step-level 行）

每行 = 一次 agent LLM 调用的**题面 + 观测**：

```
id, benchmark, instance_id, scenario_id, step_index, total_steps,
role, turn, messages(prefix),
target_device(抽象 id, 观测值而非 gold), scheduledOn(观测 UUID), seconds, t0
```

- `messages` = router-visible 前缀（未来运行补采）。
- `device` = **观测到的设备**（PAIR scheduledOn → devices.json 抽象 id），**不是 gold label**。

## 配置（解耦）

- `devices.json`：`[{id, capability, price, label?, uuid?, legacy_name?}]`——`id` 抽象路由键，`capability`/`price` 用于分析（速度/成本维度，不作正确性偏序），`label`/`uuid`/`legacy_name` 仅观测元数据。
- `scenarios.json`：`[{scenario_id, eligible_ids}]`——场景 = eligible 设备集，抽象。

## 约束

- 本仓独立，只读 Async-ABCD 数据；脚本拷贝到 `upstream\` 再改造，不碰 Async-ABCD。
- 每个小步修改完就 git 提交。