"""命令行入口。在这台没有真机和模型 key 的机器上，先跑离线那两条：

    cd pointcheck/inspect
    python cli.py demo
    python cli.py template --out ../点检表模板.csv

等有手机了换成 --device adb --serial <序列号>，有 key 了加 --config model.json。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import runner as runner_mod  # noqa: E402
import table as table_mod  # noqa: E402
from provider import ModelConfig, OpenAiCompatProvider, ScriptedProvider  # noqa: E402
from report import build_report, write_html, write_json  # noqa: E402

HERE = Path(__file__).resolve().parent


def _build_backend(args, out_dir: Path):
    if args.device == "fake":
        from backend import FakeBackend
        fixture = Path(args.fixture) if args.fixture else HERE / "fixtures" / "demo_app.json"
        return FakeBackend(package=args.package, fixture=fixture), str(fixture.name)
    from backend import AdbBackend
    backend = AdbBackend(package=args.package, serial=args.serial or "", adb_path=args.adb_path,
                         artifact_dir=out_dir / "screens")
    return backend, f"adb:{args.serial or '默认设备'}"


def _build_provider(args, out_dir: Path):
    diagnostics: list[dict] = []
    if args.provider == "script":
        script = Path(args.script) if args.script else HERE / "fixtures" / "demo_script.json"
        rules = json.loads(script.read_text(encoding="utf-8"))
        return ScriptedProvider(rules), f"script:{script.name}", diagnostics
    config = ModelConfig.load(Path(args.config)) if args.config else ModelConfig()
    provider = OpenAiCompatProvider(config, diagnostics=diagnostics)
    return provider, f"{config.model}@{config.endpoint}", diagnostics


def cmd_run(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    requests, warnings = table_mod.load_requests(Path(args.table), target_package=args.package)
    if args.only:
        wanted = {item.strip() for item in args.only.split(",")}
        requests = [item for item in requests if item.request_id in wanted]
    if not requests:
        print("表里没有可执行的行", file=sys.stderr)
        return 2

    backend, device_label = _build_backend(args, out_dir)
    provider, provider_label, diagnostics = _build_provider(args, out_dir)
    opts = runner_mod.Options(max_repairs=args.max_repairs, settle_timeout=args.settle_timeout,
                              settle_interval=args.settle_interval, reset_first=not args.no_reset,
                              grade_with_model=not args.no_model_grade,
                              reuse_screen=not args.no_reuse, group_by_page=not args.no_group)
    if args.device == "fake":
        opts.sleeper = lambda _seconds: None

    def show(index: int, total: int, result) -> None:
        mark = "接屏" if result.reused_start else "复位"
        print(f"[{index}/{total}] {result.status:<19} {result.request.request_id} {result.request.title}"
              f"  ({mark}，{result.reason[:56]})")

    results, order_notes = runner_mod.run_rows(requests, backend, provider, opts=opts, on_row=show)

    verified, paper = _honesty(args)
    report = build_report(results, table_path=str(args.table), device=device_label, package=args.package,
                          provider_name=provider_label, warnings=warnings, verified=verified, paper=paper,
                          order_notes=order_notes)
    write_json(report, out_dir / "report.json")
    write_html(report, out_dir / "report.html")
    if diagnostics:
        (out_dir / "http_requests.json").write_text(
            json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(report["headline"])
    totals = report["totals"]
    print(f"复位重进 {totals['reset_rows']} 行，接上一屏直接判 {totals['reused_rows']} 行，"
          f"界面操作共 {totals['taps']} 次；模型调用 {totals['llm_calls']} 次")
    for note in order_notes:
        print(f"· {note}")
    print(f"报告：{out_dir / 'report.html'}")
    return 0


def _honesty(args: argparse.Namespace) -> tuple[list[str], list[str]]:
    verified: list[str] = []
    paper: list[str] = []
    if args.device == "fake":
        verified.append("执行链：规划校验、走位、候选唯一性、本地断言、五态、报告（假设备）")
        paper.append("真机上 uiautomator 树里到底有没有 text/content-desc（AdbBackend 写完未验证）")
        if not args.no_reuse:
            verified.append("同目标页接屏省复位省走位、以及接屏失败后复位重跑（假设备）")
            paper.append("真机上跑完一项后是否还停在同一屏（弹窗、自动刷新会让接屏失效，靠回退兜底）")
    else:
        verified.append("AdbBackend 这次在这台设备上实际跑过")
    if args.provider == "script":
        verified.append("模型响应解析、格式修复、带屏修正的分支（脚本喂的响应）")
        paper.append("真实模型能否产出可用步骤：prompt 质量未验证，因为响应用的是脚本")
    else:
        verified.append("模型通道这次真发过请求（见 http_requests.json）")
        paper.append("prompt 质量只由这次真机结果间接反映，样本很小")
    return verified, paper


def cmd_probe(args: argparse.Namespace) -> int:
    config = ModelConfig.load(Path(args.config))
    diagnostics: list[dict] = []
    provider = OpenAiCompatProvider(config, diagnostics=diagnostics)
    image = Path(args.image) if args.image else None
    try:
        reply = provider.chat(system="只回答 OK。", user_text=args.text, image_path=image)
        print(f"成功：{reply[:200]}")
        code = 0
    except Exception as exc:  # noqa: BLE001 - 探针要把任何失败原样报出来
        print(f"失败：{exc}")
        code = 1
    out = Path(args.out or ".") / "http_requests.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"脱敏诊断：{out}")
    return code


def cmd_template(args: argparse.Namespace) -> int:
    table_mod.write_template(Path(args.out))
    print(f"模板已写到 {args.out}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    args.table = str(HERE / "fixtures" / "demo_table.csv")
    args.package = "com.fake.reader"
    args.device = "fake"
    args.provider = "script"
    args.out = args.out or "out/demo"
    args.only = ""
    args.serial = ""
    args.adb_path = "adb"
    args.fixture = ""
    args.script = ""
    args.max_repairs = 3
    args.settle_timeout = 6.0
    args.settle_interval = 0.4
    args.no_reset = False
    args.no_model_grade = False
    args.no_reuse = False
    args.no_group = False
    return cmd_run(args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pointcheck", description="Android 点检自动化工具（离线骨架）")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="跑一张表")
    run.add_argument("--table", required=True)
    run.add_argument("--package", default="")
    run.add_argument("--device", choices=("fake", "adb"), default="fake")
    run.add_argument("--provider", choices=("script", "openai"), default="script")
    run.add_argument("--fixture", default="")
    run.add_argument("--script", default="")
    run.add_argument("--config", default="")
    run.add_argument("--serial", default="")
    run.add_argument("--adb-path", dest="adb_path", default="adb")
    run.add_argument("--out", default="out/run")
    run.add_argument("--only", default="")
    run.add_argument("--max-repairs", dest="max_repairs", type=int, default=3)
    run.add_argument("--settle-timeout", dest="settle_timeout", type=float, default=6.0)
    run.add_argument("--settle-interval", dest="settle_interval", type=float, default=0.4)
    run.add_argument("--no-reset", dest="no_reset", action="store_true")
    run.add_argument("--no-model-grade", dest="no_model_grade", action="store_true")
    run.add_argument("--no-reuse", dest="no_reuse", action="store_true",
                     help="每行都复位重进（默认：目标页相同的行接着上一屏跑）")
    run.add_argument("--no-group", dest="no_group", action="store_true",
                     help="严格按表里行序跑（默认：同一目标页的行挨着跑）")
    run.set_defaults(func=cmd_run)

    probe = sub.add_parser("probe", help="对模型通道发一次请求，打印脱敏诊断")
    probe.add_argument("--config", required=True)
    probe.add_argument("--text", default="Reply OK.")
    probe.add_argument("--image", default="")
    probe.add_argument("--out", default="out/probe")
    probe.set_defaults(func=cmd_probe)

    tpl = sub.add_parser("template", help="生成点检表模板")
    tpl.add_argument("--out", default="点检表模板.csv")
    tpl.set_defaults(func=cmd_template)

    demo = sub.add_parser("demo", help="假设备 + 脚本模型，离线跑通整链")
    demo.add_argument("--out", default="out/demo")
    demo.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
