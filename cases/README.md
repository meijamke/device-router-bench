# Async-RBench 200 case 用例集（DeviceRouterBench 的数据跑道）

本目录是 DeviceRouterBench 跑测所用的 **200 个用例**，归档自 Async-RBench 数据集。

## 仓库里有什么（已提交）

每个 case 只提交**公开部分**：

```
cases/<case_id>/
├── PROVENANCE.md       # 溯源（release / source identity / 转换与 review 过程）
└── public/             # 参与者可见：case.yaml + instruction.md
```

> `task/`（含完整指令、评分配置、参考答案 / verifier truth 等 gold）**不入仓**，
> 已在 `.gitignore` 中排除（`cases/*/task/`）。要真机跑 case，需另取完整 Async-RBench
> 任务包（见下方「出处」）。

## 出处（provenance）

- **数据集**：Async-RBench（release `v11.0-paper`），一份「主 Agent → 并行子 Agent → 汇总」
  的异步 fork-join 工作负载集，用于测多机推理路由的节点调度与分流。
- **上游基准**（按 case 名前缀归类）：

  | 前缀 | 来源 |
  |---|---|
  | `mab-*` | MultiAgentBench |
  | `osw-*` | OSWorld |
  | `swe-*` | SWE-bench |
  | `tbn-*` | Terminal-Bench |
  | `gaia2-*` | GAIA |
  | 其它（`data-recovery-service`、`distributed-model-runtime` 等） | 由真实上游任务派生/合成 |

- **逐 case 溯源**：每个 case 的 `PROVENANCE.md` 记录 release、source identity、转换与 review 过程。
- **完整说明**（含环境要求）：
  - [`docs/Async-RBench-数据集与PAIR测试说明.md`](../docs/Async-RBench-数据集与PAIR测试说明.md) —— 结构与测试方式；
  - [`docs/Async-RBench-200case-环境要求.md`](../docs/Async-RBench-200case-环境要求.md) —— 每个 case 的镜像/依赖/子任务数。

## 授权与边界

每个 case 的 `PROVENANCE.md` 均声明 publication boundary：公开仓库只含任务目标与
参与者可执行的公开材料，**不含**评判条件 / verifier / 参考答案 / 隐藏测试等。因此本仓
只提交 `public/`，含 gold 的 `task/` 按 Async-RBench 的发布约定保留在仓库之外。