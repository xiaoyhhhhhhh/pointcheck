"""规划：把一行点检项变成受限步骤表，并做结构/能力/安全三层校验。

模型只许回答"怎么走到那一屏"，不许回答"到了算不算通过"——后者的预期值必须来自表原文。
坐标在这里一律拒绝，坐标只能由 ui 层用当帧 bounds 现算（交接文档 67106398-readable.md:213 的 fresh grounding）。
"""
from __future__ import annotations

import json
import re
from typing import Any

from model import ACTIONS, MUTATING_ACTIONS, Plan, SCROLL_DIRECTIONS, Step
from ui import Frame

MAX_STEPS = 12
FORBIDDEN_KEYS = {"x", "y", "coordinate", "coordinates", "bounds", "shell", "command", "script", "assertion", "assertions", "expected", "verdict"}

SYSTEM_PROMPT = """你在为一个 Android 点检工具规划"怎么走到目标页面"。
只能输出一个 JSON 对象，不要解释、不要 markdown 代码块以外的文字。
允许的字段：
{
  "steps": [{"id":"s1","action":"tap|type|back|scroll|wait|launch","find":"界面上看到的文字","text":"要输入的内容","direction":"up|down","seconds":1,"description":"这步在做什么"}],
  "page_signature": ["到达目标页后界面上必然出现的1-3个文字特征"]
}
硬性规则：
1. 不许出现坐标、像素、bounds，也不许出现 assert/expected/command/shell 这些字段。
2. find 的值必须是你在"当前屏幕可见文字"里真实看到的文字，或者是它的完整子串；看不到就不要写这一步。
3. 步骤不超过 12 步；如果目标页就是当前这一屏，steps 给空数组。不确定就在末尾少写几步，不要编造。
4. 只规划导航，判定由本地代码用表里的预期结果做，你不要写任何判定。
5. 遇到可能是弹窗的屏幕，可以先用一步 tap 关掉它，find 用弹窗上的文字（如"取消"、"以后再说"、"我知道了"）。"""


class PlanError(RuntimeError):
    pass


def extract_json(text: str) -> dict[str, Any]:
    if not text or not text.strip():
        raise PlanError("模型没有返回内容")
    candidates = [text.strip()]
    candidates += re.findall(r"```(?:json)?\s*(.+?)\s*```", text, re.S)
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        candidates.append(match.group(0))
    for item in candidates:
        try:
            payload = json.loads(item)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    raise PlanError(f"模型返回的内容里没有合法 JSON 对象：{text[:160]!r}")


def _scan_forbidden(payload: Any, path: str = "$") -> str:
    if isinstance(payload, dict):
        for key, value in payload.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                return f"{path}.{key}"
            found = _scan_forbidden(value, f"{path}.{key}")
            if found:
                return found
    elif isinstance(payload, list):
        for position, value in enumerate(payload):
            found = _scan_forbidden(value, f"{path}[{position}]")
            if found:
                return found
    return ""


def parse_plan(payload: dict[str, Any], *, request_id: str, target_package: str,
               capabilities: tuple[str, ...]) -> Plan:
    forbidden = _scan_forbidden(payload)
    if forbidden:
        raise PlanError(f"计划里出现了不允许的字段：{forbidden}")

    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list):
        raise PlanError("steps 必须是数组（目标就在当前屏时可以给空数组）")
    if len(raw_steps) > MAX_STEPS:
        raise PlanError(f"steps 超过 {MAX_STEPS} 步")

    steps: list[Step] = []
    seen: set[str] = set()
    for position, item in enumerate(raw_steps, start=1):
        if not isinstance(item, dict):
            raise PlanError(f"steps[{position - 1}] 不是对象")
        action = str(item.get("action", "")).strip().lower()
        if action not in ACTIONS:
            raise PlanError(f"steps[{position - 1}] 的 action 不在白名单里：{action!r}")
        if action not in capabilities and action != "wait":
            raise PlanError(f"当前设备不支持动作 {action}")
        step_id = str(item.get("id") or f"s{position}").strip()
        if step_id in seen:
            raise PlanError(f"step id 重复：{step_id}")
        seen.add(step_id)
        find = str(item.get("find", "")).strip()
        text = str(item.get("text", ""))
        direction = str(item.get("direction", "")).strip().lower()
        if action in {"tap", "launch"} and not find:
            raise PlanError(f"{action} 缺少 find")
        if action in MUTATING_ACTIONS and not text.strip():
            raise PlanError("type 缺少要输入的 text")
        if action == "scroll" and direction not in SCROLL_DIRECTIONS:
            raise PlanError(f"scroll 的 direction 只能是 {'/'.join(SCROLL_DIRECTIONS)}")
        if action == "launch" and target_package and find and find != target_package:
            raise PlanError(f"launch 只允许打开目标包 {target_package}，收到 {find}")
        try:
            seconds = float(item.get("seconds", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise PlanError("seconds 必须是数字") from exc
        if seconds > 10:
            raise PlanError("单步 wait 不能超过 10 秒")
        steps.append(Step(step_id=step_id, action=action, find=find, text=text, direction=direction,
                          seconds=min(seconds, 10.0), description=str(item.get("description", "")).strip()))

    signature = payload.get("page_signature")
    if signature is None:
        signature = []
    if not isinstance(signature, list) or not all(isinstance(value, str) for value in signature):
        raise PlanError("page_signature 必须是字符串数组")
    if len(signature) > 3:
        raise PlanError("page_signature 最多 3 条特征")
    return Plan(request_id=request_id, target_package=target_package, steps=steps,
                page_signature=[value.strip() for value in signature if value.strip()], raw=payload)


def plan_prompt(request_title: str, request_expected: str, frame: Frame, *,
                target_package: str, hints: list[str], carry_from: str = "") -> str:
    lines = [
        f"目标应用包名：{target_package or '未知'}",
        f"当前界面 activity：{frame.activity or '未知'}",
        f"点检项：{request_title}",
        f"表里写的预期结果（只用来判断你到对了页面，不要复述它当断言）：{request_expected or '（空）'}",
    ]
    if carry_from:
        lines.append(f"接续说明：上一项点检（{carry_from}）结束时就在这一屏，没有复位过；"
                     "如果本项的目标页就是当前这一屏，steps 直接给空数组。")
    if hints:
        lines.append("补充提示：" + "；".join(hints))
    lines.append("当前屏幕可见文字：" + " / ".join(frame.visible_texts()[:60]))
    lines.append("当前屏幕可点控件：")
    lines += [f"  - {item}" for item in frame.clickable_summary()]
    lines.append("请输出从这里走到该点检项所在页面的步骤 JSON。")
    return "\n".join(lines)


def repair_prompt(frame: Frame, *, executed: list[str], failed_step: Step, why: str,
                  candidates: list[str], remaining: list[str]) -> str:
    lines = [
        "你给的步骤在真机执行时卡住了，只改剩下的部分。",
        f"已经成功执行的步骤：{' -> '.join(executed) or '（无）'}",
        f"卡住的步骤：{failed_step.label()}，原因：{why}",
        f"该目标当前匹配到的控件：{' ; '.join(candidates[:6]) or '（一个都没有）'}",
        f"你原来写的后续步骤：{' -> '.join(remaining) or '（无）'}",
        f"当前界面 activity：{frame.activity or '未知'}",
        "当前屏幕可见文字：" + " / ".join(frame.visible_texts()[:60]),
        "当前屏幕可点控件：",
    ]
    lines += [f"  - {item}" for item in frame.clickable_summary()]
    lines.append("请输出从当前这一屏继续走到目标页的**全部剩余**步骤 JSON："
                 "上面已执行成功的步骤不要重复，原来还没执行的后续步骤如果仍需要就一并写进来。")
    return "\n".join(lines)


def build_plan(text: str, **kwargs) -> Plan:
    return parse_plan(extract_json(text), **kwargs)
