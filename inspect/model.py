"""点检工具的输入契约与结果状态。

状态沿用交接文档里的五态（67106398-readable.md:199），不新造词：
FAIL_PRODUCT 是点检结论，ERROR_AUTOMATION 是工具自己走不动，两者绝不能合并——
只有后者才允许叫模型来改步骤。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PASS = "PASS"
FAIL_PRODUCT = "FAIL_PRODUCT"
BLOCKED_ENVIRONMENT = "BLOCKED_ENVIRONMENT"
UNCERTAIN = "UNCERTAIN"
ERROR_AUTOMATION = "ERROR_AUTOMATION"

STATUSES = (PASS, FAIL_PRODUCT, BLOCKED_ENVIRONMENT, UNCERTAIN, ERROR_AUTOMATION)

# 判定来源：local = 代码从界面树算出来的；model = 模型看图说的；human = 机器判不了留给人
LOCAL = "local"
MODEL = "model"
HUMAN = "human"

VERDICT_SOURCES = (LOCAL, MODEL, HUMAN)

ACTIONS = ("tap", "type", "back", "scroll", "wait", "launch")
MUTATING_ACTIONS = ("type",)
SCROLL_DIRECTIONS = ("up", "down")


@dataclass
class Request:
    """一行点检表 = 一个请求。expected_text 永远来自表原文，不接受模型改写。"""
    request_id: str
    title: str
    expected_text: str = ""
    procedure_text: str = ""
    target_package: str = ""
    hints: list[str] = field(default_factory=list)
    row_no: int = 0
    origin_fingerprint: str = ""
    page: str = ""


@dataclass
class Step:
    step_id: str
    action: str
    find: str = ""
    text: str = ""
    direction: str = ""
    seconds: float = 0.0
    description: str = ""

    def label(self) -> str:
        if self.action == "tap":
            return f'tap "{self.find}"'
        if self.action == "type":
            return f'type "{self.text}"'
        if self.action == "scroll":
            return f"scroll {self.direction}"
        if self.action == "launch":
            return f"launch {self.find}"
        return self.action


@dataclass
class Plan:
    request_id: str
    target_package: str = ""
    steps: list[Step] = field(default_factory=list)
    page_signature: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    origin: str = "model"


@dataclass
class Evidence:
    evidence_id: str
    kind: str
    path: str
    step_id: str = ""
    detail: str = ""


@dataclass
class StepRecord:
    step: Step
    status: str
    reason: str = ""
    frame_label: str = ""
    candidate_count: int = 0
    candidates: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class CheckResult:
    subject: str
    expected: str
    actual: str
    status: str
    verdict_source: str
    reason: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    # path = "有没有走到那一屏"（工具层面），product = "这一屏对不对"（点检结论）。
    # 只有 product 层进通过率，否则"到对了屏"会被算成"检过了"。
    layer: str = "product"


@dataclass
class RunResult:
    request: Request
    plan: Plan | None
    records: list[StepRecord] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    status: str = UNCERTAIN
    reason: str = ""
    llm_calls: int = 0
    repairs: int = 0
    evidence: list[Evidence] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    # 屏复用（按目标页分组）的可追溯字段：没复位直接接着上一项的屏跑，必须在报告里看得见
    reused_start: bool = False
    reuse_note: str = ""

    def local_checks(self) -> list[CheckResult]:
        return [item for item in self.checks if item.verdict_source == LOCAL]

    def model_checks(self) -> list[CheckResult]:
        return [item for item in self.checks if item.verdict_source == MODEL]


def to_dict(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        out = {key: to_dict(getattr(value, key)) for key in value.__dataclass_fields__}
        label = getattr(value, "label", None)
        if callable(label):
            out["label"] = label()
        return out
    if isinstance(value, (list, tuple)):
        return [to_dict(item) for item in value]
    if isinstance(value, dict):
        return {key: to_dict(item) for key, item in value.items()}
    return value
