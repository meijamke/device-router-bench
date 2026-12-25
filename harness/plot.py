#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 SVG 帕累托图（组内质量-成本前沿）。

纯 Python 生成 SVG 字符串，不引入 matplotlib 等绘图依赖（保持 ``requirements.txt``
只钉 ``jsonschema``）。坐标轴：x = 成本（越小越好，右增）、y = 质量（越大越好，上增）；
非支配前沿点高亮并连线，支配点空心。图上只画**组内**点，跨单元不画一张总图。
"""
from __future__ import annotations

import html
from typing import Any, Mapping


def _escape(s: Any) -> str:
    return html.escape(str(s))


def svg_pareto(
    unit: str,
    pareto: Mapping[str, Any],
    *,
    width: int = 640,
    height: int = 400,
    margin: int = 48,
) -> str:
    """生成一个单元的组内帕累托 SVG。

    ``pareto`` = ``runner._pareto`` 的输出（``points``/``frontier``）。无可用点时
    返回带说明的空图。返回的 SVG 含 ``viewBox``，可直接嵌入 markdown/HTML。
    """
    points = list(pareto.get("points") or [])
    title = f"组内帕累托（{unit}）：质量 × 成本"
    if not points:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">'
            f'<text x="{margin}" y="{height // 2}" font-family="sans-serif" '
            f'font-size="14" fill="#666">无可用点（质量/成本缺失）</text></svg>'
        )

    xs = [p["cost"] for p in points]
    ys = [p["quality"] for p in points]
    xmin, xmax = min(xs), max(xs)
    # 成本跨度可能为 0（单点），留最小显示范围避免除零。
    xspan = (xmax - xmin) or 1.0
    ymin, ymax = 0.0, 1.0

    def px(x: float) -> float:
        return margin + (x - xmin) / xspan * (width - 2 * margin)

    def py(y: float) -> float:
        return height - margin - (y - ymin) / (ymax - ymin) * (height - 2 * margin)

    frontier_keys = {p["algorithm"] for p in pareto.get("frontier") or []}

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">'
    )
    parts.append(f'<text x="{width // 2}" y="24" text-anchor="middle" '
                 f'font-family="sans-serif" font-size="15" font-weight="bold">'
                 f'{_escape(title)}</text>')
    # 轴标签
    parts.append(f'<text x="{width // 2}" y="{height - 8}" text-anchor="middle" '
                 f'font-family="sans-serif" font-size="12" fill="#555">成本（净 $/步，越小越好）→</text>')
    parts.append(f'<text x="14" y="{height // 2}" text-anchor="middle" '
                 f'font-family="sans-serif" font-size="12" fill="#555" '
                 f'transform="rotate(-90 14 {height // 2})">质量（RowPass，越大越好）→</text>')
    # 轴
    parts.append(f'<line x1="{margin}" y1="{height - margin}" x2="{width - margin}" '
                 f'y2="{height - margin}" stroke="#999" stroke-width="1"/>')
    parts.append(f'<line x1="{margin}" y1="{margin}" x2="{margin}" '
                 f'y2="{height - margin}" stroke="#999" stroke-width="1"/>')

    # 前沿连线（按成本升序）
    front_sorted = sorted(pareto.get("frontier") or [], key=lambda p: p["cost"])
    if len(front_sorted) >= 2:
        poly = " ".join(f"{px(p['cost']):.1f},{py(p['quality']):.1f}" for p in front_sorted)
        parts.append(f'<polyline points="{poly}" fill="none" stroke="#d33" '
                     f'stroke-width="2" stroke-dasharray="4,3"/>')

    # 点 + 标签
    for p in points:
        cx, cy = px(p["cost"]), py(p["quality"])
        on_front = p["algorithm"] in frontier_keys
        color = "#d33" if on_front else "#999"
        fill = "#d33" if on_front else "#fff"
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="{fill}" '
                     f'stroke="{color}" stroke-width="2"/>')
        parts.append(f'<text x="{cx + 7:.1f}" y="{cy - 6:.1f}" font-family="sans-serif" '
                     f'font-size="11" fill="#333">{_escape(p["algorithm"])}</text>')

    parts.append("</svg>")
    return "".join(parts)
