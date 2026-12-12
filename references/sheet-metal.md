# 钣金件：设计、出图、检查

**什么时候读**：用户要做折弯钣金件（机箱盖、支架、安装板、护罩），或给了钣金 STEP 要查可制造性。
**规则包 / 工具**：`standards/sheet-metal.yaml`；`check.py sheet-metal`（清单检查）、`holes`、`radius`；出图读 `drawing.md`。

## 输入

必问：用途和装配关系、外形最大尺寸、材料（SPCC / 不锈钢 / 铝，没说写待确认）、板厚（没说用规则包常用厚度系列并标"假设"）、数量、表面处理（没说待确认）。

## 步骤

1. **确认表**：外形、板厚、折弯位置和角度、孔位与孔径、安装要求，每项标已确认 / 假设，用户确认再建模。**停**。
2. **建模**：现阶段**没有展开工具**，用 build123d 自建折弯件（先建展开板再逐折弯，或直接建成型体再抽壳）。折弯内半径、最小翻边、孔到折弯线距离按规则包取值；展开长度按规则包里 `bend.allowance.formula` 和 `bend.k_factor` 自己算并写进证据（basis=derived，K 因子是假设要标出来）。
3. **写钣金清单 JSON**（格式见 `check.sheet_metal` 文档串）：`thickness`、`material`、`bends`（`inner_radius`、`angle`、`flange`、`relief`）、`holes`（`diameter`、`to_bend`、`to_edge`、`to_hole`）。数字必须从你的建模参数或 `inspect` 测量来，不手抄。
4. **检查**：
   - `check.py sheet-metal 清单.json --pack sheet-metal --json 钣金检查.json`
   - 对成型 STEP 另跑 `check.py holes 零件.stp --pack sheet-metal --wall <板厚>`、`check.py radius ...`
5. **出图**：读 `drawing.md`。钣金图要有：成型视图、展开图（如需，展开尺寸来自你的计算并注明 K 因子假设）、折弯线与折弯方向/角度/内半径说明、板厚与材料、未注公差（规则包的一般公差，具体等级没给就待确认）。**停**，交付。

## 要停下等用户的点

确认表；板厚/材料/K 因子这类假设；检查出 error 后的改法；图纸交付。

## 交付清单

确认表、STEP、清单 JSON、检查证据 JSON、工程图（PDF/DXF/PNG/网页）、展开计算说明、四栏报告。

## 审图与检查要点

板厚是否在常用系列；折弯内半径不小于规则包最小值；翻边高度够折弯模；孔到折弯线、孔边距、孔间距；折弯处有让位槽；展开尺寸和成型尺寸互相对得上；折弯线与折弯注释齐全；剖面线用金属符号（45°）。
