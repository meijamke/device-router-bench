# device_bank.jsonl 数据卡：旧 7960 行降级为「设备观测底账」（T11）

> 日期：2026-12-25
> 工单：issue #47「T11 新采多模型 + correct + 真实延迟真机数据（旧 7960 行降级）」
> 依据：`docs/对话查漏补缺-2026-12-25.md` §2.2「旧 7960 行不是补标即可救」、`docs/端侧统一评测-风险登记.md` R4
> 机器可读登记：`data/provenance.json`（`role=ledger`、`quality_loop_eligible=false`）

## 1. 结论

根 `device_bank.jsonl`（**7960 行**）**明确降级为「设备观测底账」**：只作第 1 层设备观测
（设备占比 / 每 agent×device 耗时 / 墙钟），**不再作质量-成本-延迟闭环（第 2 层
capability 打分）依据**。per-step 质量-成本-延迟闭环必须由 T11 **新采**一份「多模型 +
correct 非空 + 真实延迟」的真机数据支撑，旧数据补标救不回（证据见 §2）。

## 2. 降级证据（逐行实测，非推测）

对 `device_bank.jsonl` 全量逐行核查（2026-12-25）：

| 项 | 实测值 | 对质量闭环的影响 |
|---|---|---|
| 行数 | 7960 | — |
| `model_id` | 恒 `m0`（7960/7960） | 无模型维度，做不了「选对没选对」（score 同模型退化 `None`） |
| `correct` | 缺位（0/7960 含该字段） | 无质量标签，RowPass/TrajPass 无样本 |
| `latency_measured` / `latency_kind` | 缺位（0/7960） | 延迟轴无「实测/估算」口径标记 |
| `messages` | 全空（0/7960 非空） | 无轨迹前缀（PAIR 网关只产日志，结构性事实） |
| `target_model_id` | 全 `null`（0/7960 非 null） | 无降级验证结果 |
| `scenario_id` | 仅 s0/s1/s2/s3（1947/1986/1969/2058），**无 s4** | 无异模型场景 |

结论：旧数据只能回答「一步落在哪台设备」（第 1 层设备观测），既做不了质量比较
（无 `correct`），也做不了模型比较（全 `m0`）。与 `docs/对话查漏补缺-2026-12-25.md`
§2.2 一致：「不是补标即可救，只能当设备观测底账」。

## 3. 降级机制（机器可读 + 代码强制）

- **登记**：`data/provenance.json` 把 `device_bank.jsonl` 记为 `role=ledger`、
  `quality_loop_eligible=false`（见该文件 `_comment`）。
- **代码强制**：`constants.is_quality_loop_eligible(path)`（`constants.py`）读登记；
  `score.py` CLI 对 ledger bank 打印显式降级提示（「不作质量-成本-延迟闭环依据」），
  叠加既有 `score()` 同模型退化（返回 `None`）双保险，**不把旧数据当 capability 打分**。
- **测试**：`tests/test_capture.py::test_old_bank_downgraded_to_ledger` 断言
  `device_bank.jsonl` 登记为 ledger、`is_quality_loop_eligible("device_bank.jsonl") is False`。

## 4. 允许与不允许的用途

| 用途 | 旧 `device_bank.jsonl` |
|---|---|
| 第 1 层设备观测（`analyze.py`：设备占比 / 每 agent×device×model 耗时 / 墙钟） | ✅ 允许（底账本职） |
| 第 2 层 capability 打分（`score.py`：RowPass/TrajPass/CostSave） | ⛔ 不允许（已降级，同模型无 correct） |
| 质量-成本-延迟三轴闭环 / 组内帕累托 / AIQ（`harness` 第 2 层） | ⛔ 不允许（用 T11 新采 quality_loop 数据） |

## 5. 新采数据的去向（T11）

新采多模型 + correct 非空 + 真实延迟（`latency_measured=true`）的真机 step 行，落
`results/new_multimodel_bank.jsonl`（登记 `role=quality_loop`、`status=pending_capture`），
由 `python -m capture` 在真机后端上执行回填；采集脚本与预算见
`docs/多模型真机采集-设计与预算.md`。当前无真机条件，**不编造数值**。
