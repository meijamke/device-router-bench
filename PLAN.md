# DeviceRouterBench — 开发步骤（统一数据 + 两层分析）

原则：每小步 = 原子动作 + 输入/输出 + 验收 + 依赖；**每步改完 git 提交**。
本仓自包含；历史 Async-ABCD 数据已归档 `data/legacy_pair/`，脚本副本在 `upstream/` 里改。

## 阶段 0：配置（模型/设备/端点/场景）

### 0.1 models.json（能力在模型）
- 输出：`[{model_id, capability, price_usd_per_mtok, label?}]`。
- 验收：可加载；至少强/弱两个档；无具体模型名作路由键。

### 0.2 devices.json（纯位置）
- 输出：`[{device_id, label?, uuid?, legacy_name?}]`。无 capability。
- 验收：可加载；无具体设备名/型号作路由键。

### 0.3 endpoints.json（设备挂模型）
- 输出：`[{endpoint_id, device_id, model_id}]`。
- 验收：device_id/model_id 都在对应配置内；能表达"一设备多模型"。

### 0.4 scenarios.json（eligible 端点集）
- 输出：`[{scenario_id, eligible_endpoint_ids}]`。
- 验收：可加载；eligible 端点都在 endpoints 里；无组名字母。

## 阶段 1：数据格式

### 1.1 device_schema.json
- 输出：step-level 行 schema（字段见 README，永远含 device_id + model_id）；`target_model_id` 允许 null。
- 验收：样例过 `jsonschema.validate`；无设备名/型号/组名字面量。

### 1.2 sample_device_bank.jsonl
- 输出：1-2 行样例。
- 验收：过 schema。

## 阶段 2：采集（未来运行）

### 2.1 拷贝上游脚本到 upstream\
- 输出：sandbox_agent / win_job / recorder_daemon / async_rebench_recorder / prepare_engines。
- 验收：拷贝完成；Async-ABCD 未动。

### 2.2 adapter 记 messages + 观测
- 动作：`collect_prefix_probe.py` monkeypatch 包装 `upstream\sandbox_agent.py` 的 `llm()`，捕获 `messages` + `scheduledOn`(UUID) + `model` 到 side-channel。
- 验收：单 case 跑完，prefix 含每轮 messages + UUID + model；只在副本改。

### 2.3 观测 → 抽象 id 映射
- 动作：`idmap.py`（UUID/legacy_name → device_id，model 名 → model_id）。
- 验收：覆盖旧数据全部标识。

## 阶段 3：转换

### 3.1 adapters/convert_to_bank.py
- 动作：把 device_log 重排成 step-level 行（参数化 --input-dir/--scenario-map/--devices/--models/--endpoints）。
- 验收：行数=总条数；每行过 schema；设备/模型→抽象 id。

## 阶段 4：分析（同一数据上的两层，永远先出第 1 层）

### 4.1 analyze.py —— 第 1 层：设备×模型观测（**任何场景都做**）
- 输出：① 每场景设备占比；② **每 agent 各设备上各模型累计耗时**（agent×device×model 三维）；③ 墙钟分布；④ 负载均衡度。
- 验收：对 Async-ABCD 数据出结果，与现有报告 wall/设备占比一致（每设备单模型时退化为"每设备耗时"）。

### 4.2 第 2 层：capability 打分（**异模型时叠加**，未来落地后做）
- 前置：异模型场景 + 可逐请求指定模型的 runner。
- 子步 4.2a runner 实现（`replay_with_override(step → model_id)`）。
- 子步 4.2b label_target_model（降级验证出 target_model）。
- 子步 4.2c score（RowPass/TrajPass/CostSave）。
- 验收：任意 1 个 case 出 label + 打分，人工核对。

### 4.3 端到端验证
- 动作：跑 3.1→4.1（+4.2 若异模型）；README 补用法。
- 验收：输出自洽。

## 依赖总览

```
0.1─0.2─0.3─0.4─1.1─1.2
2.1─2.2─2.3─3.1─4.1（设备观测，永远做）
              └─4.2（capability打分，异模型时叠加）─4.3
```

## 解耦红线

1. 代码/配置不出现具体设备名、型号、组名字母；capability 是抽象数字（挂在 model 上）。
2. model/device/endpoint/场景/路径/case 名全走配置或参数。
3. 自包含数据在 data/legacy_pair/；脚本只在 upstream 副本里改。