# DeviceRouterBench — 设备级 step routing 数据集 + 两层分析

## 核心抽象：模型 / 设备 / 端点 三层

| 层 | 含义 | 承载维度 |
|---|---|---|
| **model** | 具体模型（强/弱） | 能力 + 成本 |
| **device** | 物理设备 | 位置（延迟/负载/在线） |
| **endpoint** | (设备, 模型) | 路由器每步真正选的目标 |

## 统一数据 + 两层分析（不是二选一）

**同一份 step-level 数据，永远记录完整的观测**（每步路由到哪台设备 + 用了哪个模型 + 耗时 + 前缀）。
在这份数据之上，叠**两层分析**：

### 第 1 层：设备×模型观测分析（**任何场景都做，是地基**）
- 路由到哪台设备 + 哪个模型、时序、负载、设备占比、**每 agent 各设备上各模型累计耗时**。
- 同模型时（每设备单模型）退化为"每 agent 各设备耗时"；异模型时精确到 (设备, 模型)。
- 本质：看**位置/调度**质量 + 每个 (设备,模型) 端点承担了多少调用与时间。

### 第 2 层：capability 打分（**异模型时叠加，是增强**）
- `target_model` = 最便宜且够用的模型（降级验证）。
- RowPass / TrajPass / CostSave = 评"模型选得对不对、省没省"。
- 只有模型间有正确率差异时才成立。

**关系**：第 1 层**总是输出**；第 2 层在"模型维度存在差异"时**额外出**。两者不是替代，是**同一数据的两个视角**：
- 设备维度 → 调度/负载好不好（始终有意义）。
- 模型维度 → 能力选择对不对（异模型才有意义）。

## 配置（三层，解耦）

```
models.json    : [{model_id, capability, price_usd_per_mtok, label?}]   ← 能力/成本
devices.json   : [{device_id, label?, uuid?, legacy_name?}]             ← 纯位置
endpoints.json : [{endpoint_id, device_id, model_id}]                    ← 设备挂哪些模型
scenarios.json : [{scenario_id, eligible_endpoint_ids}]                 ← eligible 端点集
```

## 数据格式（step-level 行，永远含 device + model）

```
id, benchmark, instance_id, scenario_id, step_index, total_steps,
role, turn, messages(prefix),
device_id(观测), model_id(观测), target_model_id(capability打分时填,否则null),
scheduledOn(UUID), seconds, t0
```

**`seconds` 定义**：单次 LLM 调用的**客户端端到端延迟**（提交请求 → 收到完整响应），
含设备排队 + 模型生成 + 网络往返；**不含**工具执行时间（两次调用之间的 run_command）。
聚合时按 **agent × device × model** 三维累加（一设备多模型时"每设备"不够精确）。

## 与 Async-ABCD 的关系

- Async-ABCD = "设备即端点"的历史版（每设备单模型、同模型），是三层抽象的单模型退化。
- DeviceRouterBench 是超集：单模型时只出第 1 层（设备观测），多模型时两层都出。
- 旧数据可映射为"每设备 = 1 model = 1 endpoint"导入，不丢失。

## 约束

- 本仓独立，只读 Async-ABCD；脚本拷贝到 `upstream\` 再改，不碰 Async-ABCD。
- 每小步改完 git 提交。
- 解耦红线：代码/配置不含具体设备名/型号/组名；model/device/endpoint/场景/路径全走配置。

## 用法（当前：同模型观测）

```bash
# 1) 旧 h-*.json → step-level 行
python convert_to_bank.py --input-dir D:/PAIR测试全量说明/Async-ABCD/ABCD --output device_bank.jsonl

# 2) 设备×模型观测分析（设备占比 / 每 agent×device×model 耗时 / 墙钟）
python analyze.py --bank device_bank.jsonl --out analysis.json
```

输出 `analysis.json` 含：`device_ratio`、`model_ratio`、`agent_device_model_time`、`avg_wall_by_scenario`。

## 测试

```bash
pip install -r requirements-dev.txt
pytest tests/test_device_schema.py
```

校验 `device_schema.json`：`device_bank.jsonl` 全量行进 `jsonschema.validate`，`sample_device_bank.jsonl` 带新字段样例行通过，非法枚举/类型/越界值被拒。