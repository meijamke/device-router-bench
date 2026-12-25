#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一 ``correct`` 判定（T1：统一 judge/scorer，逐实例可复算）。

判定的方法分三档，由 :func:`judge_correct` 按 workload / 显式 ``method`` 分派：

1. **exact-match**（确定性）：有标准答案的子集，对 ``reference`` 与 ``raw_output``
   做归一化后精确比对（去空白、大小写、收尾标点）；
2. **arithmetic**（确定性算术打分，TwinRouterBench 式优先）：抽取两者末尾数值
   按相对容差比对（无数值可抽时返回 ``None``，不猜）；
3. **open-ended LLM-judge**（开放域，mtRAG/QMSum）：同一个 judge（固定模型 +
   固定 prompt rubric，见 ``OPEN_ENDED_JUDGE_PROMPT``，一字不差取自 TwinRouterBench
   的 ``open_ended_judge_v1``，Apache-2.0），对 faithfulness/appropriateness/
   completeness 三轴判 ``passed``。

``correct ∈ {True, False, None}``：``None`` = 尚未判定（无 client / judge 解析失败 /
确定性 scorer 无把握），一律不猜、不进质量对比。确定性 scorer 是纯函数，逐实例可
复算；LLM-judge 固定 prompt + 模型 + 协议，并把 judge 原始裁决记进 ``evidence`` 供
复算审计。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

# 统一 judge 提示词（一字不差取自 TwinRouterBench
# twinrouterbench/data_generation/prompts/open_ended_judge_v1.txt，Apache-2.0）。
OPEN_ENDED_JUDGE_PROMPT = """\
Judge the current answer against the supplied task, reference evidence, and
conversation prefix. First decide whether the current turn is actually solved,
then assess Faithfulness, Appropriateness, and Completeness independently.

Hard rules:
- Any conflict with supplied evidence is a failure.
- Unsupported factual additions are a failure.
- Missing a required part of the request is a failure.
- Uncertainty in the verdict is a failure.

Return JSON matching:
{
  "passed": true,
  "faithfulness": true,
  "appropriateness": true,
  "completeness": true,
  "evidence_conflict": false,
  "uncertain": false,
  "reason": "..."
}
"""

# 开放域 workload（官方 open-ended judge）。
_OPEN_ENDED_WORKLOADS = ("mtrag", "qmsum")

# 默认 judge 模型画像 id（强档 judge，不参与路由）。
DEFAULT_JUDGE_MODEL_ID = "model:deepseek-v4-pro:v1"


class JudgeClient(Protocol):
    """可替换的 judge 模型客户端（采集期注入真实 API client；测试用 fake）。

    ``complete(model_id, messages)`` 返回对象需有 ``status``（``"ok"``/其它）、
    ``raw_output``（judge 文本）、可选 ``error``。
    """

    def complete(self, model_id: str, messages: Sequence[Mapping[str, Any]]) -> Any:
        ...


@dataclass(frozen=True, slots=True)
class JudgeVerdict:
    """单个 ``(prefix, model, quant)`` 跑分结果的判定。

    ``correct`` 为 bool 是真实判定；为 ``None`` 表示本环境判不了（无 client /
    解析失败 / 确定性 scorer 无把握），``reason``/``evidence`` 给出原因与复算信息。
    """

    correct: bool | None
    method: str
    reason: str = ""
    evidence: Mapping[str, Any] = field(default_factory=dict)


# ------------------------------ 确定性 scorer ------------------------------

def _normalize(text: str | None) -> str:
    """归一化：去首尾空白、收尾标点、统一内部空白、小写。"""
    s = (text or "").strip().lower()
    s = s.strip(".,!?;:\"'`[](){}<> ")
    return re.sub(r"\s+", " ", s)


def exact_match(reference: str | None, raw_output: str | None) -> bool:
    """确定性 exact-match（有标准答案的子集）。"""
    return _normalize(reference) == _normalize(raw_output)


def arithmetic_match(
    reference: str | None,
    raw_output: str | None,
    *,
    rel_tol: float = 1e-6,
) -> bool | None:
    """确定性算术打分：抽取末尾数值按相对容差比对；无数值可抽时返回 ``None``（不猜）。"""
    ref_num = _last_number(reference)
    out_num = _last_number(raw_output)
    if ref_num is None or out_num is None:
        return None
    if ref_num == out_num:
        return True
    denom = max(abs(ref_num), abs(out_num))
    if denom == 0:
        return False
    return abs(ref_num - out_num) / denom <= rel_tol


def _last_number(text: str | None) -> float | None:
    """抽取文本里的最后一个数值（算术答案通常在句末；含千分位/百分号归一）。"""
    if not text:
        return None
    candidates = re.findall(r"-?\d[\d,]*(?:\.\d+)?%?", text)
    if not candidates:
        return None
    raw = candidates[-1]
    is_pct = raw.endswith("%")
    raw = raw.rstrip("%").replace(",", "")
    try:
        value = float(raw)
    except ValueError:
        return None
    return value / 100.0 if is_pct else value


# ------------------------------ open-ended LLM-judge ------------------------------

def _parse_judge_json(text: str | None) -> dict[str, Any] | None:
    content = (text or "").strip()
    if content.startswith("```") and content.endswith("```"):
        content = content[3:-3].strip()
        if content.startswith("json"):
            content = content[4:].lstrip()
    try:
        raw = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        if start < 0:
            return None
        try:
            obj, end = json.JSONDecoder().raw_decode(content[start:])
        except json.JSONDecodeError:
            return None
        if content[start + end :].strip():
            return None
        raw = obj
    return raw if isinstance(raw, dict) else None


def _normalize_messages(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把 TwinRouterBench 的 raw messages 规范成可序列化的 [{role, content}]。"""
    cleaned: list[dict[str, Any]] = []
    for raw in messages:
        role = raw.get("role")
        if not role:
            continue
        content = raw.get("content")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, Mapping) and part.get("type") == "text"
            )
        elif content is None:
            content = ""
        cleaned.append({"role": role, "content": content})
    return cleaned


def judge_open_ended(
    record: Mapping[str, Any],
    raw_output: str,
    *,
    client: JudgeClient,
    judge_model_id: str = DEFAULT_JUDGE_MODEL_ID,
    reference: Any = None,
) -> JudgeVerdict:
    """官方 open-ended judge（mtRAG / QMSum 复用）。沿用 TwinRouterBench
    ``judge_open_ended`` 协议：task messages + 候选答案 +（可选）reference 交给 judge
    模型，回收结构化 JSON 裁决。"""
    benchmark = str(record.get("benchmark"))
    method = f"{benchmark}_open_ended_judge"
    task_messages = _normalize_messages(record.get("messages") or [])
    payload = {
        "task_messages": task_messages,
        "candidate_responses": [{"role": "assistant", "content": raw_output or ""}],
        "reference": reference,
        "conversation_prefixes": [task_messages],
    }
    result = client.complete(
        judge_model_id,
        [
            {"role": "system", "content": OPEN_ENDED_JUDGE_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
    )
    if getattr(result, "status", "error") != "ok":
        return JudgeVerdict(
            correct=None,
            method=method,
            reason=(
                f"judge 模型调用失败："
                f"{getattr(result, 'error', '') or getattr(result, 'status', '')}"
            ),
        )
    raw = _parse_judge_json(getattr(result, "raw_output", "") or "")
    if raw is None:
        return JudgeVerdict(
            correct=None,
            method=method,
            reason="judge 模型未返回合法 JSON 对象（拒绝猜测裁决）",
        )
    passed = raw.get("passed")
    if type(passed) is not bool:
        return JudgeVerdict(
            correct=None,
            method=method,
            reason=f"judge 缺 passed 布尔字段：{raw.get('passed')!r}",
        )
    evidence = {
        "faithfulness": raw.get("faithfulness"),
        "appropriateness": raw.get("appropriateness"),
        "completeness": raw.get("completeness"),
        "evidence_conflict": raw.get("evidence_conflict"),
        "uncertain": raw.get("uncertain"),
        "judge_model_id": judge_model_id,
    }
    return JudgeVerdict(
        correct=passed,
        method=method,
        reason=str(raw.get("reason", "")),
        evidence=evidence,
    )


# ------------------------------ 统一分派 ------------------------------

def judge_correct(
    record: Mapping[str, Any],
    raw_output: str | None,
    *,
    reference: str | None = None,
    client: JudgeClient | None = None,
    judge_model_id: str = DEFAULT_JUDGE_MODEL_ID,
    method: str | None = None,
) -> JudgeVerdict:
    """统一判定 ``correct``：按显式 ``method`` 或 workload 分派。

    - ``method="exact_match"`` → :func:`exact_match`；
    - ``method="arithmetic"`` → :func:`arithmetic_match`；
    - ``method="open_ended"`` 或 mtrag/qmsum 默认 → :func:`judge_open_ended`
      （无 ``client`` 时 ``correct=None``，理由注明「无 judge client」，不冒充已判）。
    """
    benchmark = str(record.get("benchmark"))
    chosen = method or ("open_ended" if benchmark in _OPEN_ENDED_WORKLOADS else "exact_match")

    if chosen == "exact_match":
        return JudgeVerdict(
            correct=exact_match(reference, raw_output),
            method="exact_match",
            reason="exact-match（归一化后精确比对）",
        )
    if chosen == "arithmetic":
        ok = arithmetic_match(reference, raw_output)
        return JudgeVerdict(
            correct=ok,
            method="arithmetic",
            reason="arithmetic（末尾数值相对容差比对）" if ok is not None else "无数值可抽，判不了",
        )
    if chosen == "open_ended":
        if client is None:
            return JudgeVerdict(
                correct=None,
                method=f"{benchmark}_open_ended_judge",
                reason="开放域 workload 需真实 judge client；当前无 client，尚未判定",
            )
        return judge_open_ended(
            record, raw_output or "", client=client, judge_model_id=judge_model_id,
            reference=reference,
        )
    return JudgeVerdict(
        correct=None,
        method=f"{benchmark}_unknown",
        reason=f"未知判定方法：{chosen!r}",
    )
