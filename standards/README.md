# 规则包（standards/*.yaml）格式说明

规则包是**数据**：标准里的数值、条款、出处都写在这里，检查器（`scripts/cadkit/*_check.py`）只按键取值，代码里不写死任何标准数字。
同一类图纸的不同标准（如 `gb-drawing.yaml` 与将来的 `iso-drawing.yaml`）用**同一套规则 id**，换包即换标准。
读取和格式校验由 `scripts/cadkit/standards.py` 负责：`load("gb-drawing")` 读 `standards/gb-drawing.yaml`，缺字段、编号重复、引用了不存在的来源都会报 `InputError`。

## 顶层结构

```yaml
pack:                 # 包信息（必填）
  id: gb-drawing      # 与文件名一致
  title: ...
  kind: drawing       # drawing / molding / sheetmetal / machining / printing / layout …
  version: 0.1.0
  updated: "2026-12-12"
tolerances:           # 检查容差（可选）：工程约定，不是标准数值；每项 {value, unit, note}
  length: {value: 0.5, unit: mm, note: ...}
sources:              # 来源表（必填）：编号 → {title, url, accessed, reliability}
  S01: {title: ..., url: ..., accessed: "2026-12-11", reliability: original}
rules:                # 规则列表（必填）
  - id: sheet.frame.margins
    ...
```

`reliability` 取值：`original` 标准原文 / `original_partial` 原文节选 / `original_reprint` 原文转载 / `original_translation` 原文英译 /
`textbook` 正式出版教材或手册 / `teaching` 高校课件 / `website` 专业网站 / `third_party` 第三方工具页 / `vendor_doc` 软件文档 /
`vendor_guide` 加工厂商设计指南（Protolabs、Xometry、HUBS、Formlabs 等）。

## 每条规则的字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 与标准无关的键，如 `sheet.frame.margins`、`text.heights`、`lines.weights.ratio`、`layers.table`、`dimension.angle_text`。检查器发现问题时，证据里的 `code` 就是这个 id |
| `title` | 是 | 中文短名 |
| `standard` | 是 | 标准号 + 年份版本，如 `GB/T 14689-2008`；工程约定写"工程约定（…）" |
| `clause` | 是 | 条款号或表号，如 `表1`、`4.1.3`、`附录A 图A.1` |
| `requirement` | 是 | 要求原意（一句话） |
| `value` | 是 | 取值，任意 YAML 结构（数、表、字典）；没有数值写 `null` |
| `check` | 是 | `auto` 检查器自动查 / `manual` 人工审图 / `planned` 计划实现（先收数值） |
| `severity` | 是 | 违反时的级别：`error` 必须改 / `warning` 要人判断 / `info` 提示 |
| `verified` | 是 | `true`：数值已与标准原文或正式出版教材核对；`false`：未找到确证、来源冲突或只有第三方转载——**待人核对** |
| `sources` | 是 | 来源编号列表（引用 `sources` 表），可为空列表（仅限工程约定或待确认条目） |
| `basis` | 否 | `standard` 标准原文规定 / `derived` 从标准推导 / `convention` 工程约定 / `practice` 厂商设计指南或手册经验值（不是标准条文） |
| `note` | 否 | 补充说明、冲突说明、待核内容 |
| `next_step` | 否 | 不合规时怎么改（检查器原样写进证据的 `next_step`） |
| 其他键 | 否 | 规则特有的附加数据，如 `layers.table` 的 `exempt` |

## 写规则包的纪律

- **不准编造数值**：每个数值都要有 `sources`；查不到确证的写 `verified: false` 并在 `note` 写清楚缺什么。
- 容差、字体文件名、DXF 线型名、ACI 色号这类"标准没写、软件需要"的东西，标 `basis: convention`，放 `tolerances` 或规则的 `note` 里说明。
- 改了数值要同时改 `sources` 和 `pack.updated`。新增规则 id 时，先看已有包有没有同义的键，能复用就复用（换包切换靠同名键）。
- 检查器只执行包里 `check: auto` 的规则；包里没有、或标成 manual/planned 的检查项会跳过，并在证据 `coverage` 里写明"未自动检查"。
  所以 ISO 等新包想启用某项自动检查，就提供同名 id 并写 `check: auto`。

## 工艺规则包（cadkit/check.py 用）的 value 约定

现有工艺包：`injection-molding`（注塑）、`sheet-metal`（钣金）、`cnc-machining`（机加工）、`additive-print`（3D 打印）、`interior-layout`（室内/店铺布局）。
检查器 `scripts/cadkit/check.py` 只按下面的写法取值：

- **长度限值 LimitSpec**：一个数（mm），或映射 `{mm, per_thickness, per_radius, per_diameter, per_depth, at_least}`，
  取值 = `mm + per_thickness·t + per_radius·r + per_diameter·D + per_depth·H`，再与 `at_least` 取大（t 壁厚/板厚、r 折弯内半径、D 孔径、H 型腔深度）；
  `{max_of: [LimitSpec, ...]}` 表示几项取大（如注塑孔边距 max(2t, 2D)）。调用时缺某个变量，该项跳过并在证据里标"假设"。
- **分表**：数值随材料/工艺/场所/机型变化时，规则加 `by: material`（或 `process` / `venue` / `printer` / `material_family`），value 写成 `{键: 值}`；
  可有 `default`（没给键时用它，证据里标"假设"）。`by: material_family` 时规则另给 `families: {材料: 材料族}` 做映射。
  查不到键 → 检查器报"不支持"（UnsupportedError），并提示在包里补数值和来源。
- 范围写 `[最小, 最大]`；角度 deg；长度 mm（布局包也是 mm）。布局包 `tolerances.grid` 是通道分析栅格边长（工程约定）。

