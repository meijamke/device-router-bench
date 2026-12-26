#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计纪律落地：bootstrap CI + 配对 McNemar + seed 多跑（P0-4，issue #67）。

在 T8（per-step）与 T12（per-query / per-subtask）的**现有结果**上补统计纪律，不改
任何口径、不编造数据：

- **prefix 级 bootstrap 95% CI**：对 accuracy / RowPass / TrajPass 与 routeability
  门禁的 ``headroom`` 做 prefix 重采样（test n=71，seed 固定可复现），报告不报裸点估计。
- **配对 McNemar**：同单元算法两两、以及算法 vs baseline（SBS / always-cloud /
  always-edge / Oracle）的通过/不通过 2×2 配对比较；小样本 n=71，CI 宽 / p 值如实标注；
  多重比较给 **Holm** 校正。
- **seed 多跑**：合成路由信号有 seed（``synthetic_*_rows``），跑 ``seeds=[0,1,2,3,4]``
  看排序稳定性，写出跨 seed 的均值 + 标准差（离散度）。
- **不下「显著」结论**：routeability 门禁 ``not-routeable`` → 只做诊断描述，不声称
  leaderboard / 不声称「优于」；所有「优于」的 claim 都必须过 McNemar（p 校正后 < 0.05）。

纯函数优先、零第三方依赖（统计量用标准库 ``math`` 实现，便于单测与冻结复现）。
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import random
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import baselines as B  # noqa: E402
import perquery_align as PQ  # noqa: E402
import perstep_align as PS  # noqa: E402
import persubtask_align as PST  # noqa: E402
import routeability as R  # noqa: E402

# 多 seed 重跑列表（≥ 3 个不同 seed，对齐评测纪律 §2）。
SEEDS = (0, 1, 2, 3, 4)

# bootstrap 固定 seed（可复现）。
BOOT_SEED = 0
N_BOOT = 2000

# McNemar 校正阈值（校正后 p < 0.05 才可下「显著」结论）。
ALPHA = 0.05


# ---------------------------------------------------------------------------
# 纯统计量（零第三方依赖）
# ---------------------------------------------------------------------------

def binomial_cdf(k: int, n: int, p: float) -> float:
    """二项分布 CDF：P(X <= k) = Σ_{i=0..k} C(n,i) p^i (1-p)^{n-i}。

    直接求和（精确、确定性）：本模块只在 McNemar 的 ``n = b+c``（不一致对，≤ prefix 数，
    最多几百）上调用，`math.comb` 精确大整数不会溢出。边界：k<0 → 0、k>=n → 1。
    """
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if n <= 0:
        return 0.0
    q = 1.0 - p
    total = 0.0
    for i in range(k + 1):
        total += math.comb(n, i) * (p ** i) * (q ** (n - i))
    return min(1.0, total)


def mcnemar_pvalue(b: int, c: int) -> float:
    """配对 McNemar（exact binomial，双边）：p = 2·min(P(X<=b), P(X>=b))，X~Bin(b+c, 0.5)。

    ``b`` = A 过而 B 不过的 prefix 数、``c`` = B 过而 A 不过的 prefix 数。经典 McNemar 只
    用不一致对 (b, c)；一致对不参与检验。b+c=0 → 无可辨别的差异 → p=1.0。
    """
    n = b + c
    if n <= 0:
        return 1.0
    lo = binomial_cdf(min(b, c), n, 0.5)
    hi = 1.0 - binomial_cdf(max(b, c) - 1, n, 0.5)
    return min(1.0, 2.0 * min(lo, hi))


def holm(pvalues: Sequence[float]) -> list[float]:
    """Holm-Bonferroni 校正（同一族 p 值，升序 step-down）。

    返回与输入等长的校正后 p 值（对齐原顺序）。校正单调、封顶 1.0。
    """
    m = len(pvalues)
    idx = sorted(range(m), key=lambda i: pvalues[i])
    adj = [0.0] * m
    prev = 0.0
    for rank, i in enumerate(idx):
        v = min(1.0, pvalues[i] * (m - rank))
        prev = max(prev, v)  # 保证 step-down 单调（非降）
        adj[i] = prev
    return adj


def bootstrap_ci_prefix(
    stat_fn: Callable[[list[int]], float],
    n_prefix: int,
    *,
    n_boot: int = N_BOOT,
    seed: int = BOOT_SEED,
    alpha: float = 0.05,
) -> tuple[float, float] | None:
    """prefix 级 bootstrap 分位 CI。

    ``stat_fn(indices)``：吃一个「重采样的 prefix 下标列表」，返回该样本上的统计量
    （accuracy / headroom 等）。每次自助重采样 n 个下标（可重复），对 stat 的 bootstrap
    分布取 ``alpha/2`` 与 ``1-alpha/2`` 分位。n_prefix<=0 → None。
    """
    if n_prefix <= 0:
        return None
    rng = random.Random(seed)
    stats: list[float] = []
    for _ in range(n_boot):
        idx = [rng.randrange(n_prefix) for _ in range(n_prefix)]
        stats.append(stat_fn(idx))
    stats.sort()
    lo_i = min(max(int(alpha / 2 * n_boot), 0), n_boot - 1)
    hi_i = min(max(int((1 - alpha / 2) * n_boot), 0), n_boot - 1)
    return stats[lo_i], stats[hi_i]


# ---------------------------------------------------------------------------
# 数据归一：answer_table → 每 prefix 的 0/1 观测（对齐 routeability/baselines 口径）
# ---------------------------------------------------------------------------

def baseline_outcomes(table: Mapping[str, Any], cloud: str | None = None, edge: str | None = None) -> dict[str, list[tuple[str, bool | None]]]:
    """baseline 集的每-prefix 0/1 观测（``{baseline: [(prefix, pass), ...]}``）。

    - SBS / always-cloud / always-edge：每 prefix 固定选一个模型列 → 0/1。
    - Oracle：任一模型列对即算对 → 0/1。
    - Random：均匀随机路由的**期望**正确率（每 prefix 的列均值）→ 用该期望值作
      ``float`` 观测（非 0/1），McNemar 不适用、只报均值 + bootstrap CI。

    返回 dict 的值统一为 ``[(prefix, value), ...]``，``value`` 可为 ``bool``（0/1 口径）
    或 ``float``（Random 期望口径），调用方按 key 区分。
    """
    evals = R.to_evals(table)
    prefixes = list(table.keys())
    cols = sorted({c for e in evals for c in e})
    sbs = B.sbs_column(evals)
    cloud_col = cloud if cloud is not None else B.cloud_column()
    edge_col = edge if edge is not None else B.edge_column()

    out: dict[str, list[tuple[str, Any]]] = {k: [] for k in B.BASELINE_SET}
    for prefix, e in zip(prefixes, evals):
        for name, col in (("SBS", sbs), ("always-cloud", cloud_col), ("always-edge", edge_col)):
            if col is not None and col in cols:
                out[name].append((prefix, e.get(col, 0) == 1))
            else:
                out[name].append((prefix, None))
        out["Oracle"].append((prefix, any(v == 1 for v in e.values())))
        # Random：均匀随机路由的期望正确率 = 该 prefix 各列正确率均值。
        accs = [v for v in e.values() if v in (0, 1)]
        out["Random"].append((prefix, sum(accs) / len(accs) if accs else None))
    return out


# ---------------------------------------------------------------------------
# 算法每-prefix 结果：复用三张对齐脚本的合成替身 + 统一 judge（同一份 answer_table）
# ---------------------------------------------------------------------------

def _join_by_unit(unit: str, rows_by_key: Mapping[str, list[dict]], table: Mapping[str, Any]) -> dict[str, list[dict]]:
    """按 unit 用对应脚本的 ``join_answer_table`` 回填统一 ``correct``。"""
    join = {
        "per-step": PS.join_answer_table,
        "per-query": PQ.join_answer_table,
        "per-subtask": PST.join_answer_table,
    }[unit]
    return {key: join(list(rows), table) for key, rows in rows_by_key.items()}


def algorithm_outcomes(
    unit: str,
    prefix_ids: Sequence[str],
    table: Mapping[str, Any],
    seed: int,
) -> dict[str, list[tuple[str, bool | None]]]:
    """单 seed 下某单元各算法的每-prefix 0/1 结果。

    合成替身产出的每 prefix 恰好一行（单步）：该步 ``correct`` 即路由决策的正确性
    （RowPass = TrajPass = routing accuracy，在本仓库单步/prefix 结构下同值）。返回值
    ``{算法 key: [(prefix, pass|None), ...]}``。
    """
    gen = {
        "per-step": PS.synthetic_perstep_rows,
        "per-query": PQ.synthetic_perquery_rows,
        "per-subtask": PST.synthetic_persubtask_rows,
    }[unit]
    rows_by_key = gen(prefix_ids, seed=seed)
    joined = _join_by_unit(unit, rows_by_key, table)
    out: dict[str, list[tuple[str, bool | None]]] = {}
    for key, rows in joined.items():
        by_prefix = {str(r.get("instance_id")): r for r in rows}
        out[key] = [(pid, by_prefix[pid].get("correct")) for pid in (str(p) for p in prefix_ids)]
    return out


# ---------------------------------------------------------------------------
# 指标 + CI + 配对检验
# ---------------------------------------------------------------------------

def dataset_of(prefix: str) -> str:
    """prefix → 数据集名（mtrag / qmsum / 其它）。"""
    if prefix.startswith("mtrag"):
        return "mtrag"
    if prefix.startswith("qmsum"):
        return "qmsum"
    return "other"


def accuracy_of(outcomes: Sequence[tuple[str, bool | None]]) -> tuple[float, int, int]:
    """accuracy = 已判定步中 ``correct is True`` 占比（与对齐脚本口径一致）。

    返回 ``(rate, n_pass, n_judged)``；无已判定步 → ``(float('nan'), 0, 0)``。
    """
    judged = [v for _, v in outcomes if v is not None]
    if not judged:
        return float("nan"), 0, 0
    return sum(1 for v in judged if v is True) / len(judged), sum(1 for v in judged if v is True), len(judged)


def accuracy_bootstrap_ci(outcomes: Sequence[tuple[str, bool | None]], *, n_boot: int = N_BOOT, seed: int = BOOT_SEED) -> tuple[float, float] | None:
    """prefix 级 bootstrap CI：重采样 prefix 后重算 accuracy。"""
    vals = [1.0 if v is True else (0.0 if v is False else None) for _, v in outcomes]

    def stat(idx: list[int]) -> float:
        sample = [vals[i] for i in idx if vals[i] is not None]
        return sum(sample) / len(sample) if sample else float("nan")

    return bootstrap_ci_prefix(stat, len(outcomes), n_boot=n_boot, seed=seed)


def headroom_stats(table: Mapping[str, Any], *, n_boot: int = N_BOOT, seed: int = BOOT_SEED) -> dict[str, Any]:
    """routeability 门禁 headroom 的点估计 + prefix 级 bootstrap CI。

    headroom = oracle_acc − single_best_acc，作为 prefix 的函数在 bootstrap 重采样上重算。
    """
    evals = R.to_evals(table)
    gate = R.audit(evals)

    def stat(idx: list[int]) -> float:
        sub = [evals[i] for i in idx]
        return R.audit(sub).headroom

    ci = bootstrap_ci_prefix(stat, len(evals), n_boot=n_boot, seed=seed)
    return {
        "headroom": round(gate.headroom, 6),
        "headroom_ci95": [round(x, 6) for x in ci] if ci else None,
        "single_best_acc": round(gate.single_best_acc, 6),
        "oracle_acc": round(gate.oracle_acc, 6),
        "beta": round(gate.beta, 6),
        "verdict": gate.verdict,
        "n_prefixes": gate.n_prefixes,
        "single_best_column": gate.single_best_column,
    }


def _pair_mcnemar(
    a: Sequence[tuple[str, bool | None]],
    b: Sequence[tuple[str, bool | None]],
) -> dict[str, Any]:
    """两算法（或算法 vs baseline）的配对 McNemar（只算两方都有 0/1 判定的 prefix）。"""
    a_map = {p: v for p, v in a}
    b_map = {p: v for p, v in b}
    common = [p for p, v in a if p in b_map]
    b_ = c_ = 0
    n_paired = 0
    for p in common:
        av, bv = a_map[p], b_map[p]
        if av is None or bv is None:
            continue  # 拒答/defer/未判定：不进配对（不猜）。
        n_paired += 1
        if av is True and bv is not True:
            b_ += 1
        elif bv is True and av is not True:
            c_ += 1
    return {
        "n_paired": n_paired,
        "discordant_a_only": b_,
        "discordant_b_only": c_,
        "p": round(mcnemar_pvalue(b_, c_), 6),
    }


def _random_paired_diff(
    alg: Sequence[tuple[str, bool | None]],
    random_expected: Sequence[tuple[str, float | None]],
    *,
    n_boot: int = N_BOOT,
    seed: int = BOOT_SEED,
) -> dict[str, Any]:
    """算法 accuracy 与 Random（期望正确率）的配对差 + prefix 级 bootstrap CI。

    差值口径：每 prefix 的 ``pass(0/1) − 期望正确率``，均值 > 0 表示「优于随机」。随机
    路由是期望值（无 per-prefix 0/1），不适用 McNemar，改报均值差 + CI。
    """
    alg_map = {p: v for p, v in alg}
    rnd_map = {p: v for p, v in random_expected}
    common = [p for p in alg_map if p in rnd_map and alg_map[p] is not None and rnd_map[p] is not None]
    diffs = [((1.0 if alg_map[p] is True else 0.0) - rnd_map[p]) for p in common]
    if not diffs:
        return {"n_paired": 0, "mean_diff": None, "ci95": None}

    def stat(idx: list[int]) -> float:
        sample = [diffs[i] for i in idx]
        return sum(sample) / len(sample)

    ci = bootstrap_ci_prefix(stat, len(diffs), n_boot=n_boot, seed=seed)
    return {
        "n_paired": len(common),
        "mean_diff": round(sum(diffs) / len(diffs), 6),
        "ci95": [round(x, 6) for x in ci] if ci else None,
    }


# ---------------------------------------------------------------------------
# 审计主流程
# ---------------------------------------------------------------------------

UNITS = {
    "per-step": PS.PERSTEP_KEYS,
    "per-query": PQ.PERQUERY_KEYS,
    "per-subtask": PST.PERSUBTASK_KEYS,
}


def audit(
    answer_table: Any,
    *,
    split: str = "test",
    seeds: Sequence[int] = SEEDS,
    n_boot: int = N_BOOT,
    boot_seed: int = BOOT_SEED,
    alpha: float = ALPHA,
) -> dict:
    """统计审计主入口（P0-4）。

    返回 ``results/stats_audit.json`` 的结构（见 ``results/README.md`` 对应章节）。
    """
    if isinstance(answer_table, (str, pathlib.Path)):
        table, meta = R.load_answer_table(answer_table)
        table = R.select_split(table, meta, split)
    elif isinstance(answer_table, dict) and isinstance(answer_table.get("table"), dict) and isinstance(answer_table.get("meta"), dict):
        table = R.select_split(answer_table["table"], answer_table["meta"], split)
    else:
        table = R.select_split(answer_table, None, split)

    prefix_ids = list(table.keys())
    n = len(prefix_ids)

    routeability = headroom_stats(table, n_boot=n_boot, seed=boot_seed)
    baselines = baseline_outcomes(table)

    units_report: dict[str, dict] = {}
    for unit, keys in UNITS.items():
        # 单 seed（seed=0，与对齐脚本一致）的每-prefix 结果 + CI。
        seed0 = algorithm_outcomes(unit, prefix_ids, table, seeds[0])
        algorithms: list[dict] = []
        for key in keys:
            outcomes = seed0[key]
            rate, n_pass, n_judged = accuracy_of(outcomes)
            ci = accuracy_bootstrap_ci(outcomes, n_boot=n_boot, seed=boot_seed)
            # seed 多跑：跨 seed accuracy 均值 + 标准差（离散度）。
            per_seed = []
            for s in seeds:
                o = algorithm_outcomes(unit, prefix_ids, table, s)[key]
                r, _, _ = accuracy_of(o)
                per_seed.append(None if math.isnan(r) else round(r, 6))
            accs = [x for x in per_seed if x is not None]
            mean = sum(accs) / len(accs) if accs else None
            sd = (sum((x - mean) ** 2 for x in accs) / len(accs)) ** 0.5 if accs and len(accs) > 1 else 0.0
            # 逐数据集拆解（mtrag / qmsum）：小样本子集，CI 更宽，如实标注。
            by_dataset: dict[str, dict] = {}
            for ds in sorted({dataset_of(p) for p, _ in outcomes}):
                sub = [(p, v) for p, v in outcomes if dataset_of(p) == ds]
                r, n_pass_ds, n_judged_ds = accuracy_of(sub)
                ci_ds = accuracy_bootstrap_ci(sub, n_boot=n_boot, seed=boot_seed)
                by_dataset[ds] = {
                    "accuracy": None if math.isnan(r) else round(r, 6),
                    "ci95": [round(x, 6) for x in ci_ds] if ci_ds else None,
                    "n_pass": n_pass_ds,
                    "n_judged": n_judged_ds,
                }
            algorithms.append({
                "key": key,
                "accuracy": None if math.isnan(rate) else round(rate, 6),
                "accuracy_ci95": [round(x, 6) for x in ci] if ci else None,
                "rowpass": None if math.isnan(rate) else round(rate, 6),
                "trajpass": None if math.isnan(rate) else round(rate, 6),
                "n_pass": n_pass,
                "n_judged": n_judged,
                "by_dataset": by_dataset,
                "note": "RowPass=TrajPass=accuracy（本仓库单步/prefix 结构下同值；TrajPass 无多步轨迹时退化为 RowPass）",
                "seed_stability": {
                    "seeds": list(seeds),
                    "accuracy_per_seed": per_seed,
                    "mean": None if mean is None else round(mean, 6),
                    "std": None if mean is None else round(sd, 6),
                },
            })

        # 同单元算法两两 + 算法 vs baseline（SBS/always-cloud/always-edge/Oracle）配对 McNemar。
        pair_rows: list[dict] = []
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                pair_rows.append({
                    "a": a, "b": b, "kind": "algorithm",
                    **_pair_mcnemar(seed0[a], seed0[b]),
                })
            for base in ("SBS", "always-cloud", "always-edge", "Oracle"):
                pair_rows.append({
                    "a": a, "b": base, "kind": "baseline",
                    **_pair_mcnemar(seed0[a], baselines[base]),
                })
            # Random：期望正确率，非 0/1，改报配对差 + CI。
            pair_rows.append({
                "a": a, "b": "Random", "kind": "baseline-random",
                **_random_paired_diff(seed0[a], baselines["Random"], n_boot=n_boot, seed=boot_seed),
            })

        # Holm 校正（对同一单元的 McNemar p 值族；Random 差值不计入）。
        mcnemar_idx = [k for k, r in enumerate(pair_rows) if "p" in r and r.get("kind") != "baseline-random"]
        pvals = [pair_rows[k]["p"] for k in mcnemar_idx]
        adj = holm(pvals)
        for rank, k in enumerate(mcnemar_idx):
            pair_rows[k]["p_holm"] = round(adj[rank], 6)
            pair_rows[k]["significant"] = bool(adj[rank] < alpha)

        # baseline 单值（含 prefix 级 CI）供诊断对照。
        baseline_rows: dict[str, dict] = {}
        for base, outcomes in baselines.items():
            if base == "Random":
                vals = [v for _, v in outcomes if v is not None]
                if vals:
                    def _stat(idx: list[int], _vals=vals) -> float:
                        sample = [_vals[i] for i in idx]
                        return sum(sample) / len(sample)
                    ci = bootstrap_ci_prefix(_stat, len(vals), n_boot=n_boot, seed=boot_seed)
                else:
                    ci = None
                baseline_rows[base] = {
                    "mean": round(sum(vals) / len(vals), 6) if vals else None,
                    "ci95": [round(x, 6) for x in ci] if ci else None,
                    "kind": "expected-accuracy",
                }
            else:
                rate, n_pass, n_judged = accuracy_of(outcomes)
                ci = accuracy_bootstrap_ci(outcomes, n_boot=n_boot, seed=boot_seed)
                baseline_rows[base] = {
                    "mean": None if math.isnan(rate) else round(rate, 6),
                    "ci95": [round(x, 6) for x in ci] if ci else None,
                    "n_pass": n_pass, "n_judged": n_judged,
                    "kind": "0/1",
                }

        units_report[unit] = {
            "n_prefixes": n,
            "dataset_counts": {
                ds: sum(1 for p in prefix_ids if dataset_of(p) == ds)
                for ds in sorted({dataset_of(p) for p in prefix_ids})
            },
            "algorithms": algorithms,
            "pairs": pair_rows,
            "baselines": baseline_rows,
        }

    return {
        "meta": {
            "issue": "#67",
            "title": "P0-4 统计纪律落地：bootstrap CI + McNemar + seed 多跑 / 逐数据集",
            "split": split,
            "n_prefix": n,
            "seeds": list(seeds),
            "n_boot": n_boot,
            "boot_seed": boot_seed,
            "alpha": alpha,
            "mcnemar_method": "exact binomial (two-sided)",
            "multiple_comparison": "Holm-Bonferroni (per-unit McNemar family)",
            "disclaimer": "routeability 门禁 not-routeable → 仅诊断描述，不声称 leaderboard/显著优于；n=71 小样本、CI 宽、p 值如实标注",
        },
        "routeability": routeability,
        "units": units_report,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m stats_audit",
        description="P0-4 统计审计：bootstrap CI + 配对 McNemar + seed 多跑（不改口径、不编造数据）。",
    )
    ap.add_argument("--answer-table", default=str(BASE / "data" / "answertable" / "answer_table.json"))
    ap.add_argument("--split", choices=["test", "train", "all"], default="test")
    ap.add_argument("--out", default=str(BASE / "results" / "stats_audit.json"))
    args = ap.parse_args()

    result = audit(args.answer_table, split=args.split)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
