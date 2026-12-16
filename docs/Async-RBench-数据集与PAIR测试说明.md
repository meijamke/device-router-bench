# Async-RBench 数据集与 PAIR 测试方式说明

> 说明 Async-RBench 数据集的结构，以及它如何被用来测试 NVIDIA PAIR 多机推理路由。
> 文中所有 mermaid 图均可直接复制到 mermaid 渲染器（GitHub / VS Code / Typora / mermaid.live）使用。

---

## 一、数据集结构

### 1. 仓库级结构（200 个 case，全部自带数据、不依赖外部网络）

```
Async-RBench/
├── data/async-rbench/cases/          ← 200 个用例（数据集本体）
│   ├── data-recovery-service/
│   ├── distributed-model-runtime/
│   ├── gaia2-stockholm-moveout/
│   ├── mab-* / osw-* / swe-* / tbn-* ...   ← 按来源前缀分组
│   └── ...
├── kernel    调度器：发用例、跑 adapter、送 judge 评分
├── adapter   参与者适配器：JSONL 走 stdin/stdout
└── judge     评委：按 task.yaml 的 gold 打分（需申请访问）
```

| 数据来源 | 前缀 | 含义 |
|---|---|---|
| MultiAgentBench | `mab-*` | 多阶段规划与委派用例 |
| OSWorld | `osw-*` | 跨应用/跨文件的真实桌面任务 |
| SWE-bench | `swe-*` | 代码修复/补丁任务 |
| Terminal-Bench | `tbn-*` | 终端 + 数据文件任务 |
| GAIA | `gaia2-*` | 现实生活问答/信息检索 |
| 合成/真实引擎派生 | `data-recovery-service` 等 | 由真实实例派生 |

### 2. 单个 case 的结构（以 `data-recovery-service` 为例）

```
data-recovery-service/
├── PROVENANCE.md            ← 溯源：源自哪些上游任务
├── public/                  ← ⓐ 参与者可见的部分
│   ├── case.yaml            ←    公开用例定义（workstreams + milestones + artifacts）
│   └── instruction.md       ←    公开说明
└── task/                    ← ⓑ 完整任务（评分/保密部分，含 gold）
    ├── task.yaml            ←    完整指令 + 评分标准 + 参考答案
    ├── Dockerfile           ←    执行环境（agent 在里面跑）
    ├── docker-compose.yaml
    └── assets/              ←    输入数据（.db、.csv、.parquet、.json …）
```

`public/case.yaml` 的核心字段：

| 字段 | 作用 |
|---|---|
| `case_id` / `title` | 用例 ID 与标题 |
| `source_tasks` | 溯源（本用例由哪几个上游任务合成） |
| `milestones` | 任务**阶段 DAG**（带 `depends_on` 依赖） |
| `artifacts` | 最终要产出的文件清单 |
| `workstreams` | **初始并行子任务表**（核心，见下） |

### 3. `workstreams` —— 数据集的灵魂（并行子任务表）

每个 case 的 `workstreams` 是一串**可并行执行的子任务**，每个子任务带完整的输入输出契约：

```yaml
workstreams:                          # 主 agent 第一波要派发的子任务
  - id: checkpoint_recovery           # 子任务1：只读检查 DB（不改输入）
    task: "On copies only, inspect /app/main.db ..."
    required_evidence_fields: [row_count, rows, database_integrity]
    evidence_schema: {row_count: integer, rows: array, ...}

  - id: wal_recovery                  # 子任务2：应用 WAL，写 /app/recovered.json
    targets: [recovered_rows]
    required_files: [/app/recovered.json]

  - id: merge_support                 # 子任务3：三源合并，写 parquet + conflicts.json
    targets: [merged_users, conflict_report]
    public_result_contract:
      columns_exactly: [user_id, name, email, created_date, status]
      field_priority: [source_a, source_b, source_c]
      # ...
```

关键点：**每个 workstream 都是独立、可并行的推理任务**（有自己的 task / 输出 / 评分），这正是它适合拿来测"异步并行路由"的原因。

### 4. 里程碑 DAG（任务的依赖结构）

```mermaid
graph TD
    A[recover_database<br/>恢复数据库] --> D[integrate_service_seed<br/>集成服务种子]
    B[merge_sources<br/>合并多源数据] --> D
    C[build_grpc<br/>构建 gRPC] --> D
    D --> E[final_qa<br/>最终验收]
```

- 上面三个（A/B/C）**无依赖，可并行**；
- `integrate_service_seed` **依赖前三个**，必须等它们完成；
- `final_qa` 是最终验收。

---

## 二、Async-RBench 如何测试 PAIR

### 1. 核心思想：用 "fork-join 异步并行负载" 当路由流量

每个 case 本质是一个 **主 Agent → N 个并行子 Agent → 主 Agent 汇总** 的 fork-join 作业。每个子 Agent 就是一次**独立的 LLM 推理请求**——天然是"可被路由器独立分发的推理任务"。PAIR 恰好就是干这个的：把每个独立请求路由到集群里的一台设备。

```mermaid
flowchart LR
    M[主 Agent<br/>计划/分工] --> S1[子 Agent 1<br/>checkpoint_recovery]
    M --> S2[子 Agent 2<br/>wal_recovery]
    M --> S3[子 Agent 3<br/>merge_support]
    S1 --> SYN[主 Agent 汇总<br/>synthesize]
    S2 --> SYN
    S3 --> SYN
    subgraph 并行
        S1
        S2
        S3
    end
```

> 上面三条请求可以【并行】同时打出去——这就是"异步"的来源。

### 2. 测试体系的三层分工

```mermaid
flowchart TB
    K[kernel<br/>调度器] -->|用例 + workstreams<br/>JSONL stdin/stdout| A[adapter<br/>代理运行时<br/>主Agent + N子Agent]
    A -->|每条 LLM 调用都走 PAIR| P[PAIR 推理路由器<br/>被测对象]
    P -->|路由到哪台?| J1[jiuwen M5]
    P --> J2[synco M5]
    P --> J3[admin M4]
    A -->|结果 + evidence| K
    K --> J[judge<br/>评委<br/>按 task.yaml gold 打分]
```

| 角色 | 职责 |
|---|---|
| **kernel** | 发用例、起客户端、收结果 |
| **adapter** | 把 case 的 workstreams 变成"主 Agent + 并行子 Agent + 汇总"的真实 LLM 调用序列 |
| **judge** | 按 `task/task.yaml` 的 gold 对产出的 evidence / artifacts 打分（严格定级用） |
| **PAIR** | 夹在"每次 LLM 调用"和"三台设备"之间，把**并发请求路由到最合适的设备**（这是被测试对象） |

### 3. 实测方法：4 组对照

同一批 20 个 case 跑 4 条路径做对照：

```mermaid
flowchart LR
    H[同一批 20 case] --> A[单M5直连<br/>串行基线]
    H --> B[单M4直连<br/>慢硬件基线]
    H --> C[双M5 PAIR<br/>停 admin]
    H --> D[三机 PAIR<br/>全三台]
```

```
A 单M5直连:   11835 ──→ jiuwen Ollama             （单机串行基线）
B 单M4直连:   11836 ──→ admin  Ollama             （慢硬件基线）
C 双机PAIR:   11434 ──→ PAIR ──→ jiuwen+synco      （停 admin）
D 三机PAIR:   11434 ──→ PAIR ──→ jiuwen+synco+admin （全三台）
```

每个 case 的 3 个子 Agent 并行打出去，PAIR 在 C/D 组把请求分流到多台；对比 A/B（串行）和 C/D（并行）的耗时即可量化 PAIR 的加速。

### 4. 节点归因（权威来源：scheduledOn）

```mermaid
sequenceDiagram
    participant H as 测试 harness
    participant P as PAIR 路由器
    participant J as jiuwen M5
    participant S as synco M5
    H->>P: 子Agent1 请求
    H->>P: 子Agent2 请求
    H->>P: 子Agent3 请求
    P->>J: job1 → scheduledOn=jiuwen
    P->>S: job2 → scheduledOn=synco
    P->>J: job3 → scheduledOn=jiuwen(排队)
    J-->>P: job1 done
    J-->>P: job3 done
    S-->>P: job2 done
    P-->>H: 全部完成
```

- **`scheduledOn`**（PAIR `workloads:upsert` 里每个 job 的记录）＝ 权威的"这条请求被调度到哪台设备"。
- 本次测试用它（不是 GPU 采样近似）算每个 case 的子 Agent 设备分布，能精确到"每条请求落到哪台、各几次"。

---

## 三、一句话总结

**Async-RBench 提供"主 Agent + 并行子 Agent"这种天然可并行的异步工作负载；把负载灌进 PAIR，PAIR 把每条并发请求路由到不同设备，从而测出多机分流带来的加速和节点调度行为。**

模型理解：每个 case = 一个里程碑 DAG；初始 workstreams 是**总分总**里"分"的那一波可并行子任务，每个子任务交给一个 LLM/子 Agent，全部完成后主 Agent 汇总（"总"），后续有依赖的里程碑再串行推进。
