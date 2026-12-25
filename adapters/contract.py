#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「轨迹生产者 adapter」最小接口契约。

一个路由算法要接入 DeviceRouterBench 对比，**只产出同一份 ``device_bank.jsonl``
step-level 行即可**，不要求两个算法共用一个类继承体系、不引入插件注册/通用框架
（过度抽象要避免，见 ``docs/审视-对比口径具体化与第2层打分.md`` §3.1 / §4.10）。

契约 = 这个 Protocol + 下面这些硬约束（一票否决）：

输入（随算法而异，由各自 adapter 读取）
  - 三层配置：``models.json`` / ``devices.json`` / ``endpoints.json`` /
    ``scenarios.json``，抽象 id 映射与反查走 ``constants.py``；
  - 路由算法产出的「每步决策 + 观测」轨迹（step-level 记录）。

输出
  - ``device_bank.jsonl`` 的 step 行，每行必须过 ``device_schema.json``
    （14 个 required 字段；抽象 id ``d?``/``m?``/``s?``；``target_model_id`` 可选、可为 null）。
  - 可选扩展字段（不新增 required）：``signals``（路由信号中间量）与
    ``decision``/``rank``/``abstained``/``defer``（非 pick-one 输出规范化，见硬约束 6）；
    ``energy_j``/``deployment_id``/``state_snapshot``（真机能耗 + 部署 + 热/电量/负载/网络
    快照，T10 采集，adapter 一般不含这些观测、如实留空即可）。

硬约束（一票否决）
  1. ``device_id`` 必须是 ``devices.json`` 里登记的抽象 id；
  2. ``model_id`` 必须是 ``models.json`` 里登记的抽象 id；
  3. ``(device_id, model_id)`` 必须是 ``endpoints.json`` 里登记的合法端点组合
     （一设备多模型时按 ``(device, model)`` 查端点，见
     ``constants.endpoint_by_device_model``）；
  4. 解耦红线：adapter 代码**不得出现**具体设备名/型号/组名/画像名；这些具体名只
     允许出现在配置里（``label/uuid/legacy_name``，或本包内的 adapter 映射配置的
     「观测名」列）。映射一律从配置加载，不在代码里硬编码。
  5. 「上云 / 复合（无单一设备）」这类**没有 (device, model) 端点**的步必须如实标
     ``is_cloud=true`` / ``is_composite=true``，并把 ``device_id``/``model_id`` 置
     ``null``（不得给云或复合硬塞一个假设备）。旧行（非 cloud、非 composite）仍须
     ``device_id``/``model_id`` 为合法抽象 id。
  6. 「输出规范化」（非 pick-one，见 ``device_schema.json``）：排序 / 拒答 / 三态 /
     commit-continue-defer / 委派等**非 pick-one 输出**必须规范化表达为
     ``decision``（决策语义标签）+ ``selected_endpoint``（即本行 ``device_id`` +
     ``model_id`` 最终选中的端点）+ 可选 ``rank``（排序位次）/ ``abstained``（拒答）
     / ``defer``（defer-human）。pick-one 时 ``decision`` 可省略；排序/拒答/defer 的
     额外结果必须如实落在对应可选字段，不得丢弃语义硬塞成一个 pick-one 端点。

``convert_step`` 返回的一行不强制在此处做 schema 校验；但校准/测试里要求
``jsonschema.validate(row, device_schema)`` 通过，CI 以 ``tests/`` 里的校验为准。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Protocol, runtime_checkable


@runtime_checkable
class TrajectoryProducerAdapter(Protocol):
    """把「路由算法每步决策/观测轨迹」转成 DeviceRouterBench 的 step 行。

    一个 adapter 实现这个 Protocol 即满足契约：实现 ``convert_step``（单步 → 单行），
    并让 ``convert`` 批量产出`` device_bank.jsonl`` 行列表。字段级映射规则与「如实说明
    缺省取法」由各 adapter 的 docstring 说明（见 ``agentrouter_adapter.py``）。
    非 pick-one 输出按硬约束 6 规范化为 ``decision`` + ``selected_endpoint``
    （``device_id``/``model_id``）+ 可选 ``rank``/``abstained``/``defer``。
    """

    def convert_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """一路由算法的一步轨迹记录 → 一条 ``device_bank`` step 行。

        ``step`` 是「随算法而异」的 step-level 输入（例如 AgentRouter 的
        ``device_trajectory.step_to_dict`` 输出）。返回行必须满字段见契约 docstring
        的硬约束（device/model 来自配置；cloud/composite 如实标 null）。
        """
        ...

    def convert(self, steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """多步轨迹记录 → 多行（默认逐条调 :meth:`convert_step`）。"""
        ...