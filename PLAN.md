# DeviceRouterBench — 重新设计后的开发步骤

原则：每小步 = 单一原子动作 + 输入/输出 + 验收 + 依赖；**每步改完就 git 提交**。
本仓独立，只读 Async-ABCD 数据，脚本拷贝到 `upstream\` 再改，禁碰 Async-ABCD。

## 阶段 0：配置（设备池 + 场景）

### 0.1 设备池配置
- 动作：`devices.json`。
- 输出：`[{id, capability, price_usd_per_mtok, label?, uuid?, legacy_name?}]`；`id` 抽象路由键，`capability`/`price` 仅分析用（速度/成本，不作正确性偏序），`label/uuid/legacy_name` 仅观测元数据。
- 验收：可加载；含 3 个抽象设备；无具体设备名/型号作路由键。

### 0.2 场景配置
- 动作：`scenarios.json`。
- 输出：`[{scenario_id, eligible_ids}]`，场景 = eligible 设备集（抽象）。
- 验收：可加载；eligible_ids 都在设备池内；无组名字母。

## 阶段 1：数据格式（step-level 行）

### 1.1 JSON Schema
- 动作：`device_schema.json`。
- 输出：step-level 行 schema，字段 `id/benchmark/instance_id/scenario_id/step_index/total_steps/role/turn/messages/target_device/target_device_id/scheduledOn/scheduledOn_name/seconds/t0`；`target_device` 为**观测值**（非 gold），`benchmark` 自由串，`scenario_id`/`target_device` 用 pattern。
- 验收：schema 校验样例通过；无设备名/型号/组名字面量。

### 1.2 样例
- 动作：`sample_device_bank.jsonl`（1-2 行，取自真实数据）。
- 验收：通过 `jsonschema.validate`；`target_device` 用抽象 id。

## 阶段 2：采集（未来运行补 messages）

### 2.1 拷贝上游脚本
- 动作：从 Async-ABCD 拷贝 `sandbox_agent.py / win_job.py / recorder_daemon.py / async_rebench_recorder.py / prepare_engines.py` 到 `upstream\`。
- 验收：拷贝完成；Async-ABCD 未被改动。

### 2.2 adapter 记录 messages + UUID
- 动作：`adapter.py`——monkeypatch 包装 `upstream\sandbox_agent.py` 的 `llm()`，捕获 `messages` + `scheduledOn`(UUID) 到 side-channel（`<case>-prefix.jsonl`）。
- 验收：单 case 跑完，prefix 记录含每轮 messages + UUID；改造只在 upstream 副本。

### 2.3 名→抽象 id 映射
- 动作：`idmap.py` 或并入 constants——把观测设备（UUID 或旧数据 legacy_name）映射回抽象 id（走 devices.json 的 uuid/legacy_name）。
- 验收：映射表覆盖旧数据里出现的全部设备标识。

## 阶段 3：转换 + 观测分析

### 3.1 转换脚本
- 动作：`convert_to_bank.py`（`--input-dir`/`--scenario-map`/`--devices` 参数，不硬编码）。
- 输出：`device_bank.jsonl`——把 device_log 按 (case, role, turn) 重排成 step-level 行，补 step_index/total_steps/scenario_id，设备→抽象 id。
- 验收：行数 = 各场景 device_log 总条数；每行字段齐全且过 schema。

### 3.2 观测分析
- 动作：`analyze.py`。
- 输出：① 设备占比（每场景）；② 每 agent 各设备累计耗时；③ 墙钟分布；④ 负载/分配均衡度（可选）。
- 验收：对 Async-ABCD 数据出结果，与现有报告 wall/设备占比**一致（不矛盾）**。

### 3.3 端到端验证
- 动作：跑 `convert_to_bank.py → analyze.py` 全流程。
- 验收：输出自洽；README 补充用法。

## 依赖总览

```
0.1 ─ 0.2 ─ 1.1 ─ 1.2
2.1 ─ 2.2 ─ 2.3 ─ 3.1 ─ 3.2 ─ 3.3
```

## 解耦红线

1. 代码/配置不出现具体设备名、型号、组名字母。
2. 设备池/场景/路径/case 名全走配置或参数。
3. 只读 Async-ABCD；脚本只在 upstream 副本里改。