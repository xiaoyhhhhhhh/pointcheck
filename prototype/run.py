"""M1 雏形入口：点检表 + UI 观测 → 判定 + 可校验性分析 → PlanRepairReport 形状 JSON。

零第三方依赖，任意装有 Python 3.10+ 的机器可直接运行。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from case_table import dump_template, load_cases  # noqa: E402
from checkability import analyze  # noqa: E402
from judge_eval import CaseVerdict, FAILED, INCONCLUSIVE, PASSED, judge_case  # noqa: E402
from nodes import Frame, load_observation  # noqa: E402
from report import build_report  # noqa: E402

MARK = {PASSED: "PASS", FAILED: "FAIL", INCONCLUSIVE: "INCONC"}


def frames_for(case_id: str, observation: Path) -> list[Frame]:
    specific = observation / case_id
    if specific.is_dir():
        return load_observation(specific)
    return load_observation(observation)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线点检判定雏形")
    parser.add_argument("--table", help="点检表 CSV")
    parser.add_argument("--observation", default="", help="观测目录（支持 <目录>/<case_id>/ 覆盖）")
    parser.add_argument("--out", default="report.json", help="报告输出路径")
    parser.add_argument("--app-id", default="pointcheck")
    parser.add_argument("--plan-id", default="prototype")
    parser.add_argument("--checkability-only", action="store_true", help="只做可校验性分析，不判定")
    parser.add_argument("--init-template", metavar="CSV", help="生成点检表模板后退出")
    args = parser.parse_args(argv)

    if args.init_template:
        target = Path(args.init_template)
        dump_template(target)
        print(f"模板已写入 {target}（两行示例请删除，改为你的真实点检项）")
        return 0
    if not args.table:
        parser.error("需要 --table，或先用 --init-template 生成模板")

    table = Path(args.table)
    cases, warnings = load_cases(table)
    if not cases:
        print("点检表没有可用行", file=sys.stderr)
        return 2
    checkability = analyze(cases)

    if args.checkability_only:
        payload = checkability.to_payload()
        payload["loader_warnings"] = warnings
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"共 {payload['total']} 项（只读“预期结果”文字）：VERIFIABLE {checkability.counts['VERIFIABLE']}，"
              f"DERIVABLE {checkability.counts['DERIVABLE']}，UNVERIFIABLE {checkability.counts['UNVERIFIABLE']}")
        print(f"可校验比例 {checkability.verifiable_ratio:.0%}，改造后可校验 {checkability.actionable_ratio:.0%}")
        print(f"已写入 {args.out}")
        return 0

    observation = Path(args.observation) if args.observation else None
    verdicts: dict[str, CaseVerdict] = {}
    frame_total = 0
    for case in cases:
        frames = frames_for(case.case_id, observation) if observation else []
        frame_total += len(frames)
        verdicts[case.case_id] = judge_case(case.case_id, case.title, case.assertions, frames)

    report = build_report(app_id=args.app_id, plan_id=args.plan_id, cases=cases, verdicts=verdicts,
                          checkability=checkability, table_path=str(table),
                          observation_path=str(observation or ""), frame_count=frame_total, warnings=warnings)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"# {args.plan_id}  {report['summary']}  → {report['overall_verdict']}")
    for item in report["case_reports"]:
        print(f"  [{MARK.get(item['verdict'], '??'):<6}] {item['case_id']:<5} {item['title']}")
        if item["verdict"] != PASSED:
            print(f"           {item['observed_summary']}")
    print(f"\n可校验性（只读“预期结果”文字）：VERIFIABLE {checkability.counts['VERIFIABLE']} / "
          f"DERIVABLE {checkability.counts['DERIVABLE']} / "
          f"UNVERIFIABLE {checkability.counts['UNVERIFIABLE']}"
          f"（{checkability.verifiable_ratio:.0%} 文字本身即可判定，{checkability.actionable_ratio:.0%} 补断言后可判定；"
          f"表内已填断言 {checkability.asserted} 条）")
    if report["metadata"]["uncovered_acceptance_criteria_indices"]:
        print(f"未覆盖验收标准 {len(report['metadata']['uncovered_acceptance_criteria_indices'])} 条（无确定性断言）")
    for warning in warnings:
        print(f"注意：{warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
