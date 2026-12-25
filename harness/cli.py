#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""harness CLI：一键横评入口。

用法示例：

    python -m harness run \\
      --algorithms '{"agentrouter": {"unit": "per-step", "bank": "results/agentrouter_bank.jsonl"},
                      "edgerouter": {"unit": "per-step", "bank": "results/edgerouter_bank.jsonl"}}' \\
      --answer-table data/answertable/answer_table.json \\
      --out results/harness.json --report results/harness.md --plot-dir results/plots

- ``--algorithms``：JSON 对象 ``{算法 key: {unit, bank}}``，或指向该 JSON 的文件路径。
  ``bank`` = adapter 产出的 device_bank JSONL 路径（「写 adapter + 产出一份
  device_bank 行」即可入榜）。
- ``--answer-table``：T1 离线质量矩阵（可选；用于 routeability 门禁 + baseline 集）。
- ``--out``：结构化报告 JSON（routeability + 分单元 leaderboard + 组内帕累托）。
- ``--report``：分单元表头 markdown（C5）。
- ``--plot-dir``：每个有可用点的单元写一张 ``<unit>.svg`` 组内帕累托图。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parent
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import runner, table, plot  # noqa: E402


def _read_json_lines(path: str | pathlib.Path) -> list[dict]:
    p = pathlib.Path(path)
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _parse_algorithms(spec: str) -> dict[str, runner.AlgorithmInput]:
    """``--algorithms`` 参数：JSON 对象（``{key: {unit, bank}}``）或 JSON 文件路径。"""
    text = spec.strip()
    if pathlib.Path(text).exists():
        data = json.loads(pathlib.Path(text).read_text(encoding="utf-8"))
    else:
        data = json.loads(text)
    out: dict[str, runner.AlgorithmInput] = {}
    for key, cfg in data.items():
        rows = _read_json_lines(cfg["bank"])
        out[key] = runner.AlgorithmInput(unit=cfg.get("unit", "per-step"), rows=rows)
    return out


def _load_cost_model(path: str | None) -> dict | None:
    if not path:
        return None
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m harness",
        description="统一评测 harness：一键横评 + 组内帕累托 + AIQ/hypervolume + L-DCG + 分单元表头。",
    )
    ap.add_argument("--algorithms", required=True,
                    help='JSON 对象 {"算法 key": {"unit", "bank"}} 或 JSON 文件路径')
    ap.add_argument("--answer-table", default=None, help="T1 answer_table JSON（可选）")
    ap.add_argument("--split", choices=["test", "train", "all"], default="test")
    ap.add_argument("--threshold", type=float, default=0.05, help="headroom 门禁阈值")
    ap.add_argument("--margin", type=float, default=0.0, help="MARC 部署边际")
    ap.add_argument("--cost-model", default=None, help="成本模型覆盖 JSON（测试/真实价）")
    ap.add_argument("--out", default=None, help="结构化报告 JSON 输出路径")
    ap.add_argument("--report", default=None, help="分单元表头 markdown 输出路径")
    ap.add_argument("--plot-dir", default=None, help="组内帕累托 SVG 输出目录")
    args = ap.parse_args(argv)

    algorithms = _parse_algorithms(args.algorithms)
    cm = _load_cost_model(args.cost_model)

    report = runner.run(
        algorithms,
        answer_table=args.answer_table,
        split=args.split,
        headroom_threshold=args.threshold,
        margin=args.margin,
        cm=cm,
    )

    if args.out:
        out = pathlib.Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out}")

    if args.report:
        md = table.render_report(report)
        rp = pathlib.Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(md, encoding="utf-8")
        print(f"wrote {rp}")

    if args.plot_dir:
        pdir = pathlib.Path(args.plot_dir)
        pdir.mkdir(parents=True, exist_ok=True)
        for unit, unit_report in report["units"].items():
            pareto = unit_report.get("pareto") or {}
            if not pareto.get("points"):
                continue
            svg = plot.svg_pareto(unit, pareto)
            (pdir / f"{unit}.svg").write_text(svg, encoding="utf-8")
        print(f"wrote plots to {pdir}")

    # 控制台摘要：分单元表头 markdown（不产跨单元总排名）。
    if not args.out and not args.report:
        print(table.render_report(report))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
