"""确定性判定器：输入点检项的断言 + UI 观测帧，输出上游同款三态判定。

verdict 只有 passed / failed / inconclusive，与 munk.judging.models.JudgeVerdict 一致；
证据用 "帧标签#节点序号" 标识，便于回溯到截图与 XML。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from nodes import Frame, UiNode

PASSED = "passed"
FAILED = "failed"
INCONCLUSIVE = "inconclusive"


@dataclass
class AssertionOutcome:
    assertion: str
    verdict: str
    reason: str
    evidence_ids: list[str] = field(default_factory=list)
    missing_evidence: str = ""


def find_nodes(nodes: list[UiNode], target: str) -> list[tuple[int, UiNode]]:
    """定位：id/ 前缀匹配 resource-id，desc/ 匹配 content-desc，否则匹配可见文本。"""
    target = (target or "").strip()
    if not target:
        return []
    lowered = target.lower()
    hits: list[tuple[int, UiNode]] = []
    for position, node in enumerate(nodes):
        if lowered.startswith("id/"):
            needle = lowered[3:]
            if needle and needle in node.resource_id.lower():
                hits.append((position, node))
        elif lowered.startswith("desc/"):
            needle = lowered[5:]
            if needle and needle in node.content_desc.lower():
                hits.append((position, node))
        elif target in node.text or target in node.content_desc:
            hits.append((position, node))
    return hits


def _evidence(frame: Frame, hits: list[tuple[int, UiNode]], limit: int = 3) -> list[str]:
    ids = [f"{frame.label}#{position}" for position, _ in hits[:limit]]
    if frame.screenshot and ids:
        ids[0] = f"{ids[0]}@{frame.screenshot}"
    return ids


def _evaluate_one(kind: str, target: str, expected: str, frames: list[Frame]) -> AssertionOutcome:
    assertion = f"{kind}({target}{'=' + expected if expected else ''})"
    if kind == "none":
        return AssertionOutcome(assertion, INCONCLUSIVE, "该点检项没有确定性断言",
                                missing_evidence="需要补一条结构化断言，或改由人工/模型判定")
    if not frames:
        return AssertionOutcome(assertion, INCONCLUSIVE, "没有可用观测帧",
                                missing_evidence="需要至少一帧 uiautomator 树")

    def matches(frame: Frame) -> list[tuple[int, UiNode]]:
        if kind.startswith("text_") and not target:
            return [(pos, node) for pos, node in enumerate(frame.nodes) if expected and expected in node.text]
        return find_nodes(frame.nodes, target)

    if kind == "is_navigated":
        if len(frames) < 2:
            return AssertionOutcome(assertion, INCONCLUSIVE, "跳转判定需要跳转前后两帧，当前只有一帧",
                                    missing_evidence="跳转前的一帧观测")
        last = frames[-1]
        hits = matches(last)
        if hits:
            return AssertionOutcome(assertion, PASSED, f"末帧 {last.label} 命中目标页面特征", _evidence(last, hits))
        return AssertionOutcome(assertion, FAILED, f"末帧 {last.label} 未出现目标页面特征：{target}",
                                missing_evidence="确认执行是否真的跳转")

    hit_frames = [(frame, matches(frame)) for frame in frames]
    any_hits = [(frame, hits) for frame, hits in hit_frames if hits]

    if kind == "absent":
        if any_hits:
            frame, hits = any_hits[0]
            return AssertionOutcome(assertion, FAILED, f"不应出现的元素出现在 {frame.label}", _evidence(frame, hits))
        if all(not frame.nodes for frame in frames):
            return AssertionOutcome(assertion, INCONCLUSIVE, "所有帧的 UI 树均为空，无法证明“不存在”",
                                    missing_evidence="有效的页面结构树（空树通常意味着抓取失败或权限不足）")
        return AssertionOutcome(assertion, PASSED, "所有观测帧均未出现目标元素", [f"{frames[0].label}#absent"])

    if not any_hits:
        tree_unusable = all(not frame.nodes for frame in frames)
        return AssertionOutcome(
            assertion,
            INCONCLUSIVE if tree_unusable else FAILED,
            "所有帧的 UI 树均为空，无法判定目标是否存在" if tree_unusable else f"所有观测帧均未出现目标：{target}",
            missing_evidence="有效的页面结构树（空树通常是抓取失败或权限不足）" if tree_unusable else "",
        )

    frame, hits = any_hits[0]
    nodes = [node for _, node in hits]

    if kind in {"exists", "text_contains"}:
        return AssertionOutcome(assertion, PASSED, f"在 {frame.label} 命中 {len(hits)} 个节点", _evidence(frame, hits))
    if kind == "count_min":
        want = int(expected or "1")
        got = len(hits)
        return AssertionOutcome(assertion, PASSED if got >= want else FAILED,
                                f"命中 {got} 个，期望不少于 {want}", _evidence(frame, hits))
    if kind == "text_equals":
        exact = [node for node in nodes if node.text.strip() == expected.strip()]
        if exact:
            return AssertionOutcome(assertion, PASSED, "文本精确匹配", _evidence(frame, [(p, n) for p, n in hits if n in exact]))
        return AssertionOutcome(assertion, FAILED,
                                f"目标文本为“{nodes[0].text.strip()}”，期望“{expected}”", _evidence(frame, hits))
    if kind in {"state_checked", "state_unchecked"}:
        want = kind == "state_checked"
        ok = [node for node in nodes if node.checked == want]
        if ok:
            return AssertionOutcome(assertion, PASSED, f"勾选状态符合（checked={want}）",
                                    _evidence(frame, [(p, n) for p, n in hits if n in ok]))
        return AssertionOutcome(assertion, FAILED, f"实际勾选状态为 checked={nodes[0].checked}", _evidence(frame, hits))
    if kind in {"is_enabled", "is_disabled"}:
        want = kind == "is_enabled"
        ok = [node for node in nodes if node.enabled == want]
        if ok:
            return AssertionOutcome(assertion, PASSED, f"可用性符合（enabled={want}）",
                                    _evidence(frame, [(p, n) for p, n in hits if n in ok]))
        return AssertionOutcome(assertion, FAILED, f"实际 enabled={nodes[0].enabled}", _evidence(frame, hits))
    return AssertionOutcome(assertion, INCONCLUSIVE, f"未实现的断言类型：{kind}",
                            missing_evidence="该断言类型需要实现后才能判定")


@dataclass
class CaseVerdict:
    case_id: str
    title: str
    verdict: str
    summary: str
    outcomes: list[AssertionOutcome]
    evidence_ids: list[str]
    missing_evidence: list[str]


def judge_case(case_id: str, title: str, assertions, frames: list[Frame]) -> CaseVerdict:
    outcomes = [_evaluate_one(item.kind, item.target, item.expected, frames) for item in assertions]
    if not outcomes:
        outcomes = [_evaluate_one("none", "", "", frames)]
    if any(item.verdict == FAILED for item in outcomes):
        verdict = FAILED
    elif any(item.verdict == INCONCLUSIVE for item in outcomes):
        verdict = INCONCLUSIVE
    else:
        verdict = PASSED
    reasons = [item.reason for item in outcomes if item.verdict != PASSED] or [outcomes[0].reason]
    return CaseVerdict(
        case_id=case_id,
        title=title,
        verdict=verdict,
        summary="；".join(dict.fromkeys(reasons)),
        outcomes=outcomes,
        evidence_ids=[evidence for item in outcomes for evidence in item.evidence_ids],
        missing_evidence=[item.missing_evidence for item in outcomes if item.missing_evidence],
    )
