"""执行循环：现场规划 -> 本地走位 -> 中途带屏修正 -> 本地判定。

三条硬规则写死在这里：
1. 走不通只改剩余步骤，绝不从头重跑（屏幕已经在那儿了）。
2. 只有走位失败(ERROR_AUTOMATION)才叫模型改步骤；判定失败(FAIL_PRODUCT)是结论，直接进报告。
3. 候选不唯一就不点，报出去——宁可黄，不能绿错。
4. 目标页相同的行挨着跑，后一行直接接着前一屏判定；接续跑不通就复位重跑一次，
   白花的调用次数写进报告，不复用是默认损失，误判不是。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import check as check_mod
import plan as plan_mod
from backend import Backend, DeviceError
from model import (BLOCKED_ENVIRONMENT, ERROR_AUTOMATION, FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS, UNCERTAIN,
                   CheckResult, Evidence, Plan, Request, RunResult, Step, StepRecord)
from provider import LlmError
from ui import Frame, ground, pick


@dataclass
class Options:
    max_repairs: int = 3
    max_plan_calls: int = 2
    settle_timeout: float = 6.0
    settle_interval: float = 0.4
    step_limit: int = 40
    reset_first: bool = True
    grade_with_model: bool = True
    reuse_screen: bool = True
    group_by_page: bool = True
    sleeper: Callable[[float], None] = time.sleep


# 走完导航的行的终点屏可以给下一项接着用；走不通/环境不可用的那屏不算数
REUSABLE = {PASS, FAIL_PRODUCT, UNCERTAIN}


@dataclass
class Carry:
    """上一项点检结束时停在哪一屏——复用的唯一依据。"""
    page: str = ""
    case_id: str = ""
    activity: str = ""
    signature: str = ""


def _settle(backend: Backend, opts: Options) -> Frame:
    frame = backend.frame()
    waited = 0.0
    while waited < opts.settle_timeout:
        opts.sleeper(opts.settle_interval)
        waited += opts.settle_interval
        nxt = backend.frame()
        if nxt.signature() == frame.signature():
            return nxt
        frame = nxt
    return frame


def _ask_plan(provider, request: Request, frame: Frame, backend: Backend, opts: Options,
             carry: Carry | None = None) -> Plan:
    base = plan_mod.plan_prompt(request.title, request.expected_text, frame,
                                target_package=request.target_package, hints=request.hints,
                                carry_from=(carry.case_id if carry and request.page == carry.page else ""))
    prompt = base
    last_error = ""
    for _ in range(opts.max_plan_calls):
        try:
            text = provider.chat(system=plan_mod.SYSTEM_PROMPT, user_text=prompt)
        except LlmError as exc:
            raise plan_mod.PlanError(f"模型通道不可用：{exc}") from exc
        try:
            return plan_mod.build_plan(text, request_id=request.request_id,
                                       target_package=request.target_package,
                                       capabilities=backend.capabilities())
        except plan_mod.PlanError as exc:
            last_error = str(exc)
            tail = "\n".join(base.splitlines()[-3:])
            prompt = f"上一次输出不合格：{last_error}\n只输出合法 JSON。\n{tail}"
    raise plan_mod.PlanError(f"规划失败：{last_error}")


def _ask_repair(provider, frame: Frame, executed: list[str], failed: Step, why: str,
                candidates: list[str], remaining: list[str], request: Request,
                backend: Backend, plan: Plan) -> list[Step]:
    prompt = plan_mod.repair_prompt(frame, executed=executed, failed_step=failed, why=why,
                                    candidates=candidates, remaining=remaining)
    text = provider.chat(system=plan_mod.SYSTEM_PROMPT, user_text=prompt)
    patched = plan_mod.build_plan(text, request_id=request.request_id,
                                  target_package=request.target_package,
                                  capabilities=backend.capabilities())
    if patched.page_signature:
        plan.page_signature = patched.page_signature
    return patched.steps


def _act(backend: Backend, step: Step, frame: Frame) -> tuple[bool, str, list[str]]:
    if step.action == "tap":
        candidates = ground(frame, step.find)
        chosen = pick(candidates)
        described = [item.node.describe() for item in candidates]
        if chosen is None:
            if not candidates:
                return False, f"这一屏找不到可点的“{step.find}”", described
            return False, f"“{step.find}”匹配到 {len(candidates)} 个可点控件，无法唯一定位", described
        x, y = chosen.node.center()
        backend.tap(x, y)
        return True, f"经 {chosen.matched_by} 定位，点击中心({x},{y})", [chosen.node.describe()]
    if step.action == "type":
        backend.type_text(step.text)
        return True, f"输入 {len(step.text)} 个字符", []
    if step.action == "back":
        backend.back()
        return True, "返回", []
    if step.action == "scroll":
        backend.scroll(step.direction)
        return True, f"向 {step.direction} 滚动", []
    if step.action == "launch":
        backend.launch(step.find or backend.package)
        return True, f"启动 {step.find or backend.package}", []
    if step.action == "wait":
        opts_wait = min(step.seconds, 10.0)
        time.sleep(opts_wait)
        return True, f"等待 {opts_wait} 秒", []
    return False, f"未知动作 {step.action}", []


def run_request(request: Request, backend: Backend, provider, *, opts: Options | None = None,
                carry: Carry | None = None) -> RunResult:
    opts = opts or Options()
    result = RunResult(request=request, plan=None, started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    calls_before = getattr(provider, "calls", 0)

    try:
        frame = _start(request, backend, opts, result, carry)
    except DeviceError as exc:
        result.status = BLOCKED_ENVIRONMENT
        result.reason = f"环境不可用：{exc}"
        return _finish(result, provider, calls_before)

    try:
        plan_obj = _ask_plan(provider, request, frame, backend, opts,
                             carry if result.reused_start else None)
    except plan_mod.PlanError as exc:
        result.status = ERROR_AUTOMATION
        result.reason = str(exc)
        return _retry_from_scratch(request, backend, provider, opts, result, calls_before)

    result.plan = plan_obj
    executed: list[str] = []
    pending = list(plan_obj.steps)
    while pending:
        if len(result.records) >= opts.step_limit:
            result.status = ERROR_AUTOMATION
            result.reason = f"超过单条点检项的步数上限 {opts.step_limit}"
            return _retry_from_scratch(request, backend, provider, opts, result, calls_before)
        frame = _settle(backend, opts)
        step = pending.pop(0)
        ok, why, candidates = _act(backend, step, frame)
        result.records.append(StepRecord(
            step=step, status=PASS if ok else ERROR_AUTOMATION, reason=why, frame_label=frame.label,
            candidate_count=len(candidates), candidates=candidates,
            evidence_ids=[f"{frame.label}#{step.step_id}"],
        ))
        result.evidence.append(Evidence(f"{frame.label}#{step.step_id}", "frame", frame.screenshot,
                                        step.step_id, f"{len(frame.nodes)} 个节点"))
        if ok:
            executed.append(step.label())
            continue
        if result.repairs >= opts.max_repairs:
            result.status = ERROR_AUTOMATION
            result.reason = f"修正 {opts.max_repairs} 次后仍走不通：{why}"
            # 一个候选都没有才值得复位重跑（多半是没接对屏）；多候选是页面本身的问题，重跑一样歧义
            return _retry_from_scratch(request, backend, provider, opts, result, calls_before,
                                       worth=bool(len(candidates) < 2))
        result.repairs += 1
        try:
            tail = _ask_repair(provider, frame, executed, step, why, candidates,
                               [item.label() for item in pending], request, backend, plan_obj)
        except (plan_mod.PlanError, LlmError) as exc:
            result.status = ERROR_AUTOMATION
            result.reason = f"修正请求失败：{exc}"
            return _retry_from_scratch(request, backend, provider, opts, result, calls_before, worth=False)
        pending = tail

    _judge(request, backend, provider, opts, result)
    if result.status == ERROR_AUTOMATION or _path_doubt(result):
        return _retry_from_scratch(request, backend, provider, opts, result, calls_before)
    return _finish(result, provider, calls_before)


def _path_doubt(result: RunResult) -> bool:
    """复用的那一屏其实不是目标页（页面特征对不上）：这是工具问题不是产品结论，复位重跑一次再说。"""
    return result.reused_start and result.status == UNCERTAIN and any(
        item.layer == "path" and item.status == UNCERTAIN for item in result.checks)


def _retry_from_scratch(request: Request, backend: Backend, provider, opts: Options,
                        result: RunResult, calls_before: int, *, worth: bool = True) -> RunResult:
    """复用上屏没走通时，复位重跑一次：结论只能来自"跑过"，不能来自"试错了"。"""
    _finish(result, provider, calls_before)
    if not (result.reused_start and worth):
        if result.reused_start and not worth:
            result.reuse_note = "接屏后仍走不通，但失败原因是这一屏本身歧义，复位重跑也一样，所以没再跑一次"
        return result
    fresh = run_request(request, backend, provider, opts=opts)
    fresh.llm_calls += result.llm_calls
    fresh.repairs += result.repairs
    fresh.reuse_note = (f"复用上屏未走通（{result.reason}），已复位重跑；"
                        f"那次白花 {result.llm_calls} 次调用、{len(result.records)} 步操作")
    return fresh


def _start(request: Request, backend: Backend, opts: Options, result: RunResult,
           carry: Carry | None = None) -> Frame:
    reusable = bool(opts.reuse_screen and carry and request.page and carry.page == request.page)
    if reusable:
        frame = _settle(backend, opts)
        if frame.activity != carry.activity or frame.signature() != carry.signature:
            reusable = False
            result.reuse_note = "上一项结束时的那一屏自己变了（弹窗/刷新），本项改为复位重跑"
        elif request.target_package and frame.activity and not frame.activity.startswith(request.target_package):
            raise DeviceError(f"接续屏不在目标 App（当前 {frame.activity}）")
        else:
            result.reused_start = True
            result.evidence.append(Evidence(f"{frame.label}#start", "frame", frame.screenshot, "",
                                            f"接续 {carry.case_id} 的终点屏 {frame.activity}"))
            return frame
    if opts.reset_first:
        backend.reset()
        if request.target_package:
            backend.launch(request.target_package)
    frame = _settle(backend, opts)
    if request.target_package and frame.activity and not frame.activity.startswith(request.target_package):
        raise DeviceError(f"复位后不在目标 App（当前 {frame.activity}）")
    result.evidence.append(Evidence(f"{frame.label}#start", "frame", frame.screenshot, "", f"起点 {frame.activity}"))
    return frame


def _judge(request: Request, backend: Backend, provider, opts: Options, result: RunResult) -> None:
    frame = _settle(backend, opts)
    result.evidence.append(Evidence(f"{frame.label}#final", "frame", frame.screenshot, "", "判定所在屏"))
    signature = check_mod.check_page_signature(result.plan.page_signature if result.plan else [], frame)
    if signature is not None:
        result.checks.append(signature)
        if signature.status == UNCERTAIN:
            result.status = UNCERTAIN
            result.reason = signature.reason
            return

    sidecar = getattr(request, "sidecar", None)
    derived = check_mod.derive_assertions(request.expected_text, sidecar=sidecar)
    if derived.deterministic:
        for assertion in derived.deterministic:
            result.checks.append(check_mod.evaluate(assertion, frame))
    elif derived.wants_model and opts.grade_with_model:
        result.checks.append(check_mod.model_grade(provider, request_title=request.title,
                                                   expected_text=request.expected_text, frame=frame))
    elif derived.wants_model:
        result.checks.append(CheckResult("人工点检", request.expected_text or request.title, "机器不判",
                                         UNCERTAIN, HUMAN, f"{derived.reason}（模型判定已关闭，留给人）"))
    else:
        result.checks.append(CheckResult("人工点检", request.expected_text or request.title, "机器不判",
                                         UNCERTAIN, HUMAN, derived.reason))
    _fold(result)


def _fold(result: RunResult) -> None:
    if result.status in {ERROR_AUTOMATION, BLOCKED_ENVIRONMENT}:
        return
    graded = [item for item in result.checks if item.verdict_source in {LOCAL, MODEL} and item.layer == "product"]
    if not graded:
        result.status = UNCERTAIN
        result.reason = "没有任何可计分的判定"
        return
    statuses = [item.status for item in graded]
    if FAIL_PRODUCT in statuses:
        result.status = FAIL_PRODUCT
    elif UNCERTAIN in statuses:
        result.status = UNCERTAIN
    else:
        result.status = PASS
    local_reasons = [f"{item.subject} 实际 {item.actual}" for item in result.checks
                     if item.verdict_source == LOCAL and item.layer == "product" and item.status != PASS]
    result.reason = "；".join(dict.fromkeys(local_reasons)) or "本地断言全部通过"


def _finish(result: RunResult, provider, calls_before: int) -> RunResult:
    result.llm_calls = getattr(provider, "calls", 0) - calls_before
    result.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    return result


def order_for_reuse(requests: list[Request]) -> tuple[list[Request], list[str]]:
    """把目标页相同的行挨着放：页的先后按该页第一行在原表里的位置，页内保持表序。

    只改执行顺序，不改任何一行的判定内容；没填目标页的行按原样单行跑。
    """
    buckets: dict[str, list[tuple[int, Request]]] = {}
    for position, request in enumerate(requests):
        buckets.setdefault(request.page or f"__row{position}", []).append((position, request))
    ordered = [item for key in sorted(buckets, key=lambda value: buckets[value][0][0])
               for _, item in buckets[key]]
    notes: list[str] = []
    for key, rows in buckets.items():
        if key.startswith("__row") or len(rows) < 2:
            continue
        positions = [position for position, _ in rows]
        if positions[-1] - positions[0] == len(positions) - 1:
            continue   # 本来就挨着，不算重排
        ids = " → ".join(request.request_id for _, request in rows)
        notes.append(f"目标页“{key}”的 {len(rows)} 行挨着跑（{ids}），后面这些行少复位一次")
    return ordered, notes


def run_rows(requests: list[Request], backend: Backend, provider, *, opts: Options | None = None,
             on_row: Callable[[int, int, RunResult], None] | None = None) -> tuple[list[RunResult], list[str]]:
    opts = opts or Options()
    if opts.group_by_page and opts.reuse_screen:
        ordered, notes = order_for_reuse(requests)
    else:
        ordered, notes = list(requests), []
    results: list[RunResult] = []
    carry: Carry | None = None
    for index, request in enumerate(ordered, start=1):
        result = run_request(request, backend, provider, opts=opts, carry=carry)
        results.append(result)
        carry = _carry_after(opts, request, result, backend)
        if on_row:
            on_row(index, len(ordered), result)
    return results, notes


def _carry_after(opts: Options, request: Request, result: RunResult, backend: Backend) -> Carry | None:
    if not (opts.reuse_screen and request.page) or result.status not in REUSABLE:
        return None
    if any(item.layer == "path" and item.status != PASS for item in result.checks):
        return None   # 这一行自己就没走到目标页，它停的那一屏不能代表这一页
    frame = backend.frame()
    if not frame.signature():
        return None   # 抓不到内容的屏（安全页/抓取失败）不能当接续依据
    return Carry(page=request.page, case_id=request.request_id,
                 activity=frame.activity, signature=frame.signature())

