"""设备层：真机 adb 与假设备共用同一个接口。

假设备不是凑数——它是"没有手机也能验执行链"的唯一办法（见 PLAN.md 的验证边界）。
AdbBackend 这段在没有真机的机器上写完即未验证，报告里会标出来。
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ui import Frame, Node, parse_uiautomator

CAPABILITIES = ("observe", "screenshot", "tap", "type", "back", "scroll", "launch")

TEXT_SAFE = re.compile(r"[^A-Za-z0-9_.@:\-\u4e00-\u9fff]")


class DeviceError(RuntimeError):
    pass


class Backend(Protocol):
    package: str

    def capabilities(self) -> tuple[str, ...]: ...
    def frame(self) -> Frame: ...
    def tap(self, x: int, y: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def back(self) -> None: ...
    def scroll(self, direction: str) -> None: ...
    def launch(self, package: str) -> None: ...
    def reset(self) -> None: ...


def _adb_prefix(adb_path: str, serial: str) -> list[str]:
    cmd = [adb_path]
    if serial:
        cmd += ["-s", serial]
    return cmd


class AdbBackend:
    def __init__(self, *, package: str, serial: str = "", adb_path: str = "adb",
                 artifact_dir: Path | None = None, timeout: float = 20.0) -> None:
        self.package = package
        self.serial = serial
        self.adb_path = adb_path
        self.artifact_dir = artifact_dir or Path(".")
        self.timeout = timeout
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self._shot_index = 0
        self._screen_size: tuple[int, int] | None = None

    def capabilities(self) -> tuple[str, ...]:
        return CAPABILITIES

    def _run(self, args: list[str], *, binary: bool = False) -> str | bytes:
        cmd = _adb_prefix(self.adb_path, self.serial) + args
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=self.timeout, check=False)
        except FileNotFoundError as exc:
            raise DeviceError(f"找不到 adb：{self.adb_path}（先装 platform-tools 或写全路径）") from exc
        except subprocess.TimeoutExpired as exc:
            raise DeviceError(f"adb 超时：{' '.join(args)}") from exc
        if done.returncode != 0:
            detail = (done.stderr or b"").decode("utf-8", "replace").strip()
            raise DeviceError(f"adb 失败({done.returncode}) {detail[:200]}")
        return done.stdout if binary else done.stdout.decode("utf-8", "replace")

    def screen_size(self) -> tuple[int, int]:
        if self._screen_size:
            return self._screen_size
        out = str(self._run(["shell", "wm", "size"]))
        match = re.search(r"(\d+)x(\d+)", out)
        if not match:
            raise DeviceError(f"读不到屏幕尺寸：{out[:120]}")
        self._screen_size = (int(match.group(1)), int(match.group(2)))
        return self._screen_size

    def current_activity(self) -> str:
        out = str(self._run(["shell", "dumpsys", "window", "windows"]))
        for pattern in (r"mCurrentFocus=Window\{\S+\s+(\S+/\S+)}", r"mFocusedApp=.*?\{[^ ]*\s+(\S+/\S+)}"):
            match = re.search(pattern, out)
            if match:
                return match.group(1)
        return ""

    def frame(self) -> Frame:
        raw = str(self._run(["exec-out", "uiautomator", "dump", "/dev/tty"]))
        start, end = raw.find("<hierarchy"), raw.rfind(">") + 1
        if start < 0 or end <= start:
            raise DeviceError("uiautomator dump 没有返回 XML（可能界面还在动画中或该 App 禁止抓取）")
        xml_text = raw[start:end]
        width, height = self.screen_size()
        return Frame(
            label=f"screen-{int(time.time()*1000)%100000}",
            activity=self.current_activity(),
            nodes=parse_uiautomator(xml_text),
            screenshot=self.screenshot(xml_len=len(xml_text)),
        )

    def screenshot(self, *, xml_len: int = 0) -> str:
        self._shot_index += 1
        name = f"shot-{self._shot_index:03d}.png"
        path = self.artifact_dir / name
        data = self._run(["exec-out", "screencap", "-p"], binary=True)
        assert isinstance(data, bytes)
        if not data.startswith(b"\x89PNG"):
            raise DeviceError("screencap 返回的不是 PNG")
        path.write_bytes(data)
        return name

    def tap(self, x: int, y: int) -> None:
        self._run(["shell", "input", "tap", str(int(x)), str(int(y))])

    def type_text(self, text: str) -> None:
        safe = TEXT_SAFE.sub("", text or "")
        if safe != text:
            raise DeviceError(f"输入内容含 adb 无法安全表达的字符，已拒绝：{text[:40]!r}")
        self._run(["shell", "input", "text", safe.replace(" ", "%s") or ""])

    def back(self) -> None:
        self._run(["shell", "input", "keyevent", "4"])

    def scroll(self, direction: str) -> None:
        width, height = self.screen_size()
        cx, cy = width // 2, height // 2
        dy = -height // 3 if direction == "down" else height // 3
        self._run(["shell", "input", "swipe", str(cx), str(cy), str(cx), str(max(1, cy + dy)), "400"])

    def launch(self, package: str) -> None:
        self._run(["shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"])

    def reset(self) -> None:
        self._run(["shell", "am", "force-stop", self.package])


@dataclass
class FakeScreen:
    name: str
    activity: str
    nodes: list[Node]
    edges: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.edges is None:
            self.edges = {}


class FakeBackend:
    """从 fixture JSON 构造的假 App：点某个文字就跳到指定屏幕。"""

    def __init__(self, *, package: str, fixture: Path | dict, artifact_dir: Path | None = None) -> None:
        payload = fixture if isinstance(fixture, dict) else json.loads(Path(fixture).read_text(encoding="utf-8"))
        self.package = package or str(payload.get("package", "com.fake.app"))
        self.artifact_dir = artifact_dir or Path(".")
        self.start = str(payload["start"])
        self.current = self.start
        self.history: list[str] = []
        self.actions: list[str] = []
        self.screens: dict[str, FakeScreen] = {}
        for name, item in payload["screens"].items():
            nodes = [Node(**{k: v for k, v in node.items() if k in Node.__dataclass_fields__})
                     for node in item.get("nodes", [])]
            self.screens[name] = FakeScreen(name=name, activity=str(item.get("activity", "")),
                                            nodes=nodes, edges=dict(item.get("edges", {})))
        if self.start not in self.screens:
            raise DeviceError(f"fixture 的 start={self.start} 不在 screens 里")
        self._index = 0

    def capabilities(self) -> tuple[str, ...]:
        return CAPABILITIES

    def screen(self) -> FakeScreen:
        return self.screens[self.current]

    def frame(self) -> Frame:
        item = self.screen()
        self._index += 1
        return Frame(label=self.current, activity=item.activity, nodes=list(item.nodes),
                     screenshot=f"fake-{self._index:03d}.png")

    def tap(self, x: int, y: int) -> None:
        self.actions.append(f"tap:{x},{y}")
        target = self._screen_of_point((x, y))
        if target:
            self.history.append(self.current)
            self.current = target

    def _screen_of_point(self, point: tuple[int, int]) -> str:
        item = self.screen()
        for node in item.nodes:
            if not node.clickable:
                continue
            left, top, right, bottom = node.bounds
            if left <= point[0] <= right and top <= point[1] <= bottom:
                return item.edges.get(node.text or node.content_desc, "")
        return ""

    def type_text(self, text: str) -> None:
        self.actions.append(f"type:{text}")

    def back(self) -> None:
        self.actions.append("back")
        if self.history:
            self.current = self.history.pop()

    def scroll(self, direction: str) -> None:
        self.actions.append(f"scroll:{direction}")

    def launch(self, package: str) -> None:
        self.actions.append(f"launch:{package}")
        self.history = []
        self.current = self.start

    def reset(self) -> None:
        self.actions.append("reset")
        self.history = []
        self.current = self.start
