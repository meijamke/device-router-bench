#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""routeability 重审（P0-1，issue #64）：按 split / dataset / model pool 切片审计。

复现 T8 的 routeability 门禁并切片重审：

- 切片轴三组：
  - **split**：train / test / all（``meta.split`` 决定，test 是 C1 的评测集）；
  - **dataset**：mtrag / qmsum（按 ``prefix_id`` 前缀切）；
  - **model pool**：m0/m1/m2 的幂集子集（单模型 / 两两组合 / 全池），回答
    「加更多弱模型能否扩 headroom」——headroom 对模型池的边际贡献。
- 每 slice 出：
  - headroom 点估计 + **bootstrap 95% percentile CI**（前缀级重采样，seed 固定）；
  - 阈值敏感性：0.03/0.04/0.05/0.06/0.07 下的判决 + P(headroom ≥ 阈值)（bootstrap）。

门禁口径**纯复用** :mod:`routeability`（``to_evals`` / ``audit``），不重算、不另立定义；
本模块只做切片 + 重采样 + 敏感性 + 序列化。输出：

- ``results/routeability_audit.json``（结构化，可复现）；
- ``docs/routeability重审-2026-12-26.md``（结论 + 建议）。

用法：

    python routeability_audit.py
    python routeability_audit.py --answer-table data/answertable/answer_table.json
    python routeability_audit.py --n-boot 2000 --seed 42

约束（issue #64）：不伪造数据；只读 answer_table 已有观测；None 不猜（与
``score.py`` / ``routeability._cell_correct`` 语义一致）。
"""
from __future__ import annotations

import argparse
import itertools
import json
import pathlib
import random
import sys
from datetime import datetime, timezone

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import routeability as R  # noqa: E402

DEFAULT_ANSWER_TABLE = BASE / "data" / "answertable" / "answer_table.json"
OUT_JSON = BASE / "results" / "routeability_audit.json"
OUT_MD = BASE / "docs" / "routeability重审-2026-12-26.md"

# 阈值敏感性档位（issue #64 固定 0.03/0.04/0.05/0.06/0.07）。
THRESHOLDS = (0.03, 0.04, 0.05, 0.06, 0.07)

# 模型池枚举（m0 强 / m1 弱 / m2 中，见 candidates.json / models.json）。
POOL_MODELS = ("m0", "m1", "m2")


# ---- 切片 ------------------------------------------------------------------


def slice_by_split(table: dict, meta: dict | None, split: str) -> dict:
    """按 ``meta["split"]`` 切 split（复用 :func:`routeability.select_split`）。"""
    return R.select_split(table, meta, split)


def slice_by_dataset(table: dict, dataset: str) -> dict:
    """按 ``prefix_id`` 前缀切 dataset（mtrag_ / qmsum_，见 ``answertable.workload``）。"""
    prefix = f"{dataset}_"
    return {pid: cells for pid, cells in table.items() if pid.startswith(prefix)}


def slice_by_pool(table: dict, models: tuple[str, ...]) -> dict:
    """只保留指定模型列的子表（同一 prefix 缺该模型时跳过该 prefix）。"""
    out: dict = {}
    for pid, cells in table.items():
        sub = {m: cells[m] for m in models if m in cells}
        if sub:
            out[pid] = sub
    return out


# ---- 重采样 / 敏感性 ----------------------------------------------------------


def headroom_point(evals: list[dict[str, int]]) -> dict:
    """单次 :func:`routeability.audit` 的点估计（headroom / oracle / sbs / beta）。

    ``headroom_ceiling = 1 − single_best_acc``：模型池无限理想（oracle→1）时 headroom
    的**上界**；headroom = ceiling − beta。它回答「加再多模型最多能拿多少增益」——
    若 ceiling < 阈值，则该 slice 结构性不可能 routeable（与扩样/扩模型池无关）。
    """
    gate = R.audit(evals)
    return {
        "n_prefixes": gate.n_prefixes,
        "columns": gate.columns,
        "single_best_column": gate.single_best_column,
        "single_best_acc": gate.single_best_acc,
        "oracle_acc": gate.oracle_acc,
        "beta": gate.beta,
        "headroom": gate.headroom,
        "headroom_ceiling": 1.0 - gate.single_best_acc,
    }


def bootstrap_headrooms(
    evals: list[dict[str, int]],
    n_boot: int,
    seed: int,
) -> list[float]:
    """前缀级有放回重采样，重算 headroom（bootstrap 分布）。"""
    rng = random.Random(seed)
    n = len(evals)
    out: list[float] = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        sample = [evals[i] for i in idx]
        out.append(R.audit(sample).headroom)
    return out


def percentile_ci(samples: list[float], level: float = 0.95) -> tuple[float, float]:
    """bootstrap percentile CI（2.5% / 97.5%）。"""
    ordered = sorted(samples)
    tail = (1.0 - level) / 2.0
    lo = ordered[int(tail * (len(ordered) - 1))]
    hi = ordered[int((1.0 - tail) * (len(ordered) - 1))]
    return lo, hi


def threshold_sensitivity(
    headroom: float,
    boot: list[float],
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> dict[str, dict]:
    """阈值敏感性：点判决（>= 阈值 → routeable，对齐 :func:`routeability.audit`）+
    bootstrap 的 P(headroom >= 阈值)。"""
    out: dict[str, dict] = {}
    for t in thresholds:
        out[f"{t:g}"] = {
            "verdict": "routeable" if headroom >= t else "not-routeable",
            "p_headroom_ge_threshold": sum(1 for h in boot if h >= t) / len(boot),
        }
    return out


# ---- 单 slice 审计 ------------------------------------------------------------


def audit_slice(
    table: dict,
    n_boot: int,
    seed: int,
) -> dict:
    """对一张子表算点估计 + bootstrap CI + 阈值敏感性，返回可序列化 dict。"""
    evals = R.to_evals(table)
    point = headroom_point(evals)
    boot = bootstrap_headrooms(evals, n_boot, seed)
    lo, hi = percentile_ci(boot)
    point["headroom_ci95"] = [lo, hi]
    point["threshold_sensitivity"] = threshold_sensitivity(point["headroom"], boot)
    return point


# ---- 汇总 ------------------------------------------------------------------


def run(
    answer_table_path: str | pathlib.Path = DEFAULT_ANSWER_TABLE,
    n_boot: int = 10_000,
    seed: int = 42,
) -> dict:
    """完整重审：读表 → 三轴切片 → 每 slice 审计 → 汇总 dict。"""
    table, meta = R.load_answer_table(answer_table_path)

    # 校验 dataset 覆盖（338 = 193 mtrag + 145 qmsum，防前缀错切）。
    datasets = tuple((meta or {}).get("workload", {}).get("benchmarks", {}).keys())
    if not datasets:
        datasets = ("mtrag", "qmsum")
    per_ds = {ds: slice_by_dataset(table, ds) for ds in datasets}
    assert sum(len(t) for t in per_ds.values()) == len(table), "dataset 切片覆盖不全"

    src = pathlib.Path(answer_table_path)
    try:
        source = src.relative_to(BASE).as_posix()
    except ValueError:
        source = src.as_posix()

    # 模型池切片（幂集非空子集，去掉全空；在 test 评测集上回答「加弱模型扩 headroom」）。
    pool_table = slice_by_split(table, meta, "test")
    pool_slices: list[dict] = []
    for r in range(1, len(POOL_MODELS) + 1):
        for combo in itertools.combinations(POOL_MODELS, r):
            sub = slice_by_pool(pool_table, combo)
            item = audit_slice(sub, n_boot, seed)
            item["pool"] = list(combo)
            pool_slices.append(item)

    # split / dataset 切片（全池三档）。
    def _with_label(label: str, sub: dict) -> dict:
        item = audit_slice(sub, n_boot, seed)
        item["label"] = label
        return item

    split_slices = [
        _with_label("train", slice_by_split(table, meta, "train")),
        _with_label("test", slice_by_split(table, meta, "test")),
        _with_label("all", slice_by_split(table, meta, "all")),
    ]
    dataset_slices = [_with_label(ds, t) for ds, t in per_ds.items()]

    return {
        "meta": {
            "title": "routeability 重审（P0-1, issue #64）：按 split/dataset/model pool 切片审计",
            "source": source,
            "run_at": datetime.now(timezone.utc).isoformat(),
            "headroom_definition": "oracle_acc - single_best_acc（routeability.py）",
            "default_threshold": 0.05,
            "thresholds": list(THRESHOLDS),
            "bootstrap": {"n_boot": n_boot, "seed": seed, "ci_level": 0.95, "method": "percentile", "unit": "prefix"},
            "model_pool_note": "模型池切片在 test split（C1 评测集）上计算；pool 列出参与门禁的 model_id 子集。",
        },
        "split": split_slices,
        "dataset": dataset_slices,
        "model_pool": pool_slices,
    }


# ---- 渲染 Markdown -----------------------------------------------------------


def _fmt(x: float | None, nd: int = 6) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def render_md(report: dict) -> str:
    m = report["meta"]
    lines: list[str] = []

    def section(h: str) -> None:
        lines.extend(["", f"## {h}"])

    lines.append("# routeability 重审（P0-1）")
    lines.append("")
    lines.append(
        f"> 日期：2026-12-26　·　数据源：`{m['source']}`　·　"
        f"bootstrap {m['bootstrap']['n_boot']} 次（前缀级，seed={m['bootstrap']['seed']}，percentile 95% CI）"
    )

    section("1. 复现 T8 门禁 + 三轴切片")
    lines.append("")
    lines.append("headroom = oracle_acc − single_best_acc（`routeability.py` 口径，None 不猜）。")
    lines.append("")

    def slice_table(items: list[dict], show_pool: bool = False) -> None:
        header = ["slice", "n", "SBS", "oracle", "headroom", "95% CI", "判决@0.05"]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "---|" * len(header))
        for it in items:
            label = "+".join(it["pool"]) if show_pool and "pool" in it else it["label"]
            lines.append(
                f"| {label} | {it['n_prefixes']} | {_fmt(it['single_best_acc'])} "
                f"| {_fmt(it['oracle_acc'])} | {_fmt(it['headroom'])} "
                f"| [{_fmt(it['headroom_ci95'][0], 4)}, {_fmt(it['headroom_ci95'][1], 4)}] "
                f"| {it['threshold_sensitivity']['0.05']['verdict']} |"
            )

    lines.append("### 1.1 split（全池三档 m0/m1/m2）")
    lines.append("")
    slice_table(report["split"])
    lines.append("")
    lines.append("### 1.2 dataset（全池三档）")
    lines.append("")
    slice_table(report["dataset"])
    lines.append("")
    lines.append("### 1.3 model pool（test split 上，m0 强/m1 弱/m2 中）")
    lines.append("")
    lines.append("单模型 headroom 恒为 0（oracle = 该模型本身）；看「m0 + 更多模型」的边际增益：")
    lines.append("")
    lines.append("> 注：m1+m2 高 headroom 是因为**去掉了强模型 m0**，SBS 掉到中档 m2 的 0.62——")
    lines.append("> 不是真实部署态（m0 在池中），只作「强模型已近 oracle」的对照。")
    lines.append("")
    slice_table(report["model_pool"], show_pool=True)

    section("2. 阈值敏感性（0.03/0.04/0.05/0.06/0.07）")
    lines.append("")
    lines.append("判决 = 点 headroom 与阈值比（≥ → routeable）；括号内为 bootstrap P(headroom≥阈值)。")
    lines.append("R=routeable，N=not-routeable。")
    lines.append("")

    def sens_table(items: list[dict], show_pool: bool = False) -> None:
        header = ["slice", *[f"{t:g}" for t in m["thresholds"]]]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "---|" * len(header))
        for it in items:
            label = "+".join(it["pool"]) if show_pool and "pool" in it else it["label"]
            cells = []
            for t in m["thresholds"]:
                s = it["threshold_sensitivity"][f"{t:g}"]
                cells.append(f"{s['verdict'][:1].upper()} ({s['p_headroom_ge_threshold']:.2f})")
            lines.append(f"| {label} | " + " | ".join(cells) + " |")

    sens_table(report["split"])
    lines.append("")
    sens_table(report["dataset"])
    lines.append("")
    sens_table(report["model_pool"], show_pool=True)

    section("3. 结论")
    lines.append("")
    test = report["split"][1]  # test 在 split 列表固定第 2 位
    all_s = report["split"][2]
    qmsum = next(d for d in report["dataset"] if d["label"] == "qmsum")
    mtrag = next(d for d in report["dataset"] if d["label"] == "mtrag")
    full_pool = next(p for p in report["model_pool"] if set(p["pool"]) == set(POOL_MODELS))
    lines.append(
        f"- **整体（all 338）不 routeable，且是结构性不可能**：headroom={_fmt(all_s['headroom'])}，"
        f"而 headroom 上界 ceiling=1−SBS={_fmt(all_s['headroom_ceiling'])} < 0.05——"
        f"即使 oracle 被无限弱模型顶到 1.0，最多也只能拿到 {_fmt(all_s['headroom_ceiling'])}，"
        f"到不了阈值。test（71）headroom={_fmt(test['headroom'])} → not-routeable@0.05（复现 T8 的 0.042254）。"
    )
    lines.append(
        f"- **dataset 分化明显**：mtrag（193）headroom={_fmt(mtrag['headroom'])}，"
        f"ceiling={_fmt(mtrag['headroom_ceiling'])}（强模型 m0 已 0.9896，几乎饱和 oracle）→ not-routeable；"
        f"qmsum（145）headroom={_fmt(qmsum['headroom'])}，95% CI "
        f"[{_fmt(qmsum['headroom_ci95'][0], 4)}, {_fmt(qmsum['headroom_ci95'][1], 4)}] → "
        f"唯一跨过 0.05 阈值的 slice（@0.05 routeable）。"
    )
    lines.append(
        f"- **加弱模型扩 headroom 的空间很小**：headroom = ceiling − beta，"
        f"ceiling=1−SBS 是「加再多模型」的天花板。test 上 m0 单模型 {_fmt(report['model_pool'][0]['single_best_acc'])}，"
        f"m0+m1 边际 +{_fmt(report['model_pool'][3]['headroom'], 4)}，m0+m2 边际 +{_fmt(report['model_pool'][4]['headroom'], 4)}，"
        f"全池 {_fmt(full_pool['headroom'])}；ceiling={_fmt(test['headroom_ceiling'])}，"
        f"当前 beta={_fmt(test['beta'])}（仅 2/71 prefix 三模型全错）。"
        f"要把它顶到 0.05，需新增模型解决这 2 个共同失败 prefix 之一——手头 m0/m1/m2 之外没有该观测。"
    )
    lines.append("")
    lines.append("### 建议（给 lead）")
    lines.append("")
    lines.append(
        "1. **分数据集报告**：整体/mtrag/train/test 的 ceiling 都贴阈值下限，"
        "整体 ceiling=0.0444 甚至 <0.05，加模型或扩样都救不回「整体可 routeable」；"
        "唯一有 headroom 的是 qmsum（0.069 跨 0.05，但 ceiling=0.0897、共同失败仅 3 个，"
        "bootstrap CI 偏宽、对个别前缀敏感）——不建议据此宣布「qmsum 可 routeable」，需扩样确认。"
    )
    lines.append(
        "2. **扩样方向**：qmsum 要稳过 0.05（headroom 置信下界 ≥ 阈值）需要更多 qmsum 前缀；"
        "mtrag/整体加弱模型边际收益极小（m0 已近 oracle，ceiling 已低于阈值），扩模型池不如扩 qmsum 样本。"
    )
    lines.append(
        "3. **所需数据（若没有更多 answer_table 数据）**：①更多 qmsum 前缀（含同 meeting 绑定组，防泄漏）的 "
        "m0/m1/m2 三档真实 correct；②若仍想在 test/整体压 beta，需新增一个「与 m0 失败集互补」的弱模型的真实观测。"
        "仅靠现有 m0/m1/m2 无法把整体 headroom 提到 0.05（ceiling 已不足）。"
    )
    lines.append("")
    lines.append(
        f"结构化结果：`{OUT_JSON.relative_to(BASE).as_posix()}`（脚本 `routeability_audit.py`，门禁口径复用 `routeability.py`）。"
    )

    return "\n".join(lines) + "\n"


# ---- CLI -------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(prog="python routeability_audit.py", description=__doc__)
    ap.add_argument("--answer-table", default=str(DEFAULT_ANSWER_TABLE), help="answer_table JSON 路径")
    ap.add_argument("--n-boot", type=int, default=10_000, help="bootstrap 重采样次数（默认 10000）")
    ap.add_argument("--seed", type=int, default=42, help="bootstrap 随机种子（默认 42）")
    ap.add_argument("--out-json", default=str(OUT_JSON), help="结构化输出 JSON 路径")
    ap.add_argument("--out-md", default=str(OUT_MD), help="Markdown 报告路径")
    args = ap.parse_args()

    report = run(args.answer_table, args.n_boot, args.seed)

    out_json = pathlib.Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    out_md = pathlib.Path(args.out_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_md(report), encoding="utf-8")

    print(json.dumps({"wrote_json": str(out_json), "wrote_md": str(out_md)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
