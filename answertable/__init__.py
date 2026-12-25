#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端侧统一评测 · answer_table 质量矩阵（T1 地基，issue #37）。

把 TwinRouterBench 静态 track 的 **mtrag/qmsum 338 prefix** 作为 per-step 组共同
workload，逐 prefix 记录每个候选 ``(model, quant)`` 的回答质量
（``correct`` 标签 + ``tokens_in/tokens_out``），供 4 个 per-step 路由算法在同一
质量矩阵上离线打分——LLMRouterBench「outcome 矩阵」经验的端侧移植，列从 model
细化为 ``(model, quant)``（量化会改变正确率）。

子模块：

- ``types``：``AnswerEntry`` / ``AnswerTable`` / ``CandidateSpec`` / ``QuantSpec``；
- ``candidates``：候选 ``(model, quant)`` 清单加载（``candidates.json``）；
- ``workload``：TwinRouterBench 静态 track 下载 + 加载（mtrag/qmsum 338 prefix）；
- ``judge``：统一 ``correct`` 判定（exact-match / 确定性算术 / 开放域 LLM-judge）；
- ``split``：``split_by_dataset_then_prompt`` 防泄漏切分；
- ``build``：构建离线 ``answer_table.json``。

用法速览：:

    python -m answertable.workload                 # 下载+校验 TwinRouterBench 数据
    python -m answertable.build                    # 构建离线 answer_table.json

数据卡 / 覆盖范围 / judge / 切分 / license 结论见 ``data/answertable/datacard.md``；
设计依据见 ``docs/LLMRouterBench经验-端侧统一评测.md`` §C.2。
"""
