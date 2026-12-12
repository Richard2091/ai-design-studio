# 规则包 `verified: false` 条目核对报告（2026-12-12）

本报告汇总全部 7 个规则包（`standards/*.yaml`）的核实状态，并记录本次对照公开权威标准预览/等同采用标准所做的交叉核对结果。

> **核实纪律（遵循 `standards/README.md`）**：
> - 未直接读到受版权保护的官方标准 PDF 全文的条目，一律**保留 `verified: false`**，不冒充“已核原文”。
> - 厂商设计指南（`basis: practice`）与工程约定（`basis: convention`）按来源一致性如实标注，来源之间存在差异的保留 `verified: false` 并写明冲突范围。

## 一、7 个规则包核实状态总览

| 规则包 | 规则总数 | `verified: true` | `verified: false` | 未核实分类（按 `basis`） |
|---|---:|---:|---:|---|
| `gb-drawing.yaml` | 56 | 42 | 14 | `standard` 10、`convention` 4 |
| `iso-drawing.yaml` | 56 | 0 | 56 | `standard` 22、`derived` 24、`convention` 10 |
| `cnc-machining.yaml` | 22 | 11 | 11 | `standard` 9、`derived` 1、`practice` 1 |
| `sheet-metal.yaml` | 25 | 9 | 16 | `practice` 13、`standard` 2、`convention` 1 |
| `injection-molding.yaml` | 39 | 20 | 19 | `practice` 19 |
| `additive-print.yaml` | 18 | 9 | 9 | `practice` 9 |
| `interior-layout.yaml` | 27 | 26 | 1 | `practice` 1 |
| **合计** | **243** | **117** | **126** | `standard` 43、`derived` 25、`practice` 43、`convention` 15 |

## 二、本次交叉核对结论（ISO 制图规则包重点条目）

通过公开标准目录预览（iTeh Standards Preview）、等同采用国家标准（EN ISO / IS 11665 / IS 10713）及权威工程资料，对 `iso-drawing.yaml` 中的核心标准数值进行了交叉复核。

> **注意**：下表"核对结果"来自公开预览页、摘要和等同采用标准的转述，**没有读到 ISO 正式原文**，只能说明"与公开资料不矛盾"，不能作为把条目改成 `verified: true` 的依据。

| 规则 ID | 对应标准 | 规则包当前值 | 公开权威来源交叉核对结果 | 后续建议 |
|---|---|---|---|---|
| `sheet.sizes` | ISO 5457:1999 / ISO 216 | A0~A4 裁切幅面 | **一致**：iTeh ISO 5457:1999 摘要确认采用 ISO 216 A0~A4 | 拿到正式 PDF 全文后可转 `verified: true` |
| `sheet.frame.margins` | ISO 5457:1999 | 左装订边 20，其余三边 10 | **一致**：ISO 5457:1999 明确左 20 mm 归档边、其余三边 10 mm | 拿到正式 PDF 全文后可转 `verified: true` |
| `sheet.frame.line` | ISO 5457:1999 | 连续粗实线 0.7 mm | **一致**：ISO 5457:1999 明确连续 0.7 mm 线宽图框 | 拿到正式 PDF 全文后可转 `verified: true` |
| `sheet.centering_marks` | ISO 5457:1999 | 0.7 mm 粗实线，伸入图框内 10 mm | **一致（起止点需核图例）**：摘要确认 0.7 mm、伸入图框 10 mm，起止边界细节需核 ISO 5457 图例 | 核对正式标准图例后转 `verified: true` |
| `title_block.size` & `title_block.zone_layout` | ISO 7200:2004 | 宽 180 × 高 36 mm（4×9 mm） | **宽度一致**：ISO 7200:2004 最大宽度 180 mm（适配 A4 竖放 210−20−10）；高 36 是本 Skill 的排版取值，是否与标准示例版式一致未核 | 属标准示例派生布局，保持 `basis: derived` |
| `title_block.fields` | ISO 7200:2004 表 1 | 必需栏目检查表 | **发现细节补充**：iTeh `ISO-7200-2004.pdf` 预览及等同采用标准 IS 11665:2009 明确共 **8 项必需栏**（法定所有者、标识号、签发日期、页次、标题、批准人、编制人、文件类型）和 11 项可选栏。**`iso-drawing.yaml` 的 `title_block.fields` 尚未按 8 项更新**（仍按 5 项检查），ISO 7200 版式也还没有"文件类型"栏 | 列入 SKILL.md「后续补充」：`title_block.fields` 增列编制/批准/文件类型，ISO 版式补"文件类型"栏 |
| `scale.series` | ISO 5455:1979 | 放大/缩小 `[1, 2, 5]×10^k`，无第二系列 | **完全一致**：EN ISO 5455:1994 / IS 10713 等同采用原文表逐项一致 | 拿到 ISO 原文后可转 `verified: true` |
| `tolerance.general_linear` | ISO 2768-1:1989 表 1 | f / m / c / v 全部 8 段极限偏差 | **完全一致**：与 ISO 2768-1 表 1 全部数值一致（亦与 GB/T 1804-2000 等同） | 拿到 ISO 原文后可转 `verified: true` |
| `text.heights` / `lines.weights.*` | ISO 3098-1 / ISO 128-20 / 128-24 | √2 字高系列、2:1 粗细线宽组 | **通行值一致**：但 ISO 128-20 样张为扫描件、ISO 3098-1:2015 / ISO 128-2:2022 现行版全文未购得 | 购得现行版全文后逐条转 `verified: true` |

## 三、其余 6 个规则包待核清单摘要

1. **`gb-drawing.yaml`（10 条 `standard` 未核）**：主要集中在 `lines.element_lengths`（GB/T 17450）、`dimension.symbols`、`hatch.nonmetal`、`tolerance.general_linear`（已与教材核对，待核 GB 原文）、`gdt.frame` / `gdt.datum`（GB/T 1182-2018）。
2. **`cnc-machining.yaml`（9 条 `standard` 未核）**：中心孔（GB/T 145）、螺纹退刀槽（GB/T 3）、砂轮越程槽（GB/T 6403.5）、倒角系列（GB/T 6403.4）、粗牙螺纹（GB/T 193/196/197）、平键键槽（GB/T 1095）、常用配合（GB/T 1800.1/1801）、粗糙度系列（GB/T 1031）。数值均来自机械设计手册/公开摘录，待核国标正式文本。
3. **`sheet-metal.yaml`（2 条 `standard` + 13 条 `practice` 未核）**：GB/T 13914/15055（冲压件线性公差缺原表）、GB/T 13915（弯曲角度公差 BT1~BT5 缺原表）；其余 13 条为厂商间存在差异的经验值（如最小折弯半径、K 因子、孔到折弯距、让位槽），规则包 `note` 已记录各家差异与保守取值策略。
4. **`injection-molding.yaml`（19 条 `practice`）、`additive-print.yaml`（9 条 `practice`）、`interior-layout.yaml`（1 条 `practice`）**：全部为厂商指南经验值或来源间存在差异项，不涉及国标强制条款，使用时按实际工厂/设备能力微调即可。
