"""最小 UI 观测模型：只覆盖判定需要的字段，与上游 TreeNodeSnapshot 同名以便日后替换。"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


@dataclass(frozen=True)
class UiNode:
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
    focused: bool = False
    selected: bool = False
    scrollable: bool = False

    @property
    def short_id(self) -> str:
        return self.resource_id.rsplit("/", 1)[-1] if self.resource_id else ""

    @property
    def searchable_text(self) -> str:
        return "\n".join(part for part in (self.text, self.content_desc) if part)

    @property
    def area(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0]) * max(0, self.bounds[3] - self.bounds[1])


@dataclass
class Frame:
    """一帧页面观测：uiautomator 树 + 可选截图名。"""
    label: str
    nodes: list[UiNode] = field(default_factory=list)
    screenshot: str = ""

    def texts(self) -> list[str]:
        return [node.text for node in self.nodes if node.text.strip()]


def parse_bounds(raw: str | None) -> tuple[int, int, int, int]:
    match = BOUNDS_RE.search(raw or "")
    if not match:
        return (0, 0, 0, 0)
    return tuple(int(item) for item in match.groups())  # type: ignore[return-value]


def parse_uiautomator(xml_text: str) -> list[UiNode]:
    root = ET.fromstring(xml_text)
    nodes: list[UiNode] = []
    for element in root.iter():
        resource_id = element.get("resource-id", "")
        if not resource_id and element is root:
            continue
        nodes.append(UiNode(
            text=element.get("text", ""),
            content_desc=element.get("content-desc", ""),
            resource_id=resource_id,
            clazz=element.get("class", ""),
            package=element.get("package", ""),
            bounds=parse_bounds(element.get("bounds")),
            clickable=_flag(element.get("clickable")),
            checkable=_flag(element.get("checkable")),
            checked=_flag(element.get("checked")),
            enabled=_flag(element.get("enabled")),
            focused=_flag(element.get("focused")),
            selected=_flag(element.get("selected")),
            scrollable=_flag(element.get("scrollable")),
        ))
    return nodes


def _frame_from_json(label: str, payload: object) -> Frame:
    data = payload if isinstance(payload, dict) else {}
    raw_nodes = data.get("nodes") or data.get("tree") or []
    nodes = [UiNode(**{key: value for key, value in item.items() if key in UiNode.__dataclass_fields__})
             for item in raw_nodes if isinstance(item, dict)]
    return Frame(label=label, nodes=nodes, screenshot=str(data.get("screenshot", "")))


def load_observation(path: Path) -> list[Frame]:
    """读取观测：目录按文件名顺序收 *.xml / *.json，单文件读一帧。"""
    if path.is_dir():
        candidates = sorted(p for p in path.iterdir() if p.suffix.lower() in {".xml", ".json"})
    elif path.is_file():
        candidates = [path]
    else:
        raise FileNotFoundError(f"观测路径不存在: {path}")
    frames: list[Frame] = []
    for item in candidates:
        text = item.read_text(encoding="utf-8", errors="replace")
        if item.suffix.lower() == ".json":
            frames.append(_frame_from_json(item.stem, json.loads(text)))
        else:
            frames.append(Frame(label=item.stem, nodes=parse_uiautomator(text)))
    return frames
