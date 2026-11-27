# DeviceRouterBench — 开发步骤（双评测模式）

原则：每小步 = 原子动作 + 输入/输出 + 验收 + 依赖；**每步改完 git 提交**。
本仓独立，只读 Async-ABCD；脚本拷贝到 `upstream\` 再改，禁碰 Async-ABCD。

## 阶段 0：配置

### 0.1 devices.json
- 输出：`[{id, model, capability, price_usd_per_mtok, label?, uuid?, legacy_name?}]`。`id` 抽象路由键，`model`=设备跑的模型（决定同/异模型形态），`capability`=可配置正确性档位（异模型打分用），`price`=成本，`label/uuid/legacy_name`=观测元数据。
- 验收：可加载；3 个抽象设备；无具体设备名/型号作路由键。

### 0.2 scenarios.json
- 输出：`[{scenario_id, eligible_ids}]`。
- 验收：可加载；eligible_ids 都在池内；无组名字母。

## 阶段 1：数据格式

### 1.1 device_schema.json
- 输出：step-level 行 schema（字段见 README）；`target_device/target_device_id` 允许 null；`benchmark` 自由串；id 用 pattern。
- 验收：样例过 `jsonschema.validate`；无设备名/型号/组名字面量。

### 1.2 sample_device_bank.jsonl
- 输出：1-2 行样例（取自真实数据，设备→抽象 id）。
- 验收：过 schema。

## 阶段 2：采集（未来运行）

### 2.1 拷贝上游脚本到 upstream\
- 输出：sandbox_agent / win_job / recorder_daemon / async_rebench_recorder / prepare_engines。
- 验收：拷贝完成；Async-ABCD 未动。

### 2.2 adapter 记 messages + UUID
- 动作：`adapter.py` monkeypatch 包装 `upstream\sandbox_agent.py` 的 `llm()`，捕获 `messages` + `scheduledOn`(UUID) 到 side-channel。
- 验收：单 case 跑完，prefix 含每轮 messages + UUID；只在副本改。

### 2.3 设备观测值 → 抽象 id 映射
- 动作：`idmap.py`（观测 UUID/legacy_name → 抽象 id，走 devices.json）。
- 验收：覆盖旧数据全部设备标识。

## 阶段 3：模式 A（同模型观测分析）

### 3.1 convert_to_bank.py
- 动作：把 device_log 重排成 step-level 行（参数化 --input-dir/--scenario-map/--devices）。
- 验收：行数=总条数；每行过 schema；设备→抽象 id。

### 3.2 analyze.py（观测分析）
- 输出：① 每场景设备占比；② 每 agent 各设备累计耗时；③ 墙钟分布；④ 负载均衡度。
- 验收：对 Async-ABCD 数据出结果，与现有报告 wall/设备占比一致。

### 3.3 端到端验证（模式 A）
- 动作：跑 3.1→3.2；README 补用法。
- 验收：输出自洽。

## 阶段 4：模式 B（异模型 capability 打分，未来）

### 4.1 runner 实现（含"把某步固定到某设备重放"）
- 前提：异模型场景 + 可逐请求指定设备的机制落地。
- 输出：`runner_impl.py` 实现 `run_case`/`replay_with_override(step→device)`。

### 4.2 label_target_device.py（降级验证）
- 动作：对每步，从高 capability 设备降级到低 capability 重放，保住轨迹成功的最低档即 target_device。
- 验收：任意 1 个 case 出 label，人工核对。

### 4.3 score_device.py（RowPass/TrajPass/CostSave）
- 输出：RowPass / RowExact / TrajPass / CostSave。
- 验收：样例出分，TrajPass 语义正确。

## 依赖总览

```
0.1─0.2─1.1─1.2
2.1─2.2─2.3─3.1─3.2─3.3（模式A，现在可做）
4.1─4.2─4.3（模式B，异模型场景落地后做）
```

## 解耦红线

1. 代码/配置不出现具体设备名、型号、组名字母；capability 是抽象数字。
2. 设备池/model/场景/路径/case 名全走配置或参数。
3. 只读 Async-ABCD；脚本只在 upstream 副本里改。