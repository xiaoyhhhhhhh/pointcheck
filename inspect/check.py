"""判定：断言一律从表里那一行来，本地能算就算，算不出就交模型/人。

这里刻意保守——M1 原型验证过关键词提取会静默猜错（PLAN.md §3.2 路 C），
所以只有能在原文里找到字面依据的提取才允许变成断言，其余一律不猜。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from model import (FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS, UNCERTAIN, CheckResult)
from ui import Frame, any_node

ASSERTION_KINDS = ("exists", "absent", "text_contains", "text_equals", "state_checked",
                   "state_unchecked", "is_enabled", "is_disabled", "count_min")

QUOTED = re.compile(r"[“\"']([^”\"']{1,20})[”\"']")
SWITCH_ON = re.compile(r"(.{0,10}?(?:开关|按钮|选项)).{0,8}?(默认)?(打开|开启|为?开|启用|ON)")
ABSENT = re.compile(r"(不显示|不出现|没有|不应存在|看不到|不展示)\s*(.{1,14})")
SUBJECTIVE = re.compile(r"(正常|清晰|美观|流畅|不错|合理|友好|无异常|体验|布局|对齐|错位)")


@dataclass
class Assertion:
    kind: str
    target: str = ""
    expected: str = ""
    source_text: str = ""
    origin: str = "table"

    def label(self) -> str:
        if self.target and self.expected:
            return f"{self.kind}({self.target}={self.expected})"
        return f"{self.kind}({self.target or self.expected})"


@dataclass
class RowCheck:
    deterministic: list[Assertion] = field(default_factory=list)
    reason: str = ""
    wants_model: bool = False


def derive_assertions(expected_text: str, *, sidecar: Assertion | None = None) -> RowCheck:
    text = (expected_text or "").strip()
    if sidecar is not None and sidecar.kind in ASSERTION_KINDS:
        sidecar.origin = "table_column"
        sidecar.source_text = text
        return RowCheck(deterministic=[sidecar])
    if not text:
        return RowCheck(reason="这一行没有写预期结果", wants_model=True)

    quoted = [match.group(1).strip() for match in QUOTED.finditer(text) if match.group(1).strip()]
    switch = SWITCH_ON.search(text)
    if switch:
        # "推送开关默认打开" 里的名词才是界面上的文字，"开关"是人对它的称呼
        noun = quoted[0] if quoted else re.sub(r"(开关|按钮|选项|条目)$", "", switch.group(1).strip()) or switch.group(1).strip()
        if noun:
            return RowCheck(deterministic=[Assertion("state_checked", target=noun, expected="true", source_text=text)])

    # 否定句必须排在引号提取前面：否则"列表里没有“水印”"会被提成"水印存在"，判反方向
    absent = ABSENT.search(text)
    if absent:
        target = re.sub(r"[。，,；;]", "", absent.group(2)).strip() or (quoted[0] if quoted else "")
        if target:
            return RowCheck(deterministic=[Assertion("absent", target=target, source_text=text)])

    if quoted:
        found = [Assertion("text_contains", target=literal, expected=literal, source_text=text) for literal in quoted[:3]]
        return RowCheck(deterministic=found)

    if SUBJECTIVE.search(text):
        return RowCheck(reason="预期结果是主观描述，结构树里没有可比信号", wants_model=True)
    return RowCheck(reason="提不出带字面依据的断言", wants_model=True)


def evaluate(assertion: Assertion, frame: Frame) -> CheckResult:
    if not frame.nodes:
        return CheckResult(assertion.label(), assertion.expected or assertion.target, "（界面树为空）",
                           UNCERTAIN, LOCAL, "界面树里没有任何节点，无法判定（通常是抓取失败或该 App 禁止 dump）")
    hits = any_node(frame, assertion.target) if assertion.target else []
    matched = [item.node for item in hits]
    reason_prefix = f"依据表里原文“{assertion.source_text[:40]}”" if assertion.source_text else "表内断言"

    if assertion.kind == "absent":
        if hits:
            return CheckResult(assertion.label(), "不应出现", f"出现在 {frame.label}：{matched[0].describe()}",
                               FAIL_PRODUCT, LOCAL, reason_prefix)
        return CheckResult(assertion.label(), "不应出现", "所有节点均未命中", PASS, LOCAL, reason_prefix)

    if assertion.kind == "count_min":
        needle = assertion.target
        try:
            want = int(assertion.expected or "1")
        except ValueError:
            return CheckResult(assertion.label(), assertion.expected, "", UNCERTAIN, LOCAL,
                               "count_min 的期望值必须是数字")
        got = _count_matching(frame, needle)
        return CheckResult(assertion.label(), f"“{needle}”至少出现 {want} 次", f"命中 {got} 次",
                           PASS if got >= want else FAIL_PRODUCT, LOCAL, reason_prefix)

    if not hits:
        return CheckResult(assertion.label(), assertion.expected or assertion.target,
                           f"在 {frame.label} 未命中", FAIL_PRODUCT, LOCAL,
                           f"{reason_prefix}；当前可见文字：{' / '.join(frame.visible_texts()[:20])}")

    if assertion.kind == "exists":
        return CheckResult(assertion.label(), "存在", f"命中 {len(hits)} 个", PASS, LOCAL, reason_prefix)
    if assertion.kind == "text_contains":
        node = matched[0]
        ok = assertion.expected in (node.text + node.content_desc)
        return CheckResult(assertion.label(), assertion.expected, node.text or node.content_desc,
                           PASS if ok else FAIL_PRODUCT, LOCAL, reason_prefix)
    if assertion.kind == "text_equals":
        node = matched[0]
        ok = node.text.strip() == assertion.expected.strip()
        return CheckResult(assertion.label(), assertion.expected, node.text.strip(),
                           PASS if ok else FAIL_PRODUCT, LOCAL, reason_prefix)
    if assertion.kind in {"state_checked", "state_unchecked"}:
        want = assertion.kind == "state_checked"
        node = matched[0]
        return CheckResult(assertion.label(), f"checked={want}", f"checked={node.checked}",
                           PASS if node.checked == want else FAIL_PRODUCT, LOCAL, reason_prefix)
    if assertion.kind in {"is_enabled", "is_disabled"}:
        want = assertion.kind == "is_enabled"
        node = matched[0]
        return CheckResult(assertion.label(), f"enabled={want}", f"enabled={node.enabled}",
                           PASS if node.enabled == want else FAIL_PRODUCT, LOCAL, reason_prefix)
    return CheckResult(assertion.label(), assertion.expected, "", UNCERTAIN, LOCAL, f"未实现断言类型 {assertion.kind}")


def _count_matching(frame: Frame, needle: str) -> int:
    return sum(1 for node in frame.nodes if needle and (needle in node.text or needle in node.content_desc))


def check_page_signature(plan_signature: list[str], frame: Frame) -> CheckResult | None:
    """到没到对的那一屏——这是工具问题(UNCERTAIN)，不是产品缺陷，不能算 FAIL_PRODUCT。"""
    if not plan_signature:
        return None
    texts = frame.visible_texts()
    missing = [item for item in plan_signature if not any(item in text for text in texts)]
    if missing:
        return CheckResult("到达目标屏校验", " / ".join(plan_signature), f"缺少 {' / '.join(missing)}",
                           UNCERTAIN, LOCAL, "路径执行完了但屏幕特征对不上，不能据此判产品失败", layer="path")
    return CheckResult("到达目标屏校验", " / ".join(plan_signature), "特征全部命中", PASS, LOCAL,
                       "计划自带的页面特征", layer="path")


MODEL_SYSTEM = """你在替人看一眼 Android 界面截图，回答一条点检项是否成立。
只输出 JSON：{"status":"PASS|FAIL_PRODUCT|UNCERTAIN","reason":"一句话依据你看到的具体文字或区域"}
规则：看不到能支持结论的证据就给 UNCERTAIN；不许因为"大概没问题"给 PASS；不要提出规则之外的判定。"""


def model_grade(provider, *, request_title: str, expected_text: str, frame: Frame) -> CheckResult:
    user = f"点检项：{request_title}\n预期结果：{expected_text}\n当前可见文字：{' / '.join(frame.visible_texts()[:50])}"
    try:
        raw = provider.chat(system=MODEL_SYSTEM, user_text=user,
                            image_path=None if not frame.screenshot else frame.screenshot)
    except Exception as exc:  # noqa: BLE001 - 模型判不了就是留人工，不能冒红
        return CheckResult("模型判定", expected_text, f"调用失败：{exc}", UNCERTAIN, HUMAN, "模型通道不可用")
    try:
        payload = json.loads(re.search(r"\{.*\}", raw or "", re.S).group(0))
    except (AttributeError, TypeError, json.JSONDecodeError):
        return CheckResult("模型判定", expected_text, f"响应不可解析：{(raw or '')[:80]}", UNCERTAIN, HUMAN, "模型没有按格式回答")
    status = str(payload.get("status", "")).strip().upper()
    reason = str(payload.get("reason", "")).strip()
    if status not in {PASS, FAIL_PRODUCT, UNCERTAIN}:
        status = UNCERTAIN
    return CheckResult("模型判定", expected_text, reason or status, status, MODEL, reason or "判定由模型给出，不计入通过率")
