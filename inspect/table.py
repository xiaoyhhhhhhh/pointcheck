"""点检表读取：CSV 进，Request 出。

一行 = 一个点检项。列名走别名表，人手写的表叫法不统一也能读；
真正缺列（没有"预期结果"）会在警告里说明，而不是悄悄当成空判定。
"目标页"只用来决定执行顺序和能不能复用上一次的屏，不参与判定。
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path

from check import Assertion
from model import Request

COLUMN_ALIASES = {
    "case_id": ("编号", "用例编号", "case_id", "id"),
    "module": ("模块", "所属模块", "module"),
    "title": ("点检项", "检查项", "用例标题", "title"),
    "procedure": ("操作步骤", "步骤", "操作", "procedure", "steps"),
    "expected": ("预期结果", "预期", "expected"),
    "assert_type": ("断言类型", "判定方式", "assert_type"),
    "target": ("断言目标", "定位", "target"),
    "expected_value": ("期望值", "期望", "expected_value"),
    "hint": ("提示", "位置提示", "备注", "hint", "note"),
    "page": ("目标页", "所在页", "页面", "page"),
}

CANONICAL_HEADER = ("编号", "模块", "目标页", "点检项", "操作步骤", "预期结果", "断言类型", "断言目标", "期望值", "提示")


def fingerprint(row: dict[str, str]) -> str:
    raw = json_dumpable(row)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def json_dumpable(row: dict[str, str]) -> str:
    import json
    return json.dumps({key: (row.get(key) or "").strip() for key in ("case_id", "title", "expected")},
                      ensure_ascii=False, sort_keys=True)


def load_requests(path: Path, *, target_package: str = "") -> tuple[list[Request], list[str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.reader(handle) if any(cell.strip() for cell in row)]
    if not rows:
        return [], ["表是空的"]

    header = [name.strip().lower() for name in rows[0]]
    index: dict[str, int] = {}
    for field_name, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias.lower() in header:
                index[field_name] = header.index(alias.lower())
                break

    warnings: list[str] = []
    if "expected" not in index:
        warnings.append("表里没有“预期结果”列：这些行只能靠模型判或留人工，报告不会出现本地判定的绿")
    if "title" not in index:
        warnings.append("表里没有“点检项”列：用行号当标题")

    requests: list[Request] = []
    for offset, row in enumerate(rows[1:], start=2):
        def cell(name: str) -> str:
            position = index.get(name)
            if position is None or position >= len(row):
                return ""
            return row[position].strip()

        values = {name: cell(name) for name in COLUMN_ALIASES}
        kind = (cell("assert_type") or "").strip().lower()
        sidecar = None
        if kind:
            from check import ASSERTION_KINDS
            if kind not in ASSERTION_KINDS:
                warnings.append(f"第 {offset} 行断言类型不认识：{kind}（该行改为提取或模型判）")
            else:
                sidecar = Assertion(kind=kind, target=cell("target"), expected=cell("expected_value"))
        requests.append(Request(
            request_id=cell("case_id") or f"R{offset:03d}",
            title=cell("title") or f"第 {offset} 行",
            expected_text=cell("expected"),
            procedure_text=cell("procedure"),
            target_package=target_package,
            hints=[value for value in (cell("module"), cell("hint")) if value],
            row_no=offset,
            origin_fingerprint=fingerprint(values),
            # 分组键：优先用显式的"目标页"，没写就退回"模块"。猜错的代价只是多跑一次复位，不影响判定。
            page=cell("page") or cell("module"),
        ))
        requests[-1].sidecar = sidecar  # type: ignore[attr-defined]
    return requests, warnings


def write_template(path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    rows = [
        ["001", "首页", "首页", "首页能看到“扫一扫”入口", "启动App;进入首页", "首页显示“扫一扫”", "", "", "", "示例行，可删"],
        ["002", "设置", "设置", "推送开关默认打开", "我的 > 设置", "推送开关处于打开状态", "", "", "", ""],
        ["003", "设置", "设置", "列表项数量", "我的 > 设置", "设置页至少 5 条", "", "", "", ""],
        ["004", "首页", "首页", "图标显示正常", "启动App", "图标清晰无错位，显示正常", "", "", "", "主观行：预期只能模型判"],
    ]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CANONICAL_HEADER)
        writer.writerows(rows)
