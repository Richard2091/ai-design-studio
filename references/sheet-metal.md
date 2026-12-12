# 钣金件：设计、出图、检查

**什么时候读**：用户要做折弯钣金件（机箱盖、支架、安装板、护罩），或给了钣金 STEP 要查可制造性。
**规则包 / 工具**：`standards/sheet-metal.yaml`；`cadkit.sheetmetal` / `cadkit_cli.py unfold`（展开计算、K 因子查表、成型/展开建模与清单导出）；`check.py sheet-metal`（清单检查）、`holes`、`radius`；出图读 `drawing.md`。示范脚本见 `assets/examples/sheet_metal_bracket_example.py`。

## 输入

必问：用途和装配关系、外形最大尺寸、材料（SPCC / 不锈钢 / 铝，没说写待确认）、板厚（没说用规则包常用厚度系列并标"假设"）、数量、表面处理（没说待确认）。

## 步骤

1. **确认表**：外形、板厚、折弯位置和角度、孔位与孔径、安装要求，每项标已确认 / 假设，用户确认再建模。**停**。
2. **展开计算与建模**：使用 `cadkit.sheetmetal`（K 因子从 `standards/sheet-metal.yaml` 查表，代码不写死数值；K 因子若为用户未指定的假设值，需在证据和图纸技术要求中标明）：
   - 命令行快速算展开与折弯线位置：`python scripts/cadkit_cli.py unfold --thickness 2.0 --segments 35,80,35 --angles 90,90 --radii 2.0 --mode outside --json 展开证据.json`（`--radii` 只给一个值时各道折弯共用；`--mode outside` 表示边长按外形尺寸给，`tangent` 表示按直边净长给；`--k` 可显式指定 K 因子）
   - 脚本建模用 `SheetPart(material="SPCC", thickness=2.0, width=50, segments=[35, 80, 35], bends=[{"id": "B1", "angle": 90, "inner_radius": 2.0}, ...], holes=[{"id": "H1", "segment": 0, "pos": 15, "y": 0, "diameter": 6.5}], dimension_mode="outside")`：一次生成成型三维体 `build_3d()`、展开平板 `build_flat()`、折弯线坐标 `bend_lines()` 以及工艺检查清单 `to_manifest()`；`holes` 里的圆孔会同时打在成型体和展开板上，缺口等其他特征按需求再做布尔切除。
   - 多向非直链折弯（如带侧翼的四边盒体）可用 `bend_allowance` / `unfold_chain` 分向计算后配合 build123d 建模。
3. **写钣金清单 JSON**（可直接由 `SheetPart.to_manifest()` 导出并补充孔特征）：`thickness`、`material`、`bends`（`inner_radius`、`angle`、`flange`、`relief`）、`holes`（`diameter`、`to_bend`、`to_edge`、`to_hole`）。数字必须从建模参数或 `inspect` 测量来，不手抄。
4. **检查**：
   - `check.py sheet-metal 清单.json --pack sheet-metal --json 钣金检查.json`
   - 对成型 STEP 另跑 `check.py holes 零件.stp --pack sheet-metal --wall <板厚>`、`check.py radius ...`
5. **出图**：读 `drawing.md`。钣金图要有：成型视图、展开图（展开总长加括号标参考尺寸并注明 K 因子假设，折弯线用细双点画线 `phantom`）、折弯方向/角度/内半径说明、板厚与材料、未注公差（规则包的一般公差，具体等级没给就待确认）。**停**，交付。

## 要停下等用户的点

确认表；板厚/材料/K 因子这类假设；检查出 error 后的改法；图纸交付。

## 交付清单

确认表、成型与展开 STEP、清单 JSON、展开证据 JSON、检查证据 JSON、工程图（PDF/DXF/PNG/网页）、四栏报告。

## 审图与检查要点

板厚是否在常用系列；折弯内半径不小于规则包最小值；翻边高度够折弯模；孔到折弯线、孔边距、孔间距；折弯处有让位槽；展开尺寸和成型尺寸互相对得上；折弯线（细双点画线）与折弯注释齐全；剖面线用金属符号（45°）。
