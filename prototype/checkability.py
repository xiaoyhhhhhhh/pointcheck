"""预期结果可校验性分析：静态读一行"预期结果"文字，判断能否确定性判定、需要什么证据。

这是 M1 的核心产出——比率要拿真实点检表跑，样例只能验证分类器本身。
分类为启发式规则，结论应视为"待人工复核的初稿"，不是裁定。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from case_table import Case

VERIFIABLE = "VERIFIABLE"
DERIVABLE = "DERIVABLE"
UNVERIFIABLE = "UNVERIFIABLE"

UI_VERBS = ("存在", "显示", "出现", "展示", "可见", "不显示", "不出现", "消失", "隐藏",
            "可点击", "置灰", "不可点击", "禁用", "勾选", "选中", "未选中", "跳转", "进入",
            "返回", "提示", "文案为", "标题为", "内容为", "弹窗", "toast", "Toast")
SUBJECTIVE = ("正常", "正确", "合理", "流畅", "清晰", "无异常", "友好", "美观", "一致",
              "准确", "完整", "及时", "符合预期", "无误")
PERFORMANCE = ("耗时", "响应时间", "秒内", "卡顿", "帧率", "内存", "CPU", "流量", "电量", "并发")
CRASH = ("崩溃", "闪退", "卡死", "无响应", "ANR", "报错", "白屏")
BACKEND = ("接口", "数据库", "后台", "服务器", "落库", "下发", "对账", "报表", "统计", "日志")
VISUAL = ("颜色", "字体", "字号", "布局", "对齐", "间距", "图标清", "图片清", "动画", "排版")
MULTI_DEVICE = ("两台", "多端", "另一台", "推送", "短信", "验证码", "来电")

QUOTE_RE = re.compile(r"[“\"'『「《]([^”\"'』」》]{1,30})[”\"'』」》]")
TAIL_RE = re.compile(r"(?:存在|显示|展示|出现|文案为|标题为|内容为|提示|跳转至|跳转到|进入|返回)\s*[：:为]?\s*([^\s，,。；;]{1,20})")


@dataclass(frozen=True)
class Assessment:
    classification: str
    evidence: str
    reason: str
    target_guess: str = ""
    suggestion: str = ""


def _first_match(text: str, words: tuple[str, ...]) -> str:
    return next((word for word in words if word in text), "")


def extract_target(text: str) -> str:
    quoted = QUOTE_RE.search(text)
    if quoted:
        return quoted.group(1).strip()
    tail = TAIL_RE.search(text)
    if tail:
        return tail.group(1).strip()
    return ""


def assess(expected: str) -> Assessment:
    """只看"预期结果"这一列的文字本身，不参考断言列——否则比率是自己喂出来的，无意义。"""
    text = (expected or "").strip()
    if not text:
        return Assessment(UNVERIFIABLE, "none", "预期结果为空，无从判定", "", "填写可观察的预期，或删除该行")

    hit = _first_match(text, PERFORMANCE)
    if hit:
        return Assessment(UNVERIFIABLE, "timing", f"含性能量词“{hit}”，UI 树无法判定",
                          "", "改为可观察的功能性预期，或单独走性能采集")
    hit = _first_match(text, MULTI_DEVICE)
    if hit:
        return Assessment(UNVERIFIABLE, "external", f"涉及外部通道“{hit}”，超出单机 UI 观测",
                          "", "拆成设备内可观察的部分（如收到后列表出现记录）")
    hit = _first_match(text, BACKEND)
    if hit:
        return Assessment(UNVERIFIABLE, "backend_data", f"结论落在后端数据“{hit}”，页面无法自证",
                          "", "改为查询后端，或换成页面可见指标")

    hit = _first_match(text, CRASH)
    if hit:
        return Assessment(DERIVABLE, "runtime_log", f"“{hit}”可用进程存活与日志判定，但要另写断言",
                          extract_target(text), "改为 absent(异常弹窗) + 进程存活检查")
    hit = _first_match(text, VISUAL)
    if hit:
        return Assessment(DERIVABLE, "screenshot", f"“{hit}”属视觉呈现，只能靠截图人工复核或图像比对",
                          extract_target(text), "保留为截图项，或改写为结构可判定的等价描述")

    hit = _first_match(text, UI_VERBS)
    target = extract_target(text)
    quoted = QUOTE_RE.search(text)
    subjective = _first_match(text, SUBJECTIVE)
    if hit and quoted:
        return Assessment(VERIFIABLE, "ui_tree", f"可由结构树判定（命中“{hit}”，引号内是明确文案“{quoted.group(1)}”）",
                          quoted.group(1).strip(), "建议把该目标固化到“断言目标”列")
    if subjective and not quoted:
        return Assessment(UNVERIFIABLE, "human", f"“{subjective}”是主观描述，没有可判定的对象",
                          "", "写明具体页面元素与期望状态")
    if hit and target:
        return Assessment(DERIVABLE, "ui_tree", f"是页面可观察事实（命中“{hit}”），但目标词“{target}”是推测出来的",
                          target, "确认目标词是要匹配的文案还是 resource-id，写入断言列")
    if hit:
        return Assessment(DERIVABLE, "ui_tree", f"是页面可观察事实（命中“{hit}”），但目标词提取不出来",
                          "", "在“断言目标”列补上要匹配的文字或 resource-id")
    return Assessment(DERIVABLE, "ui_tree", "句式未命中任何已知可观察动词，需人工确认",
                      target, "补齐断言类型与目标后即可确定性判定")


@dataclass
class CheckabilitySummary:
    counts: dict[str, int]
    items: list[tuple[str, Assessment]]
    total: int
    asserted: int = 0

    @property
    def verifiable_ratio(self) -> float:
        return self.counts[VERIFIABLE] / self.total if self.total else 0.0

    @property
    def actionable_ratio(self) -> float:
        return (self.counts[VERIFIABLE] + self.counts[DERIVABLE]) / self.total if self.total else 0.0

    def to_payload(self) -> dict:
        return {
            "total": self.total,
            "counts": self.counts,
            "verifiable_ratio": round(self.verifiable_ratio, 4),
            "actionable_ratio": round(self.actionable_ratio, 4),
            "asserted_in_table": self.asserted,
            "note": "分类只读“预期结果”文字，断言列不参与分类，仅作对照",
            "items": [
                {"case_id": case_id, "classification": item.classification,
                 "evidence": item.evidence, "reason": item.reason,
                 "target_guess": item.target_guess, "suggestion": item.suggestion}
                for case_id, item in self.items
            ],
        }


def analyze(cases: list[Case]) -> CheckabilitySummary:
    counts = {VERIFIABLE: 0, DERIVABLE: 0, UNVERIFIABLE: 0}
    items: list[tuple[str, Assessment]] = []
    asserted = 0
    for case in cases:
        assessment = assess(case.expected)
        counts[assessment.classification] += 1
        asserted += 1 if case.has_deterministic_assertion else 0
        items.append((case.case_id, assessment))
    return CheckabilitySummary(counts=counts, items=items, total=len(cases), asserted=asserted)
