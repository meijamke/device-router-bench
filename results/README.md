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

## stats_audit（P0-4，`results/stats_audit.json`）

`python -m stats_audit` 产出的统计审计归档，在 perstep/perquery/persubtask 结果之上补
prefix 级 bootstrap CI + 配对 McNemar + seed 多跑（结论见
`docs/评测纪律-统计审计结论.md`）。结构：

```json
{
  "meta": {
    "issue": "#67", "split": "test", "n_prefix": 71,
    "seeds": [0, 1, 2, 3, 4], "n_boot": 2000, "boot_seed": 0, "alpha": 0.05,
    "mcnemar_method": "exact binomial (two-sided)",
    "multiple_comparison": "Holm-Bonferroni (per-unit McNemar family)",
    "disclaimer": "not-routeable → 仅诊断描述，不声称 leaderboard/显著优于"
  },
  "routeability": {
    "headroom": 0.042254, "headroom_ci95": [0.0, 0.098592],
    "single_best_acc": 0.929577, "oracle_acc": 0.971831, "verdict": "not-routeable"
  },
  "units": {
    "per-step": {
      "n_prefixes": 71,
      "dataset_counts": { "mtrag": 39, "qmsum": 32 },
      "algorithms": [
        { "key": "hera", "accuracy": 0.732394, "accuracy_ci95": [0.633803, 0.830986],
          "rowpass": 0.732394, "trajpass": 0.732394, "n_pass": 52, "n_judged": 71,
          "by_dataset": { "mtrag": { "accuracy": 0.794872, "ci95": [0.666667, 0.923077],
                                      "n_pass": 31, "n_judged": 39 } },
          "seed_stability": { "seeds": [0,1,2,3,4], "accuracy_per_seed": [..],
                              "mean": 0.729577, "std": 0.0207 } }
      ],
      "pairs": [
        { "a": "hera", "b": "SBS", "kind": "baseline",
          "n_paired": 71, "discordant_a_only": 1, "discordant_b_only": 15,
          "p": 0.000519, "p_holm": 0.008304, "significant": true }
      ],
      "baselines": { "SBS": { "mean": 0.929577, "ci95": [..], "n_pass": 66, "n_judged": 71 } }
    }
  }
}
```

- `accuracy == rowpass == trajpass`：本仓库单步/prefix 结构下三者同值（合成替身每 prefix
  一步；TrajPass 无多步轨迹时退化为 RowPass），真实多步轨迹采集后分化。
- `by_dataset` / `dataset_counts`：test split 内按 mtrag / qmsum 逐数据集拆解的 accuracy +
  prefix 级 CI（子集 n=39/32，CI 更宽，仅诊断分布描述）。
- `pairs` 的 `kind`：`algorithm`（同单元算法两两）、`baseline`（vs SBS/always-cloud/
  always-edge/Oracle 的 McNemar）、`baseline-random`（vs Random 期望正确率的配对差 + CI，
  非 McNemar）。
- 「显著」= Holm 校正后 `p_holm < 0.05`，且仅表示「相对该 baseline 的可区分差异」；在
  routeability 门禁通过前不构成路由增益/leaderboard。
