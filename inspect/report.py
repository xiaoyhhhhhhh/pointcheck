"""输出：report.json（事实源）+ report.html（给人看的单文件）。

通过率只算本地判定，模型判的一律单列且分母写清楚——
"绿的"必须能一路追到某一行表原文和某一屏截图。
"""
from __future__ import annotations

import html
import json
import time
from pathlib import Path

from model import (BLOCKED_ENVIRONMENT, ERROR_AUTOMATION, FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS,
                   UNCERTAIN, RunResult, to_dict)

BADGE = {
    PASS: ("通过", "#1a7f37"),
    FAIL_PRODUCT: ("产品缺陷", "#b42318"),
    UNCERTAIN: ("需人工看", "#9a6700"),
    ERROR_AUTOMATION: ("工具走不通", "#5b21b6"),
    BLOCKED_ENVIRONMENT: ("环境不可用", "#374151"),
}


def summarize(results: list[RunResult]) -> dict:
    def has(item: RunResult, source: str) -> bool:
        return any(c.verdict_source == source and c.layer == "product" for c in item.checks)

    counted = [item for item in results if has(item, LOCAL) and item.status in {PASS, FAIL_PRODUCT, UNCERTAIN}]
    model_only = [item for item in results if item not in counted and has(item, MODEL)]
    human = [item for item in results if item not in counted and item not in model_only and has(item, HUMAN)]
    broken = [item for item in results if item.status in {ERROR_AUTOMATION, BLOCKED_ENVIRONMENT}
              and item not in counted]
    passed = sum(1 for item in counted if item.status == PASS)
    failed = sum(1 for item in counted if item.status == FAIL_PRODUCT)
    uncertain = sum(1 for item in counted if item.status == UNCERTAIN)
    return {
        "total_rows": len(results),
        "locally_judged": len(counted),
        "passed": passed,
        "failed_product": failed,
        "uncertain": uncertain,
        "pass_rate": round(passed / len(counted), 4) if counted else None,
        "pass_rate_note": f"分母 = 有本地断言的行 {len(counted)}，不是全表 {len(results)}",
        "model_graded_rows": len(model_only),
        "human_rows": len(human),
        "automation_rows": len(broken),
        "llm_calls": sum(item.llm_calls for item in results),
        "repairs": sum(item.repairs for item in results),
        "reused_rows": sum(1 for item in results if item.reused_start),
        "reset_rows": sum(1 for item in results if not item.reused_start),
        "taps": sum(1 for item in results for rec in item.records if rec.step.action in {"tap", "type", "scroll", "back", "launch"}),
    }


def build_report(results: list[RunResult], *, table_path: str, device: str, package: str,
                 provider_name: str, warnings: list[str], verified: list[str], paper: list[str],
                 order_notes: list[str] | None = None) -> dict:
    totals = summarize(results)
    return {
        "schema_version": "0.2.0",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "table": table_path,
        "package": package,
        "device": device,
        "provider": provider_name,
        "totals": totals,
        "headline": (f"通过 {totals['passed']} / 失败 {totals['failed_product']} / 需人工 {totals['uncertain']}"
                     f"（本地判定 {totals['locally_judged']} 行；另有模型判 {totals['model_graded_rows']} 行、"
                     f"留人工 {totals['human_rows']} 行、工具问题 {totals['automation_rows']} 行）"),
        "rows": [to_dict(item) for item in results],
        "warnings": warnings,
        "order_notes": order_notes or [],
        "verification": {"已在本机验证": verified, "写完未验证": paper},
    }


def write_json(report: dict, path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def write_html(report: dict, path: Path) -> None:
    rows_html = []
    for row in report["rows"]:
        status = row["status"]
        label, color = BADGE.get(status, (status, "#374151"))
        steps = "".join(
            f"<li><b>{html.escape(rec['step']['label'])}</b> — {html.escape(rec['reason'])}"
            f"<span class=muted>｜屏 {html.escape(rec['frame_label'])}｜候选 {rec['candidate_count']}</span>"
            f"{_candidates(rec['candidates'])}</li>"
            for rec in row["records"])
        checks = "".join(
            f"<tr><td>{html.escape(c['subject'])}</td><td>{html.escape(c['expected'])}</td>"
            f"<td>{html.escape(c['actual'])}</td><td>{_status(c['status'])}</td>"
            f"<td>{html.escape({'local':'本地','model':'模型判','human':'人工'}[c['verdict_source']])}</td></tr>"
            for c in row["checks"])
        plan_steps = row["plan"]["steps"] if row.get("plan") else []
        plan_line = " → ".join(html.escape(item["label"]) for item in plan_steps) or "（没有生成计划）"
        rows_html.append(f"""
<details class="row">
  <summary><span class="badge" style="background:{color}">{label}</span>
    <b>{html.escape(row['request']['request_id'])}</b> {html.escape(row['request']['title'])}
    <span class=muted>｜调用 {row['llm_calls']} 次｜修正 {row['repairs']} 次｜{'接上一屏' if row.get('reused_start') else '复位重进'}</span></summary>
  <p><b>表里原文：</b>{html.escape(row['request']['expected_text'] or '（空）')}</p>
  <p><b>结论依据：</b>{html.escape(row['reason'])}</p>
  {'<p class=muted><b>接屏说明：</b>' + html.escape(row['reuse_note']) + '</p>' if row.get('reuse_note') else ''}
  <p><b>本次走位：</b><code>{plan_line}</code></p>
  <p><b>到屏校验：</b>{html.escape(' / '.join(row['plan']['page_signature']) if row.get('plan') and row['plan']['page_signature'] else '（计划没给页面特征）')}</p>
  <ol class=steps>{steps}</ol>
  <table class=checks><tr><th>判定项</th><th>期望</th><th>实际</th><th>结果</th><th>来源</th></tr>{checks}</table>
</details>""")

    totals = report["totals"]
    reuse_line = (f"<p class=muted>本表按目标页分组跑：复位重进的 {totals['reset_rows']} 行，"
                  f"接着上一项的屏直接判的 {totals['reused_rows']} 行；合计 {totals['taps']} 次界面操作。"
                  f"接屏跑不通的行会复位重跑，白花的次数写在行里。</p>")
    order_line = f"<p class=muted><b>执行顺序：</b>{html.escape('；'.join(report.get('order_notes', [])))}</p>" if report.get("order_notes") else ""
    body = f"""<!doctype html><html lang=zh-CN><meta charset=utf-8>
<title>点检报告</title>
<style>
body{{font:14px/1.6 -apple-system,"Segoe UI",sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#1f2328}}
h1{{font-size:20px}} .meta{{background:#f6f8fa;padding:12px 16px;border-radius:8px}}
.badge{{color:#fff;padding:1px 8px;border-radius:10px;font-size:12px;margin-right:8px}}
.muted{{color:#656d76;font-size:12px}} code{{background:#f6f8fa;padding:1px 4px;border-radius:4px}}
details.row{{border:1px solid #d0d7de;border-radius:8px;margin:8px 0;padding:6px 12px}}
summary{{cursor:pointer}} table.checks{{border-collapse:collapse;margin:8px 0;width:100%}}
table.checks td,table.checks th{{border:1px solid #d0d7de;padding:4px 8px;font-size:13px;text-align:left}}
ol.steps li{{margin:2px 0}} .warn{{color:#9a6700}} .paper{{color:#5b21b6}}
</style>
<h1>自动化点检报告</h1>
<div class=meta>
  <p><b>{html.escape(report['headline'])}</b></p>
  <p class=muted>表：{html.escape(report['table'])} ｜ 包名：{html.escape(report['package'] or '未指定')}
     ｜ 设备：{html.escape(report['device'])} ｜ 模型通道：{html.escape(report['provider'])}
     ｜ 生成：{html.escape(report['generated_at'])} ｜ 通过率 {totals['pass_rate_note']}</p>
  <p class=muted>合计模型调用 {totals['llm_calls']} 次，中途修正 {totals['repairs']} 次</p>
  {reuse_line}
  {order_line}
  <p class=muted>通过率只统计本地判定：模型判的 {totals['model_graded_rows']} 行、留人工的 {totals['human_rows']} 行不计入通过率；
     工具自身走不通的 {totals['automation_rows']} 行也不算产品失败。</p>
  <p class=paper><b>写完未验证：</b>{html.escape('；'.join(report['verification']['写完未验证']) or '无')}</p>
  <p><b>已在本机验证：</b>{html.escape('；'.join(report['verification']['已在本机验证']) or '无')}</p>
  {'<p class=warn>' + html.escape('；'.join(report['warnings'])) + '</p>' if report['warnings'] else ''}
</div>
{''.join(rows_html)}
</html>"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(body, encoding="utf-8")


def _candidates(items: list[str]) -> str:
    if len(items) < 2:
        return ""
    shown = " ; ".join(html.escape(item) for item in items[:4])
    return f"<div class=muted>候选：{shown}</div>"


def _status(value: str) -> str:
    label, color = BADGE.get(value, (value, "#374151"))
    return f'<span class="badge" style="background:{color}">{label}</span>'
