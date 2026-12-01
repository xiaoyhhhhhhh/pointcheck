"""离线回归：不需要手机、不需要模型 key。

这些用例证明的是"机制"，不是"模型好不好"——模型响应全部来自脚本。
跑法：cd pointcheck/inspect && python -m unittest discover -s tests -t . -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import check as check_mod  # noqa: E402
import plan as plan_mod  # noqa: E402
import runner as runner_mod  # noqa: E402
import table as table_mod  # noqa: E402
from backend import FakeBackend  # noqa: E402
from model import (BLOCKED_ENVIRONMENT, ERROR_AUTOMATION, FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS,  # noqa: E402
                   UNCERTAIN, Request, RunResult)
from provider import LlmError, MockProvider, ScriptedProvider  # noqa: E402
from report import build_report, summarize, write_html, write_json  # noqa: E402
from ui import Frame, Node, ground, parse_uiautomator, pick  # noqa: E402

NO_SLEEP = lambda _seconds: None  # noqa: E731


def opts(**kwargs) -> runner_mod.Options:
    base = dict(settle_timeout=1.0, settle_interval=0.1, sleeper=NO_SLEEP)
    base.update(kwargs)
    return runner_mod.Options(**base)


def node(text="", *, desc="", rid="", clickable=True, enabled=True, checked=False,
         bounds=(0, 0, 200, 100)) -> Node:
    return Node(text=text, content_desc=desc, resource_id=rid, clickable=clickable,
                enabled=enabled, checked=checked, bounds=bounds)


def frame(nodes, label="f", activity="") -> Frame:
    return Frame(label=label, activity=activity, nodes=list(nodes), screenshot=f"{label}.png")


def request(expected="", *, title="测试项", package="com.fake.reader", sidecar=None, rid="T1",
            page="", hints=None) -> Request:
    item = Request(request_id=rid, title=title, expected_text=expected, target_package=package,
                   hints=list(hints or []), row_no=1, page=page)
    item.sidecar = sidecar  # type: ignore[attr-defined]
    return item


def plan_json(steps, signature=()) -> str:
    return json.dumps({"steps": steps, "page_signature": list(signature)}, ensure_ascii=False)


FIXTURE = {
    "package": "com.fake.reader",
    "start": "home",
    "screens": {
        "home": {
            "activity": "com.fake.reader/.MainActivity",
            "nodes": [{"text": "书架", "clickable": True, "bounds": [0, 0, 300, 100]},
                      {"text": "推送通知", "checkable": True, "checked": True, "clickable": True,
                       "bounds": [0, 200, 300, 300]}],
            "edges": {},
        }
    },
}


def backend(fixture=None) -> FakeBackend:
    return FakeBackend(package="com.fake.reader", fixture=fixture or FIXTURE)


class GroundingTests(unittest.TestCase):
    def test_two_candidates_are_not_clicked(self):
        hits = ground(frame([node("编辑", bounds=(0, 0, 200, 100)), node("编辑", bounds=(0, 400, 200, 500))]), "编辑")
        self.assertEqual(len(hits), 2)
        self.assertIsNone(pick(hits), "多候选必须返回 None，让上层报出去而不是点第一个")

    def test_disabled_duplicate_still_ambiguous(self):
        hits = ground(frame([node("编辑"), node("编辑", enabled=False)]), "编辑")
        self.assertIsNotNone(pick(hits), "只有一个可用时允许定位")

    def test_only_clickable_matched_for_tap(self):
        self.assertEqual(ground(frame([node("设置", clickable=False)]), "设置"), [])

    def test_resource_id_and_desc_prefixes(self):
        f = frame([node(rid="com.x:id/btn_ok"), node(desc="返回上一级")])
        self.assertEqual(len(ground(f, "id/btn_ok")), 1)
        self.assertEqual(len(ground(f, "desc/返回")), 1)

    def test_real_uiautomator_xml_parses(self):
        xml = ('<hierarchy rotation="0"><node index="0" text="我的" resource-id="com.x:id/tab" '
               'class="android.widget.TextView" package="com.x" content-desc="" checkable="false" '
               'checked="false" enabled="true" focusable="false" focused="false" scrollable="false" '
               'clickable="true" long-clickable="false" password="false" selected="false" '
               'bounds="[720,2040][1080,2160]" /></hierarchy>')
        nodes = parse_uiautomator(xml)
        self.assertEqual(nodes[0].text, "我的")
        self.assertEqual(nodes[0].bounds, (720, 2040, 1080, 2160))
        self.assertTrue(nodes[0].clickable)
        self.assertEqual(nodes[0].center(), (900, 2100))


class PlanValidationTests(unittest.TestCase):
    def parse(self, payload, caps=("observe", "tap", "type", "back", "scroll", "launch")):
        return plan_mod.parse_plan(payload, request_id="T1", target_package="com.fake.reader",
                                   capabilities=caps)

    def test_coordinates_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "x": 120, "y": 880}]})

    def test_assertions_in_plan_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "find": "设置"}],
                        "assertions": [{"type": "exists", "subject": "推送"}]})

    def test_shell_command_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "find": "设置", "shell": "input tap 1 2"}]})

    def test_unknown_action_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "long_press", "find": "设置"}]})

    def test_action_not_in_capabilities_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "type", "text": "abc"}]},
                       caps=("observe", "tap", "back", "scroll", "launch", "wait", "screenshot"))

    def test_launch_other_package_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "launch", "find": "com.other.app"}]})

    def test_empty_steps_allowed_when_already_there(self):
        plan_obj = self.parse({"steps": []})
        self.assertEqual(plan_obj.steps, [])

    def test_too_many_steps_rejected(self):
        steps = [{"id": f"s{i}", "action": "back"} for i in range(1, 14)]
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": steps})

    def test_markdown_fenced_json_accepted(self):
        text = "```json\n" + plan_json([{"id": "s1", "action": "back"}]) + "\n```"
        self.assertEqual(plan_mod.build_plan(text, request_id="T1", target_package="",
                                             capabilities=("back",)).steps[0].action, "back")

    def test_garbage_raises(self):
        with self.assertRaises(plan_mod.PlanError):
            plan_mod.build_plan("我需要更多信息才能回答。", request_id="T1", target_package="",
                                capabilities=("back",))


class DeriveAssertionTests(unittest.TestCase):
    def test_switch_state_preferred_over_plain_text(self):
        found = check_mod.derive_assertions("“推送通知”开关处于打开状态").deterministic
        self.assertEqual([item.kind for item in found], ["state_checked"])
        self.assertEqual(found[0].target, "推送通知")

    def test_noun_strips_trailing_switch_word(self):
        found = check_mod.derive_assertions("推送开关默认打开").deterministic
        self.assertEqual(found[0].target, "推送")

    def test_quoted_literal_only(self):
        found = check_mod.derive_assertions("首页显示“扫一扫”").deterministic
        self.assertEqual((found[0].kind, found[0].target), ("text_contains", "扫一扫"))

    def test_absent_phrase(self):
        found = check_mod.derive_assertions("列表里没有“测试水印”").deterministic
        self.assertEqual(found[0].kind, "absent")

    def test_subjective_row_needs_model(self):
        result = check_mod.derive_assertions("页面显示正常")
        self.assertEqual(result.deterministic, [])
        self.assertTrue(result.wants_model)

    def test_sidecar_column_wins(self):
        sidecar = check_mod.Assertion("count_min", target="已下载", expected="5")
        result = check_mod.derive_assertions("显示“已下载”列表", sidecar=sidecar)
        self.assertEqual(result.deterministic[0].kind, "count_min")
        self.assertEqual(result.deterministic[0].origin, "table_column")

    def test_no_invented_expected_value(self):
        # 原文里没有的字面量不能变成断言
        result = check_mod.derive_assertions("价格显示正确")
        self.assertEqual(result.deterministic, [])


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.f = frame([node("推送通知", checked=True), node("夜间模式", checked=False),
                        node("已下载 3 项", clickable=False), node("已下载 4 项", clickable=False)])

    def run_case(self, assertion):
        return check_mod.evaluate(assertion, self.f)

    def test_state_checked_pass_and_fail(self):
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "推送通知")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "夜间模式")).status, FAIL_PRODUCT)

    def test_missing_target_is_product_failure(self):
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "儿童模式")).status, FAIL_PRODUCT)

    def test_absent(self):
        self.assertEqual(self.run_case(check_mod.Assertion("absent", "水印")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("absent", "推送通知")).status, FAIL_PRODUCT)

    def test_count_min(self):
        self.assertEqual(self.run_case(check_mod.Assertion("count_min", "已下载", "2")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("count_min", "已下载", "9")).status, FAIL_PRODUCT)

    def test_empty_tree_is_uncertain_not_fail(self):
        result = check_mod.evaluate(check_mod.Assertion("exists", "推送通知"), frame([], label="empty"))
        self.assertEqual(result.status, UNCERTAIN, "抓不到树是工具问题，不能算产品失败")

    def test_page_signature_mismatch_is_uncertain(self):
        result = check_mod.check_page_signature(["关于本页"], self.f)
        self.assertEqual((result.status, result.layer), (UNCERTAIN, "path"))


class RunnerTests(unittest.TestCase):
    def test_happy_path_single_plan_call(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架", "推送通知"])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual((result.status, result.llm_calls, result.repairs), (PASS, 1, 0))
        self.assertEqual([c.verdict_source for c in result.checks], [LOCAL, LOCAL])
        self.assertEqual([c.layer for c in result.checks], ["path", "product"])

    def test_malformed_response_then_repair(self):
        provider = MockProvider(["抱歉我不确定", plan_json([{"id": "s1", "action": "back"}], ["书架"])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual((result.status, result.llm_calls), (PASS, 2))

    def test_both_plan_attempts_bad_is_automation_error(self):
        provider = MockProvider(["not json at all", "still not json"])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.checks, [], "走位都没成，不许产出任何判定")

    def test_midrun_repair_keeps_executed_steps(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "不存在的按钮"},
                       {"id": "s2", "action": "tap", "find": "书架"}]),
            plan_json([{"id": "r1", "action": "tap", "find": "书架"}], ["推送通知"]),
        ])
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts(max_repairs=2))
        self.assertEqual((result.status, result.repairs, result.llm_calls), (PASS, 1, 2))
        self.assertEqual([rec.step.step_id for rec in result.records], ["s1", "r1"])

    def test_repairs_are_capped(self):
        bad = plan_json([{"id": "s1", "action": "tap", "find": "书架"},
                         {"id": "s2", "action": "tap", "find": "永远不存在"}])
        provider = MockProvider([bad] * 6)
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts(max_repairs=2))
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.repairs, 2)
        self.assertIn("修正 2 次", result.reason)

    def test_ambiguous_target_never_clicks_first(self):
        fixture = {"package": "com.fake.reader", "start": "home", "screens": {"home": {
            "activity": "com.fake.reader/.Main",
            "nodes": [{"text": "编辑", "clickable": True, "bounds": [0, 0, 200, 100]},
                      {"text": "编辑", "clickable": True, "bounds": [0, 400, 200, 500]}],
            "edges": {}}}}
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "编辑"}])] * 5)
        result = runner_mod.run_request(request("显示“编辑”"), backend(fixture), provider, opts=opts(max_repairs=1))
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.records[0].candidate_count, 2)
        self.assertEqual(len(result.checks), 0, "多候选导致没走到目标屏时，不能给出任何绿")

    def test_wrong_app_after_reset_is_environment_block(self):
        fixture = {"package": "com.fake.reader", "start": "home", "screens": {"home": {
            "activity": "com.android.settings/.Settings", "nodes": [{"text": "Wi-Fi", "clickable": True}],
            "edges": {}}}}
        provider = MockProvider([plan_json([])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(fixture), provider, opts=opts())
        self.assertEqual(result.status, BLOCKED_ENVIRONMENT)
        self.assertEqual(result.llm_calls, 0, "环境不通时不该先花模型调用")

    def test_signature_mismatch_yields_uncertain_not_fail_product(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["根本不在屏幕上的特征"])])
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts())
        self.assertEqual(result.status, UNCERTAIN)
        self.assertIn("不能据此判产品失败", result.reason)

    def test_model_graded_row_is_flagged_and_not_local(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"]),
            json.dumps({"status": "PASS", "reason": "图标清晰"}, ensure_ascii=False),
        ])
        result = runner_mod.run_request(request("图标清晰、排版正常"), backend(), provider, opts=opts())
        graded = [c for c in result.checks if c.layer == "product"]
        self.assertEqual([c.verdict_source for c in graded], [MODEL])
        self.assertEqual(result.status, PASS)
        self.assertTrue(any("不计入通过率" in c.reason or c.verdict_source == MODEL for c in graded))

    def test_model_grade_failures_become_human(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"]),
        ])
        def explode(**kwargs):
            raise LlmError("401")
        provider.chat = lambda **kwargs: explode() if provider.calls >= 1 else MockProvider.chat(provider, **kwargs)
        result = runner_mod.run_request(request("页面显示正常"), backend(), provider, opts=opts())
        graded = [c for c in result.checks if c.layer == "product"]
        self.assertEqual(graded[0].verdict_source, HUMAN, "模型通道挂了要留人工，不能报产品失败")
        self.assertEqual(result.status, UNCERTAIN)

    def test_model_grade_can_be_disabled(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"])])
        result = runner_mod.run_request(request("页面显示正常"), backend(), provider,
                                        opts=opts(grade_with_model=False))
        self.assertEqual([c.verdict_source for c in result.checks if c.layer == "product"], [HUMAN])

    def test_llm_error_from_channel_does_not_become_fail_product(self):
        class Dead:
            calls = 0
            def chat(self, **kwargs):
                raise LlmError("连不上模型")
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), Dead(), opts=opts())
        self.assertEqual(result.status, ERROR_AUTOMATION)


class SummaryTests(unittest.TestCase):
    def build(self, rid, status, sources):
        checks = [check_mod.CheckResult("c", "e", "a", status, source, "", layer="product")
                  for source in sources]
        return RunResult(request=request(rid=rid), plan=None, checks=checks, status=status)

    def test_model_graded_rows_excluded_from_denominator(self):
        rows = [self.build("A", PASS, [LOCAL]), self.build("B", FAIL_PRODUCT, [LOCAL]),
                self.build("C", PASS, [MODEL]), self.build("D", UNCERTAIN, [HUMAN]),
                self.build("E", ERROR_AUTOMATION, [])]
        totals = summarize(rows)
        self.assertEqual((totals["locally_judged"], totals["passed"], totals["failed_product"]), (2, 1, 1))
        self.assertEqual(totals["pass_rate"], 0.5)
        self.assertEqual(totals["model_graded_rows"], 1)
        self.assertEqual(totals["human_rows"], 1)
        self.assertEqual(totals["automation_rows"], 1)
        self.assertIn("分母", totals["pass_rate_note"])

    def test_empty_local_set_has_no_pass_rate(self):
        totals = summarize([self.build("C", PASS, [MODEL])])
        self.assertIsNone(totals["pass_rate"])
        self.assertEqual(totals["locally_judged"], 0)


class TableTests(unittest.TestCase):
    def write(self, text):
        path = HERE / "out" / "test_table.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_missing_expected_column_warns(self):
        path = self.write("编号,点检项\n001,首页扫一扫\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertTrue(any("预期结果" in item for item in warnings))
        self.assertEqual(requests[0].expected_text, "")

    def test_column_aliases(self):
        path = self.write("用例编号,检查项,预期,步骤,断言类型,断言目标,期望值\n"
                          "C1,推送,默认打开,我的>设置,state_checked,推送通知,true\n")
        requests, warnings = table_mod.load_requests(path, target_package="com.x")
        self.assertEqual(warnings, [])
        self.assertEqual(requests[0].request_id, "C1")
        self.assertEqual(requests[0].sidecar.kind, "state_checked")
        self.assertEqual(requests[0].sidecar.target, "推送通知")

    def test_page_key_prefers_explicit_column_then_module(self):
        path = self.write("编号,模块,目标页,点检项,预期结果\n"
                          "001,首页,设置页,推送开关,“推送通知”处于打开状态\n"
                          "002,首页,,图标,显示“书架”\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertEqual(warnings, [])
        self.assertEqual([item.page for item in requests], ["设置页", "首页"])

    def test_unknown_assert_type_warns_and_falls_back(self):
        path = self.write("编号,点检项,预期结果,断言类型\n001,扫一扫,显示“扫一扫”,magic\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertTrue(any("断言类型不认识" in item for item in warnings))
        self.assertIsNone(requests[0].sidecar)

    def test_fingerprint_changes_when_text_edited(self):
        path = self.write("编号,点检项,预期结果\n001,推送,“推送通知”开关打开\n")
        before = table_mod.load_requests(path)[0][0].origin_fingerprint
        path.write_text("编号,点检项,预期结果\n001,推送,“推送通知”开关关闭\n", encoding="utf-8")
        after = table_mod.load_requests(path)[0][0].origin_fingerprint
        self.assertNotEqual(before, after)


class DemoRegressionTests(unittest.TestCase):
    """把整表六行的预期结果钉成回归：机制退化要立刻看得见。"""

    def run_demo(self):
        requests, warnings = table_mod.load_requests(HERE / "fixtures" / "demo_table.csv",
                                                     target_package="com.fake.reader")
        provider = ScriptedProvider(json.loads((HERE / "fixtures" / "demo_script.json").read_text(encoding="utf-8")))
        device = FakeBackend(package="com.fake.reader", fixture=HERE / "fixtures" / "demo_app.json")
        results = [runner_mod.run_request(item, device, provider, opts=opts()) for item in requests]
        return results, warnings, provider

    def test_six_rows_expected_statuses(self):
        results, warnings, provider = self.run_demo()
        self.assertEqual([item.status for item in results],
                         [PASS, PASS, FAIL_PRODUCT, PASS, ERROR_AUTOMATION, PASS])
        self.assertEqual([item.request.request_id for item in results],
                         ["001", "002", "003", "004", "005", "006"])
        self.assertEqual(warnings, [])

    def test_demo_summary_split(self):
        results, _warnings, _provider = self.run_demo()
        totals = summarize(results)
        self.assertEqual((totals["total_rows"], totals["locally_judged"]), (6, 4))
        self.assertEqual((totals["passed"], totals["failed_product"]), (3, 1))
        self.assertEqual(totals["model_graded_rows"], 1)
        self.assertEqual(totals["automation_rows"], 1)
        self.assertGreater(totals["llm_calls"], 0)

    def test_report_files_written(self):
        results, warnings, provider = self.run_demo()
        report = build_report(results, table_path="demo", device="fake", package="com.fake.reader",
                              provider_name="script", warnings=warnings, verified=["执行链"], paper=["真机"])
        out = HERE / "out" / "test_report"
        write_json(report, out / "report.json")
        write_html(report, out / "report.html")
        payload = json.loads((out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["totals"]["total_rows"], 6)
        text = (out / "report.html").read_text(encoding="utf-8")
        self.assertIn("不计入通过率", text)
        self.assertIn("写完未验证", text)
        self.assertIn("已在本机验证", text)
        self.assertIn("无法唯一定位", text, "多候选那行的原因要能在报告里读到")


class ReuseTests(unittest.TestCase):
    """按目标页分组 + 接上一屏：省的是设备侧时间，判定内容一个字不改。"""

    def demo_backend(self) -> FakeBackend:
        return FakeBackend(package="com.fake.reader", fixture=HERE / "fixtures" / "demo_app.json")

    def to_settings(self):
        return plan_json([{"id": "s1", "action": "tap", "find": "我的"},
                          {"id": "s2", "action": "tap", "find": "以后再说"},
                          {"id": "s3", "action": "tap", "find": "设置"}], ["推送通知"])

    def test_order_groups_by_page_keeps_table_order_inside(self):
        rows = [request(rid="A", page="首页"), request(rid="B", page="设置"),
                request(rid="C", page="首页"), request(rid="D")]
        ordered, notes = runner_mod.order_for_reuse(rows)
        self.assertEqual([item.request_id for item in ordered], ["A", "C", "B", "D"])
        self.assertEqual(len(notes), 1, "只有本来不挨着的分组才需要说明")
        self.assertIn("首页", notes[0])

    def test_order_is_unchanged_when_already_adjacent(self):
        rows = [request(rid="A", page="设置"), request(rid="B", page="设置")]
        ordered, notes = runner_mod.order_for_reuse(rows)
        self.assertEqual([item.request_id for item in ordered], ["A", "B"])
        self.assertEqual(notes, [], "本来就挨着就不算重排，不该在报告里喊一声")

    def test_second_row_on_same_page_skips_reset(self):
        device = self.demo_backend()
        provider = MockProvider([self.to_settings(), plan_json([], ["推送通知"])])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“夜间模式”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        self.assertEqual([item.status for item in results], [PASS, PASS])
        self.assertFalse(results[0].reused_start)
        self.assertTrue(results[1].reused_start)
        self.assertEqual(device.actions.count("reset"), 1, "同页两行只复位一次")
        self.assertEqual(provider.calls, 2, "每行仍然只有一次规划调用")

    def test_reuse_that_cannot_get_there_is_rerun_from_scratch(self):
        device = self.demo_backend()
        bad = plan_json([], ["这一屏根本没有的特征"])
        provider = MockProvider([self.to_settings(), bad, bad])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“推送通知”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        first, second = results
        self.assertEqual(first.status, PASS)
        self.assertEqual(second.status, UNCERTAIN)
        self.assertFalse(second.reused_start, "接屏失败后重来一次，结论要落在复位重跑那次上")
        self.assertIn("复位重跑", second.reuse_note)
        self.assertIn("白花", second.reuse_note)
        self.assertEqual(second.llm_calls, 2, "白花的调用要计进这一行")

    def test_ambiguous_reuse_is_not_rerun_from_scratch(self):
        device = self.demo_backend()
        ambiguous = plan_json([{"id": "s1", "action": "tap", "find": "编辑"}], ["已下载"])
        provider = MockProvider([self.to_settings(), ambiguous, ambiguous])
        rows = [request("“推送通知”", rid="A", page="设置"), request("显示“已下载”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts(max_repairs=1))
        second = results[1]
        self.assertEqual(second.status, ERROR_AUTOMATION)
        self.assertIn("歧义", second.reuse_note, "页面本身多候选，重跑一样，不该再烧一次")
        self.assertEqual(provider.calls, 3, "接屏那次规划 + 一次修正，没有第二次复位")

    def test_carry_is_dropped_after_a_row_that_couldnt_navigate(self):
        device = self.demo_backend()
        lost = plan_json([{"id": "s1", "action": "tap", "find": "不存在的按钮"}], ["推送通知"])
        provider = MockProvider([lost, lost, plan_json([], ["书架"])])
        rows = [request("“书架”", rid="A", page="首页"), request("“书架”", rid="B", page="首页"),
                request("“书架”", rid="C", page="首页")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts(max_repairs=0))
        self.assertEqual(results[0].status, ERROR_AUTOMATION)
        self.assertFalse(results[1].reused_start, "上一项没走到目标屏，它停的屏不能当接续依据")

    def test_no_carry_from_a_row_that_never_reached_its_page(self):
        device = self.demo_backend()
        off_page = plan_json([{"id": "s1", "action": "tap", "find": "我的"},
                              {"id": "s2", "action": "tap", "find": "以后再说"}], ["这一页没有的特征"])
        provider = MockProvider([off_page, self.to_settings()])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“推送通知”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        self.assertEqual(results[0].status, UNCERTAIN)
        self.assertFalse(results[1].reused_start, "上一行自己就没走到目标页，不能拿它停的屏当这一页的入口")
        self.assertEqual(results[1].status, PASS)
        self.assertEqual(device.actions.count("reset"), 2)

    def test_demo_table_reuses_and_keeps_same_verdicts(self):
        requests, warnings = table_mod.load_requests(HERE / "fixtures" / "demo_table.csv",
                                                     target_package="com.fake.reader")
        rules = json.loads((HERE / "fixtures" / "demo_script.json").read_text(encoding="utf-8"))
        device = self.demo_backend()
        results, notes = runner_mod.run_rows(requests, device, ScriptedProvider(rules), opts=opts())
        totals = summarize(results)
        self.assertEqual(sorted(item.request.request_id for item in results),
                         ["001", "002", "003", "004", "005", "006"])
        self.assertEqual((totals["passed"], totals["failed_product"], totals["automation_rows"]), (3, 1, 1))
        self.assertEqual(warnings, [])
        self.assertEqual(len(notes), 2, "首页一组、设置一组各重排一次")
        self.assertGreaterEqual(totals["reused_rows"], 2)
        self.assertEqual(totals["reset_rows"], 3)
        self.assertEqual(device.actions.count("reset"), totals["reset_rows"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
