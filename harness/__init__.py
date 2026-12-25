#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一评测 harness（T5）：一键「跑任意算法 → device_bank → 第 1/2 层 → 组内帕累托
+ AIQ/hypervolume + L-DCG → 分单元表头」。

落地 issue #41 与 ``docs/横向可比性审视.md`` §5.4 工单 ④（C1/C4/C5）+ 补
``docs/对话查漏补缺-2026-12-25.md`` 遗漏的延迟加权指标 L-DCG/Acc@1-L。

模块划分：

- :mod:`harness.units`  评测单元（决策单元）登记：14 算法 → 7 单元 + 范式/决策语义/判决档。
- :mod:`harness.metrics` 纯函数度量：帕累托前沿 / AIQ / hypervolume / L-DCG / Acc@1-L / bootstrap CI。
- :mod:`harness.runner`  统一 runner：逐算法第 1/2 层打分 → 组内帕累托 + 单值度量 + 分单元表。
- :mod:`harness.table`   分单元表头（C5）渲染（markdown / JSON）。
- :mod:`harness.plot`    零依赖 SVG 帕累托图。
"""

__all__ = ["units", "metrics", "runner", "table", "plot"]
