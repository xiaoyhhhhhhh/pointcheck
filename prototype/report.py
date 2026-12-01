"""输出与上游 PlanRepairReport 同形状的 JSON（字段名对齐 src/munk/reporting/models.py）。

本模块不 import munk：雏形要在没装依赖的机器上能跑；因此这里用 dict 复刻 schema，
字段名与默认值保持一致，日后换成 pydantic 模型可直接替换。
"""
from __future__ import annotations

from datetime import datetime, timezone

from case_table import Case
from checkability import CheckabilitySummary, DERIVABLE, UNVERIFIABLE, VERIFIABLE
from judge_eval import CaseVerdict, FAILED, INCONCLUSIVE, PASSED

SCHEMA_VERSION = "1.0.0"
_RANK = {FAILED: 0, INCONCLUSIVE: 1, PASSED: 2}


def _totals(cases: list[Case], verdicts: dict[str, CaseVerdict]) -> dict:
    core = [case for case in cases if case.is_core]
    def count(items: list[Case], verdict: str) -> int:
        return sum(1 for case in items if verdicts[case.case_id].verdict == verdict)
    return {
        "total_cases": len(cases),
        "passed_cases": count(cases, PASSED),
        "failed_cases": count(cases, FAILED),
        "inconclusive_cases": count(cases, INCONCLUSIVE),
        "core_total_cases": len(core),
        "core_failed_cases": count(core, FAILED),
        "core_inconclusive_cases": count(core, INCONCLUSIVE),
    }


def _overall(totals: dict) -> str:
    if totals["failed_cases"] or totals["core_failed_cases"]:
        return FAILED
    if totals["inconclusive_cases"] or totals["core_inconclusive_cases"]:
        return INCONCLUSIVE
    return PASSED


def _coverage(cases: list[Case], verdicts: dict[str, CaseVerdict]) -> list[dict]:
    """每条预期结果即一条验收标准；没有确定性断言的行记为 uncovered。"""
    rows: list[dict] = []
    for position, case in enumerate(cases):
        verdict = verdicts[case.case_id]
        covered = case.has_deterministic_assertion
        rows.append({
            "index": position,
            "criterion": case.expected or case.title,
            "case_ids": [case.case_id],
            "verdict": verdict.verdict if covered else "uncovered",
        })
    return rows


def _case_reports(cases: list[Case], verdicts: dict[str, CaseVerdict], frame_count: int) -> list[dict]:
    reports: list[dict] = []
    for case in cases:
        verdict = verdicts[case.case_id]
        failing = next((item for item in verdict.outcomes if item.verdict == FAILED), None)
        uncertain = next((item for item in verdict.outcomes if item.verdict == INCONCLUSIVE), None)
        reports.append({
            "case_id": case.case_id,
            "title": case.title,
            "is_core_case": case.is_core,
            "verdict": verdict.verdict,
            "execution_status": "completed" if frame_count else "incomplete",
            "expected_summary": case.expected or case.title,
            "observed_summary": verdict.summary,
            "mismatch_step": (failing or uncertain).assertion if (failing or uncertain) else "",
            "judge_reason": verdict.summary if verdict.verdict != PASSED else None,
            "failure_hypothesis": failing.reason if failing else None,
            "missing_evidence": verdict.missing_evidence,
            "acceptance_criteria_indices": [cases.index(case)] if case.expected else [],
            "acceptance_criteria_texts": [case.expected] if case.expected else [],
            "recommended_artifacts": {},
            "recommended_evidence_ids": verdict.evidence_ids,
            "run_dir": ".",
        })
    reports.sort(key=lambda item: (_RANK.get(item["verdict"], 3), not item["is_core_case"], item["case_id"]))
    return reports


def build_report(*, app_id: str, plan_id: str, cases: list[Case], verdicts: dict[str, CaseVerdict],
                 checkability: CheckabilitySummary, table_path: str, observation_path: str,
                 frame_count: int, warnings: list[str]) -> dict:
    totals = _totals(cases, verdicts)
    coverage = _coverage(cases, verdicts)
    ordered = _case_reports(cases, verdicts, frame_count)
    uncovered = [row["index"] for row in coverage if row["verdict"] == "uncovered"]
    deterministic_ready = sum(1 for case in cases if case.has_deterministic_assertion)
    return {
        "schema_version": SCHEMA_VERSION,
        "app_id": app_id,
        "plan_id": plan_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "overall_verdict": _overall(totals),
        "summary": (f"{totals['passed_cases']} passed / {totals['failed_cases']} failed / "
                    f"{totals['inconclusive_cases']} inconclusive（共 {totals['total_cases']} 项）"),
        "core_case_summary": (f"核心 {totals['core_total_cases']} 项："
                              f"failed {totals['core_failed_cases']}，"
                              f"inconclusive {totals['core_inconclusive_cases']}"),
        "totals": totals,
        "acceptance_criteria": [case.expected or case.title for case in cases],
        "acceptance_criteria_coverage": coverage,
        "key_failures": [item["title"] for item in ordered if item["verdict"] == FAILED][:5],
        "key_inconclusive": [item["title"] for item in ordered if item["verdict"] == INCONCLUSIVE][:5],
        "case_reports": ordered,
        "artifacts": {"case_table": table_path, "observation": observation_path},
        "upstream_review": None,
        "metadata": {
            "generator": "pointcheck prototype (offline, 无 LLM、无真机)",
            "frame_count": frame_count,
            "deterministic_assertion_cases": deterministic_ready,
            "uncovered_acceptance_criteria_indices": uncovered,
            "checkability": {
                "counts": checkability.counts,
                "verifiable_ratio": round(checkability.verifiable_ratio, 4),
                "actionable_ratio": round(checkability.actionable_ratio, 4),
                "asserted_in_table": checkability.asserted,
                "note": "分类只读“预期结果”文字，为启发式初稿，需人工复核；比率是 M1 要回答的问题",
            },
            "checkability_items": checkability.to_payload()["items"],
            "loader_warnings": warnings,
            "classification_legend": {
                VERIFIABLE: "可直接确定性判定",
                DERIVABLE: "可观察但需补断言/换证据",
                UNVERIFIABLE: "UI 观测无法自证",
            },
        },
    }
