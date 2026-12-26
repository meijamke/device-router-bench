# results/ — 结果归档目录

> 归档约定见 `docs/评测纪律-可复现性与显著性.md` §7。

## 命名

每次跑的结果落 **`results/<alg>.json`**（`<alg>` = 算法抽象名，如 `agentrouter` / `edgerouter` / `hera` / `babr`）。
同一算法多 seed 跑合入一个文件（`meta.seeds` 列表），不拆多个文件。

## 结构（schema）

```json
{
  "meta": {
    "alg": "agentrouter",
    "seed": 0,
    "seeds": [0, 1, 2, 3, 4],
    "split": "test",
    "n_prefix": 71,
    "n_instance": 0,
    "run_at": "2026-12-25T00:00:00Z",
    "git_sha": "<commit>",
    "deps": { "jsonschema": "4.26.0", "pytest": "8.4.2" }
  },
  "metrics": {
    "RowPass": { "point": 0.0, "ci95": [0.0, 0.0] },
    "TrajPass": { "point": 0.0, "ci95": [0.0, 0.0] },
    "CostSave": { "point": 0.0, "ci95": [0.0, 0.0] }
  },
  "mcnemar": {
    "vs_sbs": { "p": null },
    "vs_random": { "p": null },
    "vs_always_cloud": { "p": null },
    "vs_always_edge": { "p": null }
  },
  "raw": []
}
```

## 纪律

- 点估计必须带 `ci95`（bootstrap 分位 CI，`seed` 固定）；不报裸点估计。
- `mcnemar` 是「A 优于 baseline」claim 的显著性依据；`p` 缺位（`null`）时不得宣称「优于」。
- `meta.deps` 记录冻结版本（`requirements.txt` 钉死的版本），复现时对照。
- 归档入库（git 跟踪）；临时产物不入本目录（临时分析文件在 `.gitignore` 已排除）。

## 特殊产物

- `perstep_align.*` / `perquery_align.*` / `persubtask_align.*`：三组结构级对齐报告（T8/T12），
  由 `perstep_align.py` / `perquery_align.py` / `persubtask_align.py` 生成。
- `router_overhead_bench.*`：P0-3 决策开销本机计时结果（结构替身，非论文真实 score 前向），
  由 `python -m benchmarks.bench_router_overhead` 生成；权威值在 `router_overhead.json`。
