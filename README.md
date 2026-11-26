# DeviceRouterBench（TwinRouterBench 数据格式 → 设备路由场景适配）

本目录是 **TwinRouterBench（arXiv:2605.18859 / github.com/CommonstackAI/TwinRouterBench）数据格式的适配版**，
不修改上游仓库，只在这里说明「怎么把它的 step-level JSONL 改成设备路由（PAIR scheduledOn）场景」。

## 1. 上游原始字段（TwinRouterBench 静态轨 question_bank.jsonl）

论文 §3.3 明确每行字段：

```
id, benchmark, instance_id, step_index, total_steps, messages, target_tier, target_tier_id
```

样例（论文附录 A.19 mtRAG 行）：

```json
{
  "id": "mtrag_..._turn_3_step_1",
  "benchmark": "mtrag",
  "instance_id": "mtrag_...",
  "step_index": 1, "total_steps": 1,
  "messages": [
    {"role": "system", "content": "Answer based on the retrieved passages..."},
    {"role": "user", "content": "[Passage] ..."}
  ],
  "target_tier": "low", "target_tier_id": 0
}
```

其中：
- `messages` = 路由器可见的完整前缀（system prompt + 历史 assistant + 工具输出 + 检索块 + 代码 diff）。
- `target_tier` / `target_tier_id` = 执行验证过的「最便宜仍够用」的模型档位（low=0 / mid=1 / mid_high=2 / high=3）。
- `step_index` / `total_steps` = 该调用在整条轨迹里的第几步 / 轨迹总步数（用于 TrajPass 轨迹级打分）。

## 2. 适配映射（tier → device）

| 上游字段 | 设备场景字段 | 值域 |
|---|---|---|
| `target_tier` | `target_device` | 抽象设备 id（`d0`/`d1`/…，由 `devices.json` 配置，**不绑具体名称**） |
| `target_tier_id` | `target_device_id` | 0/1/2/…（devices.json 的索引） |
| `messages` | `messages`（原样复用） | 路由器可见前缀 |
| `step_index`/`total_steps` | 原样复用 | 步级 + 轨迹分组 |
| `id`/`benchmark`/`instance_id` | 原样复用 | 用例标识 |

**语义差异（关键）**：
- 上游 `target_tier` = 「最便宜仍能保住任务成功」的**能力/成本档位**（模型不同、成本不同）。
- 设备场景 `target_device` = 「这一步应该路由到哪台」。设备间不是纯成本序，而是
  **能力（capability）+ 负载（load）** 两个维度。`capability` 是 `devices.json` 里的**可配置排序值**
  （越大越强），偏序由字段比较得出，**不硬编码 M5/M4 或任何具体型号**；负载/eligible 动态变化。

## 3. 新增「观测字段」（上游没有、我们实测有的）

我们现有测试的 device_log 里已经采到了每步的实际路由结果，作为观测并入同一行：

| 字段 | 含义 |
|---|---|
| `role` | 哪个子 agent（workstream）发的这次调用 |
| `turn` | 该 agent 的第几轮 |
| `scheduledOn` | PAIR 实际路由到的设备 UUID |
| `scheduledOn_name` | 观测到的设备 label（仅**元数据/观测值**，不作为路由键） |
| `seconds` | 该次 LLM 调用的客户端耗时 |
| `t0` | 该次调用的提交时刻（epoch 秒） |

这样一行 = 「上游的题面（messages + target_device）+ 我们的实测答案（scheduledOn + seconds）」。

## 4. target_device 的判定协议（需重新设计，暂定）

上游用「降级-级联执行验证」确认「最便宜仍成功」的 tier。设备场景可类比为：

1. **能力充分性**：高 capability 设备能跑的 step，低 capability 设备也可能能跑（同一模型，只是慢）。验证「降到最低 capability 档后整条轨迹仍通过且步数不增」。
2. **负载充分性**：把「最便宜」换成「当前负载最低 / 最早可用」的设备（这更贴近 PAIR 实际路由的调度目标）。
3. **前缀亲和**：设备上有缓存上下文（类比上游的 KV cache 复用）时优先同设备。

> 建议 v1 先只做「能力充分性」：`target_device` = 能保住轨迹成功的**最低 capability 设备**
> （按 devices.json 的 capability 偏序），判定协议 = 把某步降级到最低 capability 档重放，轨迹仍通过即接受。

## 5. 打分（复用上游的四个指标，替换 tier → device）

- `RowPass`：pred_device 的 capability ≥ target_device 的 capability（偏序来自 devices.json 的 capability 字段比较）。
- `RowExact`：pred_device == target_device。
- `TrajPass`：整条轨迹每步都 RowPass。
- `CostSave`：把「tier 计费」换成「设备计费」（devices.json 的 price 字段）或换成「墙钟节省」。

## 6. 样例

见同目录 `sample_device_bank.jsonl`（2 行，取自真实 H-D data-recovery-service 的 wal_recovery 轨迹）。

## 7. 结论

**能直接改**：字段结构 100% 复用，只需
1. `target_tier`/`target_tier_id` → `target_device`/`target_device_id`（值域 3 台设备）；
2. 增加 6 个观测字段（role/turn/scheduledOn/scheduledOn_name/seconds/t0）；
3. 重写 `target_device` 的判定协议（能力降级 + 负载）与 CostSave 计费（设备维度）。

唯一不能照搬的是「downgrade-and-cascade 的 tier 语义」，因为设备间不是纯成本序，而是「能力 + 负载」两个维度。
