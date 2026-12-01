# inspect —— 点检工具内核（离线骨架）

一行命令跑通全链，不需要手机也不需要模型 key（用假设备和脚本模型）：

```powershell
cd C:\Users\xiaoyh\Desktop\qoder_space\pointcheck\inspect
python cli.py demo                      # 假 App 六行表 -> out/demo/report.html
python tests/test_offline.py            # 58 条离线回归
python cli.py template --out ../点检表模板.csv
```

有真机之后（只换两处参数）：

```powershell
$env:POINTCHECK_API_KEY = "<key>"       # 或 $env:POINTCHECK_SIGNATURE = "<内网签名>"
python cli.py run --table 你们的点检表.csv --package com.xxx.app `
  --device adb --serial <adb devices 里的序列号> --provider openai --config model.json
```

省时间的开关（默认开）：`--no-group` 严格按表里行序跑，`--no-reuse` 每行都复位重进。
真机上如果发现"跑完一项屏幕自己变了"导致接屏老失败，就加 `--no-reuse`，代价回到每行复位一次。

## 表怎么填

必填三列：`编号 / 点检项 / 预期结果`。其余都可选：

| 列 | 作用 |
|---|---|
| `目标页` | 同一页的行挨着跑、只复位一次；不填就拿 `模块` 的值当分组键。只影响顺序，不影响判定 |
| `断言类型 / 断言目标 / 期望值` | 直接给结构化断言，绕过文字提取；主观行想变成本地判定就填这三列 |
| `操作步骤 / 提示` | 只作为规划提示喂给模型，不是可回放的脚本 |

## 目录

| 文件 | 干什么 |
|---|---|
| `model.py` | 契约与五态：`PASS / FAIL_PRODUCT / BLOCKED_ENVIRONMENT / UNCERTAIN / ERROR_AUTOMATION` |
| `table.py` | 读点检表（列名走别名），每行出一个 `Request` 和行文本指纹 |
| `plan.py` | 规划 prompt、解析模型 JSON、结构/能力/安全校验、带屏修正 prompt |
| `provider.py` | OpenAI 兼容通道（鉴权头可配）、脱敏诊断、离线脚本通道 |
| `backend.py` | 设备层：`AdbBackend`（真机）与 `FakeBackend`（假屏幕）同接口 |
| `ui.py` | uiautomator 树解析、语义定位、候选计数 |
| `runner.py` | 执行循环：复位/接屏 → 现场规划 → 走位 → 中途修正 → 判定；按目标页分组也在这里 |
| `check.py` | 断言只从表里那行原文提取；本地判不了才叫模型看图 |
| `report.py` | `report.json` + 单文件 `report.html` |

## 三条不能松的规则

1. 走位失败（`ERROR_AUTOMATION`）才允许叫模型改步骤；判定失败（`FAIL_PRODUCT`）是结论，直接进报告。
2. 一屏上匹配到多个同名控件就不点，报出来。宁可黄，不能绿错。
3. 断言的预期值必须能在表里那行原文找到字面依据；找不到就标"需人工看"或"模型判"，不许自己编。

第四条是省时间的，不是松规则：接上一屏只省复位和走位，判定一模一样；接不上（页面特征对不上）就复位重跑这一行，白花的调用次数写进报告。

## 接真机之前，先花一分钟验那条唯一能推翻方案的未知

手机连上、开了 USB 调试，停在你要点检的那个 App 页面上，跑：

```powershell
adb devices
adb exec-out uiautomator dump /dev/tty > 一屏树.xml
```

打开 `一屏树.xml` 搜 `text="`：能搜到一批界面文字，方案成立；几乎搜不到（自绘/Flutter/WebView 常见），说明只能改成截图定位，先别急着跑整表。这一步不需要本工具。

## 现在验证到哪、哪里还是纸面的

已在本机验证（假设备 + 脚本模型）：规划 JSON 的校验与拒绝、坐标禁用、走位与候选唯一性、中途带屏修正只改剩余步骤、修正次数上限、本地断言四类（存在/不存在/开关状态/条数）、模型判定单列不进通过率、环境不可用不烧调用、按目标页分组接屏（同表跑三遍判定一致、只有复位与操作次数在降）、接屏失败复位重跑、报告两个文件。

**纸面的，没验证过：**
- 真机上 `uiautomator dump` 出来的树里到底有多少控件带 `text`/`content-desc`——这条不通整案要改。
- 真实模型能否产出可用步骤：上面的响应全是我手写的脚本，prompt 质量等于没测。
- 内网通道能否连通（这台机器连不上，也没配过）。
- 整表耗时：只有 20 用例/209 步的旧基线推算，没有实测。
- 接屏在真机上灵不灵：跑完一项后手机是否还停在同一屏（弹窗、自动刷新会变），失败路径有兜底但没在真机上验过。
