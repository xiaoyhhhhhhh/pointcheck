# M1 离线判定雏形

零第三方依赖，只用标准库（`csv` / `xml.etree` / `dataclasses` / `unittest`），所以**不需要 venv、不需要 pip install**，任意 Python 3.10+ 直接跑。
它不 import munk，因此可以在没装 munk 的机器上先回答"她的点检表能不能自动化"这个问题。

## 跑真实点检表

```bash
# 1. 看格式（表头支持中文别名，未知列忽略）
python run.py --init-template my_cases.csv

# 2. 只分析可校验性——不需要设备、不需要观测
python run.py --table 真实点检表.csv --checkability-only --out out/checkability.json

# 3. 带观测做判定（观测 = uiautomator dump 的 .xml，可多帧）
python run.py --table 真实点检表.csv --observation 观测目录 --out out/report.json
python -m unittest discover -s tests -t .
```

观测目录支持按用例覆盖：`观测目录/C004/final.xml` 只给 C004 用，其余用例回退到 `观测目录/*.xml`。

## 关键列

`编号 模块 检查项 操作步骤 预期结果 断言类型 断言目标 期望值 核心 备注`

只有 **预期结果** 是必须的；断言三列是"改造后"才填的。断言类型：
`exists / absent / text_contains / text_equals / state_checked / state_unchecked / is_enabled / is_disabled / count_min / is_navigated / none`。
断言目标支持三种写法：`扫一扫`（匹配可见文本或 content-desc）、`id/login_btn`（resource-id 子串）、`desc/密码`（content-desc 子串）。

## M1 要回答的问题

样例数据（`samples/`，我构造的 9 项）跑出的是 **33% 文字本身即可判定 / 78% 补断言后可判定**。
这个数字在样例上没有意义——它只有在她的真实点检表上跑一遍才算结论，输出物是每条的
`VERIFIABLE / DERIVABLE / UNVERIFIABLE` + 所需证据（ui_tree / screenshot / runtime_log / timing / backend_data / external）+ 改写建议。

`out/report.json` 的字段名与 `munk-ai-full/src/munk/reporting/models.py` 逐字段一致
（PlanRepairReport 16、PlanRepairTotals 7、AcceptanceCriterionCoverage 4、CaseRepairReport 16，已核对），
所以 M2 把它换成上游 pydantic 模型时不需要改结构。
