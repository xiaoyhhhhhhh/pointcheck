"""点检表输入：CSV 进，Case 出。表头支持中文别名，未知列忽略。

断言是"侧车"而非 TestCase 的扩展字段——上游 TestCase 无 extra 保留能力，
把断言写进模型会在重载时被静默丢弃，因此断言只存在于本表与本报告里。
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

ASSERTION_KINDS = (
    "exists", "absent", "text_contains", "text_equals",
    "state_checked", "state_unchecked", "is_enabled", "is_disabled",
    "count_min", "is_navigated", "none",
)

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "case_id": ("编号", "用例编号", "case_id", "id"),
    "module": ("模块", "所属模块", "module"),
    "title": ("检查项", "点检项", "用例标题", "title"),
    "procedure": ("操作步骤", "步骤", "操作", "procedure", "steps"),
    "expected": ("预期结果", "预期", "expected"),
    "assert_type": ("断言类型", "判定方式", "assert_type"),
    "target": ("断言目标", "定位", "target"),
    "expected_value": ("期望值", "期望", "expected_value"),
    "is_core": ("核心", "是否核心", "is_core", "priority"),
    "note": ("备注", "说明", "note"),
}

SPLIT_CHARS = ("\n", ";", "；", "。")
CANONICAL_HEADER = ("编号", "模块", "检查项", "操作步骤", "预期结果", "断言类型", "断言目标", "期望值", "核心", "备注")


@dataclass(frozen=True)
class Assertion:
    kind: str
    target: str = ""
    expected: str = ""

    def describe(self) -> str:
        if not self.target:
            return self.kind
        return f"{self.kind}({self.target}{'=' + self.expected if self.expected else ''})"


@dataclass
class Case:
    case_id: str
    title: str
    module: str = ""
    procedure: list[str] = field(default_factory=list)
    expected: str = ""
    assertions: list[Assertion] = field(default_factory=list)
    is_core: bool = False
    note: str = ""
    row_no: int = 0

    @property
    def has_deterministic_assertion(self) -> bool:
        return any(item.kind != "none" for item in self.assertions)


def _split_list(raw: str) -> list[str]:
    pieces = [raw]
    for marker in SPLIT_CHARS:
        pieces = [part for piece in pieces for part in piece.split(marker)]
    return [part.strip() for part in pieces if part.strip()]


def resolve_header(header: list[str]) -> dict[str, int]:
    index: dict[str, int] = {}
    normalized = [name.strip().lower() for name in header]
    for field_name, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias.lower() in normalized:
                index[field_name] = normalized.index(alias.lower())
                break
    return index


def load_cases(path: Path) -> tuple[list[Case], list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        return [], ["空文件"]
    index = resolve_header(rows[0])
    warnings: list[str] = []
    if "expected" not in index:
        warnings.append("未找到“预期结果”列，可校验性分析将无输入")
    if "title" not in index:
        warnings.append("未找到“检查项”列，改用行号作为标题")

    cases: list[Case] = []
    for offset, row in enumerate(rows[1:], start=2):
        def cell(name: str) -> str:
            position = index.get(name)
            if position is None or position >= len(row):
                return ""
            return row[position].strip()

        kind = (cell("assert_type") or "none").strip().lower()
        if kind not in ASSERTION_KINDS:
            warnings.append(f"第 {offset} 行断言类型无法识别：{kind}（按 none 处理）")
            kind = "none"
        assertions = [Assertion(kind=kind, target=cell("target"), expected=cell("expected_value"))] if kind != "none" else []
        case_id = cell("case_id") or f"R{offset:03d}"
        cases.append(Case(
            case_id=case_id,
            title=cell("title") or f"第 {offset} 行",
            module=cell("module"),
            procedure=_split_list(cell("procedure")),
            expected=cell("expected"),
            assertions=assertions,
            is_core=cell("is_core") in {"是", "Y", "y", "true", "核心", "★", "1"},
            note=cell("note"),
            row_no=offset,
        ))
    return cases, warnings


def dump_template(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sample = [
        ["001", "首页", "首页能看到“扫一扫”入口", "启动App;进入首页", "首页存在“扫一扫”按钮",
         "exists", "扫一扫", "", "是", "示例行，可删"],
        ["002", "登录", "登录后回到首页且用户名正确", "输入账号密码;点击登录", "顶部显示当前登录用户名",
         "is_navigated", "首页", "", "是", "示例行，可删"],
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CANONICAL_HEADER)
        writer.writerows(sample)
