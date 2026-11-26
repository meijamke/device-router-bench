# DeviceRouterBench — 3 处改动拆解（可执行小步计划 · 已解耦版）

拆解原则（superagent 式）：每步 = 单一原子动作 + 明确输入/输出 + 可验收标准 + 显式依赖。
全部落在本目录 `DeviceRouterBench/`（独立新文件夹）。基准数据/脚本来自 **`Async-ABCD`（完备最新工作）**，不碰上游 TwinRouterBench，**不修改 Async-ABCD 里任何已有脚本**。

## 耦合排查结论（本次解耦清单）

| # | 原耦合点 | 解耦方式 |
|---|---|---|
| 1 | 设备名（jiuwen/synco/admin） | `devices.json` 抽象 id（d0/d1/…） |
| 2 | 能力偏序（M5=1/M4=0 硬编码） | `capability` 字段比较（config 驱动） |
| 3 | 组名 A/B/C/D | `scenarios.json`（场景 = eligible 设备集，抽象） |
| 4 | 输入路径 `Async-ABCD\ABCD\…` | `--input-dir` / `--scenarios` 参数 |
| 5 | 验收里的具体 case/role（data-recovery-service / wal_recovery） | 任意 1 个 case（参数指定） |
| 6 | `target_device` 枚举 d0/d1/d2 写死在 schema | schema 用 `pattern` + 运行时对照 devices.json |
| 7 | `benchmark` 枚举写死（SWE-bench/BFCL/…） | 自由字符串，不写死枚举 |
| 8 | label 协议依赖具体 `sandbox_agent.run_case_dag` | 依赖抽象 agent-runner 接口，适配器封装 |

## 阶段 0：配置与接口（解耦基础）

### 步骤 0.1 设备池 + 场景配置
- **动作**：新建 `devices.json`（已有）+ `scenarios.json`。
- **输入**：设备池事实、各场景的 eligible 设备集（均以配置注入）。
- **输出**：
  - `devices.json`：`[{id, capability, price_usd_per_mtok, label?, uuid?}]`，`id` 抽象、`capability` 可配置偏序、`price` 供 CostSave，`label`/`uuid` 仅观测元数据。
  - `scenarios.json`：`[{"scenario_id": "s0", "eligible_ids": ["d0"]}, {"scenario_id": "s1", "eligible_ids": ["d2"]}, ...]`——场景 = eligible 设备集，**不叫 A/B/C/D**。
- **验收**：两个 json 可加载；任何代码/数据里不含具体设备名/型号/组名字母。

### 步骤 0.2 抽象 agent-runner 接口
- **动作**：定义 `runner.py` 的接口签名（不实现，只定义）。
- **输出**：`run_case(case_id) -> {device_log: [...], wall: float}` 与 `replay_step(case_id, step_index, device_id) -> bool` 两个抽象方法；由本目录的适配器包装 `Async-ABCD\sandbox_agent.py`（不改其源码）来实现。
- **验收**：label 协议只 import `runner` 接口，不 import `sandbox_agent`。

## 阶段 1：字段结构（tier → device）

### 步骤 1.1 配置加载器
- **动作**：新建 `constants.py`，只做 `load_devices()` + `load_scenarios()`。
- **输入**：`devices.json` + `scenarios.json`。
- **输出**：`devices`（按 capability 降序的 list）+ `scenarios`（scenario_id → eligible 设备集）。
- **验收**：`load_devices()` 返回 N 台；能力偏序由 `cap(a) >= cap(b)` 比较得出；代码 grep 不到设备名/型号/组名。

### 步骤 1.2 写 JSON Schema
- **动作**：新建 `device_schema.json`。
- **输入**：README §2 的字段定义 + devices.json/scenarios.json 的值域。
- **输出**：JSON Schema，锁 14 字段；`target_device` 用 `pattern: ^d\d+$`（不写死枚举，运行时对照 devices.json），`benchmark` 为自由字符串，`scenario_id` 用 pattern。
- **验收**：`sample_device_bank.jsonl` 每行通过 `jsonschema.validate`；schema 里无任何设备名/型号/组名字面量。

## 阶段 2：观测字段（补采 messages 前缀）

### 步骤 2.1 记录 messages 前缀（适配器方式，不改 sandbox_agent）
- **动作**：新建 `adapter.py`——通过 **monkeypatch 包装** `Async-ABCD\sandbox_agent.py` 的 `llm()`，在调用前后捕获 `messages`（收发前完整前缀），写入本目录的 side-channel（如 `<case>-prefix.jsonl`）。**不修改 sandbox_agent.py 源码**。
- **输入**：`Async-ABCD\sandbox_agent.py` 的 `llm(messages, ...)` 入参。
- **输出**：每个 case 一份 prefix 记录，含每轮的 `messages`。
- **验收**：单 case 跑完，prefix 记录里每轮有 `messages` 且与请求一致；`Async-ABCD\sandbox_agent.py` 的 mtime/content 不变。
- **依赖**：无。

### 步骤 2.2 确认观测字段齐全（名→抽象 id，不改 sandbox_agent）
- **动作**：核对 `Async-ABCD\sandbox_agent.py` 的 DEVICE_LOG 已有 role/turn/node/seconds/t0；缺则补（`scheduledOn_name` 由**旧数据里的设备名 → 抽象 id** 映射，走 devices.json 的 legacy_name）。不改 sandbox_agent 源码，映射放在本目录。
- **输出**：6 字段齐全 + 名→id 映射表。
- **验收**：grep 确认 6 键都在 append；映射表能覆盖旧数据里出现的全部设备名。
- **依赖**：0.1（用 devices.json 映射，不绑名）。

### 步骤 2.3 写转换脚本
- **动作**：新建 `convert_to_bank.py`。
- **输入**：`--input-dir`（数据目录）+ `--scenarios`（scenarios.json 路径）作为**参数/配置**，不硬编码路径与组名。
- **输出**：`device_bank.jsonl`——把各场景的 device_log 按 (case, role, turn) 重排，补 step_index/total_steps/scenario_id，target_device 置空（阶段 3 填）。
- **验收**：生成行数 = 各场景 device_log 总条数；每行 14 字段齐全（target_device 可 null）。

## 阶段 3：判定协议 + 打分

### 步骤 3.1 能力降级重放协议
- **动作**：新建 `label_target_device.py`，只 import `runner` 接口。
- **输入**：`device_bank.jsonl` + runner 接口。
- **输出**：每行填 `target_device` = 保住轨迹成功的**最低 capability 设备**（按 devices.json 的 capability 偏序降级重放）。
- **验收**：对**任意 1 个 case（参数指定）** 出 label，人工核对合理；不依赖任何特定 case/role 名。
- **依赖**：0.2（runner 接口）+ 2.3。

### 步骤 3.2 打分函数
- **动作**：新建 `score_device.py`。
- **输入**：`device_bank.jsonl`（含 target_device + scheduledOn）。
- **输出**：RowPass / RowExact / TrajPass / CostSave（设备版；CostSave 用 devices.json 的 price 或墙钟）。
- **验收**：对样例出分，TrajPass 语义正确（每步 pred capability ≥ target capability）。
- **依赖**：3.1。

### 步骤 3.3 端到端验证
- **动作**：跑 `convert_to_bank.py → label_target_device.py → score_device.py`。
- **输入**：`--input-dir` 指向的全部场景数据（scenarios.json 定义，不硬编码组名）。
- **输出**：各场景的设备版 RowPass/TrajPass/CostSave 汇总。
- **验收**：输出与现有报告 wall/设备占比结论一致（不矛盾）。
- **依赖**：3.2。

## 依赖关系总览

```
0.1（devices+scenarios 配置）─┬─ 1.1（加载器）─ 1.2（schema）
                              └─ 2.2（映射）─ 2.3（转换）─ 3.1（标签）─ 3.2（打分）─ 3.3（验证）
0.2（runner 接口）───────────────────────────┘
2.1（记前缀）────────────────────────────────┘
```

## 解耦红线（每步验收都含）

1. 代码/配置里不出现具体设备名、型号（M5/M4）、组名字母（A/B/C/D）。
2. 能力偏序、设备池、场景、路径、case 名全部走**配置或参数**，不写死。
3. label/打分只依赖抽象接口（runner / devices / scenarios），不依赖具体 sandbox_agent 实现。
