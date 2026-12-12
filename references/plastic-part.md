# 塑胶（注塑）零件：设计、出图、检查、渲染

**什么时候读**：用户要设计一个注塑塑胶件（音箱、遥控器、充电盒、路由器、小家电外壳等），或给了塑胶件的 STEP/STL 要做可制造性检查。
**规则包 / 工具**：`standards/injection-molding.yaml`；`check.py` 的 wall / draft / radius / holes / molding / clearance / interference；出图读 `drawing.md`；渲染读 `showcase-render.md`。蓝牙音箱只是示例，`scripts/enclosure.py`（圆角长方体上下壳）只是示例模型脚本，别的形状自己用 build123d 建。

## 输入

必问（一次问完，每题给选项和默认值，默认值标"默认"）：做什么产品、放哪用、大概多大、材料（ABS / PC / PP …，没说写待确认）、喜欢的风格颜色、数量级（样件还是量产，决定要不要查拔模）。**不问的不编**：壁厚、公差、表面处理没给就用规则包推荐值并标"假设"。

## 步骤（三个环节，每个都停下）

### 环节一 概念与工程图
1. 出 3 张候选概念图（`gen_image.py product`，见 `reference-image.md`），**让用户选**。图只定样子。
2. 从选中的图估外形尺寸、分模位置、结构特征，列**确认表**（每项标 已确认 / 假设），用户确认后再建模。
3. 建模：用 build123d 写建模脚本放在作品目录；同时导出建模清单 JSON（壁厚、筋、螺丝柱、止口，格式见 `check.molding_features` 文档串）。
4. 出国标 A3 工程图：读 `drawing.md`，合规检查和独立审图都过了再交。
5. **停**：给概念图、工程图 PNG/PDF、网页预览，问"满意回复确认，想改直接说"。

### 环节二 3D 模型与设计检查
对 STEP 逐项跑检查（`--pack injection-molding`，开模方向 `--pull`，默认 +Z；每条都加 `--json`）：

| 要查 | 命令 |
|---|---|
| 壁厚（最小、中位、均匀性） | `check.py wall 零件.stp --pack injection-molding --material ABS [--nominal 2.0]` |
| 拔模角、倒扣 | `check.py draft 零件.stp --pack injection-molding --pull 0,0,1 [--texture-depth 0.05]` |
| 内外圆角 | `check.py radius 零件.stp --pack injection-molding --wall 2.0` |
| 孔、螺丝柱外径与柱壁 | `check.py holes 零件.stp --pack injection-molding --wall 2.0` |
| 筋、柱、止口清单 | `check.py molding 清单.json --pack injection-molding` |
| 上下壳干涉 / 间隙 | `check.py interference 上壳.stp 下壳.stp --pack injection-molding`、`check.py clearance ...` |

另做：功能开孔是否打通（`inspect ray` 沿开孔方向打射线）、整机体积质量（`inspect summary`）。**拔模要对每个零件各自按它的开模方向查**，整体放样后切开的壳体会让下壳内腔反拔模，`draft` 能查出倒扣（见 `pitfalls.md`）。

交付：白模预览（`preview 3d`）、STEP/STL、设计检查表。检查表按 ✓ 合格 / ⚠ 提醒 / ✗ 不合格列，每行带规则 id、实测值、阈值、出处；有 error 必须改模型重跑；warning 写给用户并说明影响（例如"内部柱、筋未拔模：样件无碍，开模前要补"）。**停**，等用户确认。

### 环节三 材质与渲染
读 `showcase-render.md`：配色（按概念图取色）、主图、背面图、爆炸图，可选旋转视频。只改颜色只重跑本环节；改几何回到环节二并重出工程图。

## 常见修改

用户说"更圆润/更薄/加个按键/孔密一点"：改建模脚本的对应参数，重跑环节二，**工程图随之重出**，不要只改一边。孔径不小于规则包最小孔径（打印样件另查 `additive-print`）。

## 要停下等用户的点

概念图选哪张；确认表（尺寸、材料、分模、开孔）；检查有 error 的修改方案；工程图交付；渲染交付。

## 交付清单

概念图（选定）、确认表、工程图（PDF、DXF、PNG、网页）、各检查证据 JSON、设计检查表、STEP/STL/网页 3D、渲染图；报告四栏（已确认/推导/假设/待确认），见 `evidence-and-errors.md`。

## 审图与检查要点

壁厚局部偏薄位置、拔模不足的面和倒扣位置、螺丝柱柱壁与根部是否有筋、止口间隙、开孔是否真通；工程图按 `drawing.md` 的审图清单。塑胶图的剖面线用非金属剖面符号。材料没定时剖面线用通用符号并标待确认。
