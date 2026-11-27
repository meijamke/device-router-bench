# DeviceRouterBench — 开发步骤（三层抽象 + 双评测模式）

原则：每小步 = 原子动作 + 输入/输出 + 验收 + 依赖；**每步改完 git 提交**。
本仓独立，只读 Async-ABCD；脚本拷贝到 `upstream\` 再改，禁碰 Async-ABCD。

## 阶段 0：配置（模型/设备/端点/场景）

### 0.1 models.json（能力在模型）
- 输出：`[{model_id, capability, price_usd_per_mtok, label?}]`。`capability`=正确性档位（抽象），`price`=成本。
- 验收：可加载；至少强/弱两个档；无具体模型名作路由键（label 仅元数据）。

### 0.2 devices.json（纯位置）
- 输出：`[{device_id, label?, uuid?, legacy_name?}]`。无 capability。
- 验收：可加载；无具体设备名/型号作路由键。

### 0.3 endpoints.json（设备挂模型）
- 输出：`[{endpoint_id, device_id, model_id}]`。
- 验收：device_id/model_id 都在对应配置内；能表达"一设备多模型"。

### 0.4 scenarios.json（eligible 端点集）
- 输出：`[{scenario_id, eligible_endpoint_ids}]`（单模型时退化为 eligible 设备集）。
- 验收：可加载；eligible 端点都在 endpoints 里；无组名字母。

## 阶段 1：数据格式

### 1.1 device_schema.json
- 输出：step-level 行 schema（字段见 README）；`target_model_id` 允许 null；id 用 pattern；benchmark 自由串。
- 验收：样例过 `jsonschema.validate`；无设备名/型号/组名字面量。

### 1.2 sample_device_bank.jsonl
- 输出：1-2 行样例。
- 验收：过 schema。

## 阶段 2：采集（未来运行）

### 2.1 拷贝上游脚本到 upstream\
- 输出：sandbox_agent / win_job / recorder_daemon / async_rebench_recorder / prepare_engines。
- 验收：拷贝完成；Async-ABCD 未动。

### 2.2 adapter 记 messages + 观测
- 动作：`adapter.py` monkeypatch 包装 `upstream\sandbox_agent.py` 的 `llm()`，捕获 `messages` + `scheduledOn`(UUID) + `model` 到 side-channel。
- 验收：单 case 跑完，prefix 含每轮 messages + UUID + model；只在副本改。

### 2.3 观测 → 抽象 id 映射
- 动作：`idmap.py`（UUID/legacy_name → device_id，model 名 → model_id，走配置）。
- 验收：覆盖旧数据全部标识。

## 阶段 3：模式 A（设备/端点观测分析，现在可做）

### 3.1 convert_to_bank.py
- 动作：把 device_log 重排成 step-level 行（参数化 --input-dir/--scenario-map/--devices/--models/--endpoints）。
- 验收：行数=总条数；每行过 schema；设备/模型→抽象 id。

### 3.2 analyze.py（观测分析）
- 输出：① 每场景设备占比；② 每 agent 各设备累计耗时；③ 墙钟分布；④ 负载均衡度。
- 验收：对 Async-ABCD 数据出结果，与现有报告 wall/设备占比一致。

### 3.3 端到端验证（模式 A）
- 动作：跑 3.1→3.2；README 补用法。
- 验收：输出自洽。

## 阶段 4：模式 B（capability 打分，未来异模型落地后做）

### 4.1 runner 实现（"把某步固定到某模型/端点重放"）
- 前提：异模型场景 + 可逐请求指定模型的机制。
- 输出：`runner_impl.py` 实现 `run_case` / `replay_with_override(step → model_id)`。

### 4.2 label_target_model.py（降级验证）
- 动作：对每步，从高 capability 模型降级到低 capability 重放，保住轨迹成功的最低档即 target_model_id。
- 验收：任意 1 个 case 出 label，人工核对。

### 4.3 score_device.py（RowPass/TrajPass/CostSave）
- 输出：RowPass / RowExact / TrajPass / CostSave（基于模型 capability）。
- 验收：样例出分，TrajPass 语义正确。

## 依赖总览

```
0.1─0.2─0.3─0.4─1.1─1.2
2.1─2.2─2.3─3.1─3.2─3.3（模式A，现在可做）
4.1─4.2─4.3（模式B，异模型落地后做）
```

## 解耦红线

1. 代码/配置不出现具体设备名、型号、组名字母；capability 是抽象数字（挂在 model 上）。
2. model/device/endpoint/场景/路径/case 名全走配置或参数。
3. 只读 Async-ABCD；脚本只在 upstream 副本里改。