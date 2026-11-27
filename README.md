# DeviceRouterBench — 设备级 step routing 数据集 + 双评测模式

## 核心抽象：模型 / 设备 / 端点 三层

| 层 | 含义 | 承载维度 | 谁在变化 |
|---|---|---|---|
| **model** | 具体模型（强/弱） | **能力 + 成本**（正确率、单价） | 未来：多模型 |
| **device** | 物理设备 | **位置**（延迟、负载、是否在线） | 现有 + 未来 |
| **endpoint** | (设备, 模型) 组合 | **路由器每步真正选的目标** | 未来 |

**为什么需要三层**：
- Async-ABCD 时期，每台设备只部署一个模型、且所有设备模型相同 → 「设备」等价于「端点」等价于「模型」，一个 device 抽象就够了。
- 未来「不同设备不同模型 + 一台设备多模型」时，能力属于**模型**、位置属于**设备**，必须拆开，否则无法表达"同一台设备上强/弱两个模型"。

## 配置（三层，解耦）

```
models.json    : [{model_id, capability, price_usd_per_mtok, label?}]   ← 能力/成本在这里
devices.json   : [{device_id, label?, uuid?, legacy_name?}]             ← 纯位置
endpoints.json : [{endpoint_id, device_id, model_id}]                    ← 设备挂哪些模型
```

- `capability` = 模型的正确性档位（抽象数字，越大越强），capability 打分用它。
- `device` 不再有 `capability`（它只决定"在哪跑"，不决定"对不对"）。

## 数据格式（step-level 行）

每行 = 一次 LLM 调用的题面 + 观测：

```
id, benchmark, instance_id, scenario_id, step_index, total_steps,
role, turn, messages(prefix),
device_id(观测: 路由到哪台), model_id(观测: 用了哪个模型),
target_model_id(仅 capability 打分时的 gold，否则 null),
scheduledOn(UUID), seconds, t0
```

## 两种评测模式（回答两个不同问题）

### 模式 A：观测分析（设备维度，现在就能做）
- 路由到哪台设备 + 时序 + 负载 + 设备占比。
- 只看 `device_id`，与模型无关（同模型时这是唯一有意义的维度）。

### 模式 B：capability 打分（模型维度，未来异模型）
- `target_model_id` = 「最便宜且够用的**模型**」（降级验证：把某步换弱模型重放，轨迹仍通过即够用）。
- `RowPass` = 预测模型 capability ≥ 目标；`TrajPass` = 轨迹每步都够；`CostSave` = 相对 always-strong 省多少。
- 前提：模型间有正确率差异（强模型 vs 弱模型），否则退化。

## 与 Async-ABCD 的关系

- Async-ABCD = **"设备即端点"的历史版本**（每设备单模型、同模型），是三层抽象在"单模型"下的退化。
- DeviceRouterBench 是它的**超集**：单模型时退化为设备观测，多模型时启用 capability 打分。
- 旧数据（Async-ABCD）可映射为「每设备 = 一个 model = 一个 endpoint」后导入，不丢失。

## 约束

- 本仓独立，只读 Async-ABCD；脚本拷贝到 `upstream\` 再改，不碰 Async-ABCD。
- 每小步改完 git 提交。
- 解耦红线：代码/配置不含具体设备名/型号/组名；model/device/endpoint/场景/路径全走配置。