"""界面树：解析、定位、候选计数。

定位只认语义（可见文字 / content-desc / resource-id），不接受坐标——
模型不许输出坐标，坐标永远由这一屏的实际 bounds 现算。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


def parse_bounds(raw: str | None) -> tuple[int, int, int, int]:
    match = BOUNDS_RE.search(raw or "")
    if not match:
        return (0, 0, 0, 0)
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), int(match.group(4))


@dataclass(frozen=True)
class Node:
    text: str = ""
    content_desc: str = ""
    resource_id: str = ""
    clazz: str = ""
    package: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    clickable: bool = False
    checkable: bool = False
    checked: bool = False
    enabled: bool = True
    scrollable: bool = False

    @property
    def short_id(self) -> str:
        return self.resource_id.rsplit("/", 1)[-1] if self.resource_id else ""

    @property
    def area(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0]) * max(0, self.bounds[3] - self.bounds[1])

    @property
    def on_screen(self) -> bool:
        return self.bounds[2] > 0 and self.bounds[3] > 0 and self.area > 0

    def center(self) -> tuple[int, int]:
        return (self.bounds[0] + self.bounds[2]) // 2, (self.bounds[1] + self.bounds[3]) // 2

    def describe(self) -> str:
        parts = [self.clazz.rsplit(".", 1)[-1] or "node"]
        if self.text:
            parts.append(f'text="{self.text}"')
        if self.content_desc:
            parts.append(f'desc="{self.content_desc}"')
        if self.short_id:
            parts.append(f"id={self.short_id}")
        parts.append(f"clickable={str(self.clickable).lower()}")
        parts.append(f"enabled={str(self.enabled).lower()}")
        return " ".join(parts)


@dataclass
class Frame:
    """一屏观测。visible_texts 是给模型看的压缩视图。"""
    label: str
    activity: str = ""
    nodes: list[Node] = field(default_factory=list)
    screenshot: str = ""

    def visible_texts(self) -> list[str]:
        out: list[str] = []
        for node in self.nodes:
            for value in (node.text, node.content_desc):
                value = value.strip()
                if value and value not in out:
                    out.append(value)
        return out

    def signature(self) -> str:
        return "|".join(self.visible_texts())

    def clickable_summary(self, limit: int = 40) -> list[str]:
        rows = [node.describe() for node in self.nodes if node.clickable and node.on_screen]
        return rows[:limit]


def parse_uiautomator(xml_text: str) -> list[Node]:
    root = ET.fromstring(xml_text)
    nodes: list[Node] = []
    for element in root.iter("node"):
        nodes.append(Node(
            text=element.get("text", ""),
            content_desc=element.get("content-desc", ""),
            resource_id=element.get("resource-id", ""),
            clazz=element.get("class", ""),
            package=element.get("package", ""),
            bounds=parse_bounds(element.get("bounds")),
            clickable=_flag(element.get("clickable")),
            checkable=_flag(element.get("checkable")),
            checked=_flag(element.get("checked")),
            enabled=_flag(element.get("enabled")),
            scrollable=_flag(element.get("scrollable")),
        ))
    return nodes


@dataclass
class Candidate:
    index: int
    node: Node
    matched_by: str


def ground(frame: Frame, target: str, only_clickable: bool = True) -> list[Candidate]:
    """按语义找控件，返回全部候选（数量就是稳定性事实，多候选不能随便点第一个）。"""
    needle = (target or "").strip()
    if not needle:
        return []
    lowered = needle.lower()
    hits: list[Candidate] = []
    for position, node in enumerate(frame.nodes):
        if only_clickable and (not node.clickable or not node.on_screen):
            continue
        if lowered.startswith("id/"):
            if lowered[3:] and lowered[3:] in node.resource_id.lower():
                hits.append(Candidate(position, node, "resource-id"))
        elif lowered.startswith("desc/"):
            if lowered[5:] and lowered[5:] in node.content_desc.lower():
                hits.append(Candidate(position, node, "content-desc"))
        elif needle in node.text:
            hits.append(Candidate(position, node, "text"))
        elif needle in node.content_desc:
            hits.append(Candidate(position, node, "content-desc"))
    return hits


def any_node(frame: Frame, target: str) -> list[Candidate]:
    return ground(frame, target, only_clickable=False)


def pick(hits: list[Candidate]) -> Candidate | None:
    """候选不唯一时不猜：交给上层报 ERROR_AUTOMATION 让模型带屏幕信息重规划。"""
    if len(hits) == 1:
        return hits[0]
    if not hits:
        return None
    visible_enabled = [item for item in hits if item.node.enabled]
    if len(visible_enabled) == 1:
        return visible_enabled[0]
    return None
