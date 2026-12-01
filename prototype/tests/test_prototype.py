"""stdlib unittest：判定与分类的行为约束。运行： python -m unittest discover -s tests -t ."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import checkability
from case_table import Assertion, load_cases
from judge_eval import FAILED, INCONCLUSIVE, PASSED, find_nodes, judge_case
from nodes import Frame, UiNode, parse_uiautomator
from report import build_report

SAMPLES = Path(__file__).resolve().parents[1] / "samples"

NODES = parse_uiautomator((SAMPLES / "observation" / "02_home.xml").read_text(encoding="utf-8"))
LOGIN = parse_uiautomator((SAMPLES / "observation" / "01_login.xml").read_text(encoding="utf-8"))
FRAMES = [Frame("01_login", LOGIN), Frame("02_home", NODES, screenshot="02_home.png")]


class TestNodes(unittest.TestCase):
    def test_hierarchy_root_excluded_and_flags_parsed(self):
        self.assertEqual(len(NODES), 9, "02_home.xml 共 9 个 node 元素（1 个容器 + 8 个子节点），hierarchy 根不入库")
        self.assertTrue(all(node.clazz.startswith("android.") for node in NODES))
        self.assertEqual(NODES[0].clazz, "android.widget.FrameLayout", "容器节点也要保留，absent 判定需要整棵树")
        switch = next(node for node in NODES if node.short_id == "push_switch")
        self.assertTrue(switch.checkable)
        self.assertFalse(switch.checked)
        self.assertEqual(switch.bounds, (900, 1100, 990, 1160))

    def test_find_nodes_prefixes(self):
        self.assertTrue(find_nodes(NODES, "id/user_name"))
        self.assertTrue(find_nodes(NODES, "desc/扫一扫"))
        self.assertTrue(find_nodes(NODES, "扫一扫"))
        self.assertFalse(find_nodes(NODES, "不存在的词"))


class TestJudge(unittest.TestCase):
    def _verdict(self, kind, target, expected="", frames=None):
        return judge_case("T1", "标题", [Assertion(kind=kind, target=target, expected=expected)],
                          FRAMES if frames is None else frames)

    def test_exists_uses_evidence_ids(self):
        result = self._verdict("exists", "扫一扫")
        self.assertEqual(result.verdict, PASSED)
        self.assertTrue(any("02_home#" in item for item in result.evidence_ids))

    def test_text_equals_reports_actual(self):
        result = self._verdict("text_equals", "id/user_name", "张三")
        self.assertEqual(result.verdict, FAILED)
        self.assertIn("李四", result.summary)

    def test_disabled_control_fails_is_enabled(self):
        self.assertEqual(self._verdict("is_enabled", "id/login_btn").verdict, FAILED)

    def test_absent_passes_and_empty_tree_is_inconclusive(self):
        self.assertEqual(self._verdict("absent", "公告").verdict, PASSED)
        empty = [Frame("broken", [])]
        result = self._verdict("exists", "公告", frames=empty)
        self.assertEqual(result.verdict, INCONCLUSIVE)
        self.assertTrue(result.missing_evidence)

    def test_navigated_needs_two_frames(self):
        self.assertEqual(self._verdict("is_navigated", "首页").verdict, PASSED)
        self.assertEqual(self._verdict("is_navigated", "首页", frames=[FRAMES[1]]).verdict, INCONCLUSIVE)

    def test_no_assertion_is_inconclusive(self):
        result = judge_case("T2", "标题", [], FRAMES)
        self.assertEqual(result.verdict, INCONCLUSIVE)
        self.assertEqual(result.summary, "该点检项没有确定性断言")


class TestCheckability(unittest.TestCase):
    def assert_class(self, text, expected, evidence=None):
        item = checkability.assess(text)
        self.assertEqual(item.classification, expected, f"{text} -> {item.reason}")
        if evidence:
            self.assertEqual(item.evidence, evidence)

    def test_performance_is_unverifiable(self):
        self.assert_class("冷启动 2 秒内进入首页", checkability.UNVERIFIABLE, "timing")

    def test_backend_is_unverifiable(self):
        self.assert_class("交易流水正确落库", checkability.UNVERIFIABLE, "backend_data")

    def test_subjective_is_unverifiable(self):
        self.assert_class("页面显示正常", checkability.UNVERIFIABLE, "human")

    def test_visual_is_derivable(self):
        self.assert_class("首页排版整齐、图标清晰", checkability.DERIVABLE, "screenshot")

    def test_observable_without_target_is_derivable(self):
        self.assert_class("登录后首页显示余额", checkability.DERIVABLE, "ui_tree")

    def test_quoted_target_is_verifiable(self):
        item = checkability.assess("首页显示“扫一扫”按钮")
        self.assertEqual(item.classification, checkability.VERIFIABLE)
        self.assertEqual(item.target_guess, "扫一扫")


class TestTableAndReport(unittest.TestCase):
    def test_loader_reads_aliases_and_assertions(self):
        cases, warnings = load_cases(SAMPLES / "cases.csv")
        self.assertEqual(len(cases), 9)
        self.assertEqual(warnings, [])
        self.assertTrue(all(case.assertions for case in cases[:6]))
        self.assertFalse(cases[6].has_deterministic_assertion)
        self.assertTrue(cases[0].is_core)

    def test_unknown_assert_kind_warns(self):
        tmp = Path(__file__).with_name("_tmp_case.csv")
        tmp.write_text("编号,检查项,预期结果,断言类型,断言目标\nX1,标题,首页显示“甲”,magic,甲\n", encoding="utf-8")
        try:
            cases, warnings = load_cases(tmp)
            self.assertEqual(cases[0].assertions, [])
            self.assertIn("无法识别", warnings[0])
        finally:
            tmp.unlink()

    def test_report_shape_and_ordering(self):
        cases, warnings = load_cases(SAMPLES / "cases.csv")
        verdicts = {case.case_id: judge_case(case.case_id, case.title, case.assertions,
                                             FRAMES if case.case_id != "C004"
                                             else [Frame("final", parse_uiautomator(
                                                 (SAMPLES / "observation" / "C004" / "final.xml")
                                                 .read_text(encoding="utf-8")))])
                    for case in cases}
        payload = build_report(app_id="demo", plan_id="t", cases=cases, verdicts=verdicts,
                               checkability=checkability.analyze(cases), table_path="samples/cases.csv",
                               observation_path="samples/observation", frame_count=3, warnings=warnings)
        for key in ("schema_version", "app_id", "plan_id", "generated_at", "overall_verdict", "summary",
                    "core_case_summary", "totals", "acceptance_criteria", "acceptance_criteria_coverage",
                    "key_failures", "key_inconclusive", "case_reports", "artifacts", "metadata"):
            self.assertIn(key, payload)
        totals = payload["totals"]
        self.assertEqual(totals["passed_cases"] + totals["failed_cases"] + totals["inconclusive_cases"],
                         totals["total_cases"])
        self.assertEqual(len(payload["acceptance_criteria"]), totals["total_cases"])
        first = payload["case_reports"][0]["verdict"]
        self.assertEqual(first, FAILED, "failed 应排在最前")
        uncovered = [row for row in payload["acceptance_criteria_coverage"] if row["verdict"] == "uncovered"]
        self.assertEqual(len(uncovered), 2)


if __name__ == "__main__":
    unittest.main()
