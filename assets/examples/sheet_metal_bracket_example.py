"""示范案例 1：U 形钣金安装支架（建模 + 展开计算 + 工艺检查 + 国标 A3 工程图含展开图）。

已按第二轮独立审图意见完成全部「必须改」项修正：
- SM-M1：补齐俯视图底板 2×Ø6.5 孔的 X 方向定位尺寸（25）
- SM-M2：补齐左视图翼板 2×Ø6.5 孔的水平定位尺寸（25）与十字中心线
- SM-M3：主视图内圆角标注改为 2×R2 并准确指向内侧 R2 圆弧
- SM-M4：左视图翼孔引线改为从圆外指向圆周，不穿越孔内
- SM-M5：展开图折弯线改用细双点画线（phantom 层，符合 GB/T 4457.4）
- SM-M6：补齐俯视图、左视图、展开图的孔与对称中心线

用法：python assets/examples/sheet_metal_bracket_example.py [--out 输出目录]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from cadkit import check as ck  # noqa: E402
from cadkit.drawing import Drawing  # noqa: E402
from cadkit.evidence import Evidence  # noqa: E402
from cadkit.io import export_step  # noqa: E402
from cadkit.sheetmetal import SheetPart  # noqa: E402


def build_case(out_dir: str | Path, pdf: bool = True) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # 1. 参数化 U 形钣金支架（SPCC, t=2.0, 宽 50, 两翼高 35, 底宽 80, 内圆角 R2.0）
    part = SheetPart(
        material="SPCC",
        thickness=2.0,
        width=50.0,
        segments=[35.0, 80.0, 35.0],
        bends=[
            {"id": "B1", "angle": 90.0, "inner_radius": 2.0},
            {"id": "B2", "angle": 90.0, "inner_radius": 2.0},
        ],
        holes=[
            {"id": "H1", "segment": 0, "pos": 15.0, "y": 0.0, "diameter": 6.5},
            {"id": "H2", "segment": 1, "pos": 25.0, "y": 0.0, "diameter": 6.5},
            {"id": "H3", "segment": 1, "pos": 55.0, "y": 0.0, "diameter": 6.5},
            {"id": "H4", "segment": 2, "pos": 20.0, "y": 0.0, "diameter": 6.5},
        ],
    )

    # 展开计算与证据
    ev_uf = Evidence("sheetmetal.unfold", "0.1.0")
    uf = part.unfold(ev=ev_uf)
    uf_path = ev_uf.write(out / "展开证据.json")

    # 建模与导出 STEP
    solid_raw = part.build_3d()
    from build123d import Axis, Pos
    bb0 = solid_raw.bounding_box()
    solid = Pos(-40.0, 0.0, bb0.max.X) * solid_raw.rotate(Axis.Y, 90.0)
    flat = part.build_flat()

    stp_formed = export_step(solid, out / "U形支架_成型.stp")
    stp_flat = export_step(flat, out / "U形支架_展开.stp")

    # 2. 自动导出钣金清单并运行规则包检查
    manifest = part.to_manifest()
    manifest_path = out / "钣金清单.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    ev_ck = ck.sheet_metal(manifest, "sheet-metal")
    ev_ck.write(out / "钣金检查.json")

    # 3. 出国标 A3 工程图（主视 + 俯视 + 左视 + 展开图 + 技术要求）
    fl = uf["flat_length"]
    b1x = uf["bends"][0]["x_center"]
    b2x = uf["bends"][1]["x_center"]

    # 核算理论重量（SPCC 7.85 g/cm^3）
    mass_kg = round(solid.volume * 7.85e-6, 2)

    dw = Drawing(
        "U形钣金安装支架",
        out,
        standard="gb-drawing",
        model=stp_formed,
        inputs=[(manifest_path, "manifest"), (uf_path, "unfold")],
        material="metal",
        图号="SM-01",
        材料="SPCC t=2",
        重量=f"{mass_kg:.2f}",
        设计="AI 出图",
        审核="待设计确认",
        单位="AI 设计工坊",
    )
    pg = dw.page()
    s = 1.0

    # 主视图（看 U 形开口朝上：X=[-40,40], Z=[0,35]）
    F = pg.view(solid, "front", (105, 195), s)
    F.no_label = True
    F.centerline((0, 0, 0), (0, 0, 35))
    F.dim((-40, 0, 0), (40, 0, 0), offset=-12, expect=80, src="钣金清单.json segments[1]")
    F.dim((40, 0, 0), (40, 0, 35), offset=12, expect=35, src="钣金清单.json segments[0]")
    F.dim((-40, 0, 0), (-40, 0, 2), offset=-10, expect=2, src="钣金清单.json thickness")
    # SM-M3：准确指向左侧内圆角 R2 圆弧（圆心 (-36, 0, 4)，左下 45° 点）
    r2_pt = (-36.0 - 2.0 * math.cos(math.pi / 4), 0.0, 4.0 - 2.0 * math.sin(math.pi / 4))
    F.leader(r2_pt, "2×R2 内圆角", dx=14, dy=16, src="钣金清单.json B1/B2.inner_radius")

    # 俯视图（底板 80×50 + 两处 Ø6.5 孔，孔心 x=-15 和 x=+15）
    T = pg.view(solid, "top", (105, 110), s)
    T.no_label = True
    # SM-M6：整件对称中心线 + 两孔十字中心线
    T.centerline((-40, 0, 0), (40, 0, 0))
    T.centerline((-15, -6, 0), (-15, 6, 0), auto=False)
    T.centerline((15, -6, 0), (15, 6, 0), auto=False)
    T.dim((-40, -25, 0), (-40, 25, 0), offset=-12, expect=50, src="钣金清单.json width")
    # SM-M1：补齐底板孔 X 方向定位尺寸 25 与孔距 30
    T.dim((-40, 0, 0), (-15, 0, 0), offset=-32, expect=25, src="钣金清单.json H2 X定位")
    T.dim((-15, 0, 0), (15, 0, 0), offset=-32, expect=30, src="钣金清单.json H2-H3 孔距")
    T.leader((15, 3.25, 0), "2×Ø6.5 通孔", dx=12, dy=28, src="钣金清单.json H2/H3")

    # 左视图（从左往右看，画在主视右边，显示翼板 50×35 与翼板孔 Ø6.5）
    L = pg.view(solid, "left", (215, 195), s)
    L.no_label = True
    # SM-M2 & SM-M6：补齐翼孔十字中心线与 Y 方向定位尺寸 25
    L.centerline((0, 0, 0), (0, 0, 35))
    L.centerline((0, -8, 20), (0, 8, 20), auto=False)
    L.dim((0, -25, 0), (0, -25, 20), offset=12, expect=20, src="钣金清单.json H1 孔高")
    L.dim((0, -25, 35), (0, 0, 35), offset=10, expect=25, src="钣金清单.json H1 Y定位")
    # SM-M4：引线从圆外右上侧指向圆周，不穿越孔内
    L.leader((0, -2.3, 22.3), "2×Ø6.5 翼孔", dx=24, dy=22, src="钣金清单.json H1/H4")

    # 展开图（SM-S1：与主比例相同不重复标 1:1；SM-M5：折弯线用细双点画线 phantom 层；SM-M6：补齐孔中心线）
    U = pg.view(flat, "top", (240, 128), 1.0, label="展开图")
    U.centerline((0, 0, 2), (fl, 0, 2))
    # 展开图 4 个孔的竖直中心线
    for h in part.holes:
        idx = int(h["segment"])
        sp_seg = uf["segments"][idx]
        hx = float(sp_seg["x_start"]) + float(h["pos"]) - float(sp_seg["left_ossb"])
        U.centerline((hx, -6, 2), (hx, 6, 2), auto=False)
    # SM-M5：两条折弯线用细双点画线（phantom 层）
    for bl in uf["bends"]:
        bx = bl["x_center"]
        p_bot = U.P((bx, -25, 2))
        p_top = U.P((bx, 25, 2))
        pg.msp.add_line((p_bot[0], p_bot[1] - 3), (p_top[0], p_top[1] + 3), dxfattribs={"layer": pg.L("phantom")})
    # SM-S2：展开总长加圆括号作工艺参考尺寸
    U.dim((0, -25, 2), (fl, -25, 2), offset=-12, text="(<>)", expect=round(fl, 2), tol=0.05, src="展开证据.json flat_length")
    U.dim((0, 25, 2), (b1x, 25, 2), offset=10, expect=round(b1x, 2), tol=0.05, src="展开证据.json B1.x_center")
    U.dim((b1x, 25, 2), (b2x, 25, 2), offset=10, expect=round(b2x - b1x, 2), tol=0.05, src="展开证据.json B1-B2")
    U.leader((b1x, -25, 2), "2×向上折弯 90° R2", dx=-46, dy=-12, src="展开证据.json B1/B2")

    # 技术要求（1-based red=(1, 2, 3) 统一标红所有待确认项）
    pg.notes(
        32, 62,
        [
            "材料：SPCC，板厚 t=2 mm；表面处理：待确认。",
            f"展开总长 ({fl:.2f}) mm 按 K=0.38（假设）计算，以工厂折弯表为准。",
            "未注线性尺寸公差按 GB/T 1804-m（待确认）；折弯角 ±1°。",
            "锐边去毛刺，毛刺朝向非外观面；左右两翼孔对称分布。",
        ],
        red=(1, 2, 3),
        src="sheet-metal.yaml / 展开证据.json",
    )

    must = dw.save(pdf=pdf)
    cj = json.loads((out / "合规检查.json").read_text(encoding="utf-8"))
    return {
        "out": str(out),
        "formed_step": str(stp_formed),
        "flat_step": str(stp_flat),
        "flat_length": fl,
        "sheet_metal_errors": [i for i in ev_ck.d["issues"] if i["level"] == "error"],
        "drawing_errors": [i for i in cj["issues"] if i["level"] == "error"],
        "drawing_warnings": [i for i in cj["issues"] if i["level"] == "warning"],
        "save_must_fix": must,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(ROOT / "build" / "case_sheet_metal_bracket"))
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    res = build_case(a.out, pdf=not a.no_pdf)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    ok = not res["sheet_metal_errors"] and not res["drawing_errors"] and not res["save_must_fix"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
