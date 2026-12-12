"""示例：猫咪手机支架（圆角底座 + 后倾背板带猫耳 + 前挡边 + 背后两条支撑筋）。

照这个写法做新物件：参数全部放在 PARAMS，单位毫米；build() 只用参数建模；运行后导出 STEP 和 STL。
用法：python part_example_cat_stand.py --out <目录> [--set 键=值 ...]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from build123d import (Align, Axis, Box, Kind, Plane, Polygon, Rectangle, RectangleRounded, Vector,
                       export_step, extrude, fillet, offset)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def export_stl_safe(part, path: Path) -> None:
    """build123d 的 export_stl 在 Windows 上遇到中文路径会把文件名写成乱码（2026-12-11 实测），
    所以先三角化，再用 trimesh 写文件。"""
    import trimesh
    verts, tris = part.tessellate(0.01, 0.2)
    mesh = trimesh.Trimesh(vertices=[(v.X, v.Y, v.Z) for v in verts], faces=tris, process=True)
    mesh.export(path)


# ===== 参数表（单位：毫米、度）。学员要改尺寸，只改这里或用 --set =====
PARAMS = {
    "base_w": 90.0,     # 底座宽
    "base_d": 75.0,     # 底座深
    "base_t": 8.0,      # 底座厚
    "base_r": 10.0,     # 底座四角圆角
    "plate_w": 80.0,    # 背板宽（要比手机宽，带壳手机一般 72~80）
    "plate_h": 93.0,    # 背板长（斜放，竖直高度约为 长 × cos(倾角)）
    "plate_t": 6.0,     # 背板厚（打印建议 ≥ 3）
    "tilt": 20.0,       # 背板后倾角（与竖直方向夹角）
    "slot": 12.0,       # 手机槽宽（手机加壳的厚度再留 1~2）
    "lip_h": 14.0,      # 前挡边高
    "lip_t": 6.0,       # 前挡边厚
    "ear_w": 20.0,      # 耳朵底宽
    "ear_h": 14.0,      # 耳朵高
    "ear_inset": 6.0,   # 耳朵离背板边缘的距离
    "round_r": 4.0,     # 背板轮廓圆角（耳尖、顶角）
}

NOTES: list[str] = []  # 需要告诉学员的事（例如圆角被调小），最后打印出来


def safe_fillet(edges, radii, what):
    """按顺序试圆角半径。用了比第一个小的半径，必须记进 NOTES 告诉学员，不能悄悄改。"""
    for r in radii:
        try:
            shape = fillet(edges, radius=r)
            if shape.is_valid:
                if r != radii[0]:
                    NOTES.append(f"{what}圆角 {radii[0]:g} mm 做不出来，改用 {r:g} mm")
                return shape
        except Exception:  # noqa: BLE001  OCCT 圆角失败的异常类型不固定，下一个半径再试
            continue
    NOTES.append(f"{what}圆角做不出来，保留直角")
    return None


def build(p: dict):
    # 底座：中心在原点，z 从 0 到 base_t；人坐在 -Y 一侧
    base = extrude(RectangleRounded(p["base_w"], p["base_d"], p["base_r"]), amount=p["base_t"])
    base = safe_fillet(base.edges().filter_by_position(Axis.Z, p["base_t"] - 0.1, 1e4), [1.5, 0.8], "底座上沿") or base

    # 背板：先画 2D 正面轮廓（矩形 + 两只三角耳朵），先缩后扩做统一圆角，再拉伸出厚度
    r = p["round_r"]
    outline = Rectangle(p["plate_w"], p["plate_h"] + r, align=(Align.CENTER, Align.MIN)).translate((0, -r))
    ear_x = p["plate_w"] / 2 - p["ear_inset"] - p["ear_w"] / 2
    for sx in (-1, 1):
        cx = sx * ear_x
        outline += Polygon((cx - p["ear_w"] / 2, p["plate_h"] - 0.01), (cx + p["ear_w"] / 2, p["plate_h"] - 0.01),
                           (cx, p["plate_h"] + p["ear_h"]), align=None)
    outline = offset(offset(outline, amount=-r, kind=Kind.ARC), amount=r, kind=Kind.ARC)
    plate = extrude(Plane.XZ * outline, amount=p["plate_t"], dir=(0, 1, 0))

    # 后倾并放到底座上；按倾角计算位置，保证耳尖不超出底座后沿（防后翻）
    th = math.radians(p["tilt"])
    plate_y = p["base_d"] / 2 - p["plate_t"] * math.cos(th) - (p["plate_h"] + p["ear_h"]) * math.sin(th) - 2.0
    z0 = p["base_t"] - 1.0
    plate = plate.rotate(Axis.X, -p["tilt"]).translate(Vector(0, plate_y, z0))

    # 背后两条三角支撑筋（防根部断裂）
    rib_h = p["plate_h"] * 0.5
    ay = plate_y + p["plate_t"] * math.cos(th)
    by_, bz = ay + rib_h * math.sin(th), z0 - p["plate_t"] * math.sin(th) + rib_h * math.cos(th)
    for rx in (-p["plate_w"] / 4, p["plate_w"] / 4):
        tri = Plane.YZ * Polygon((ay - 1, z0), (by_, bz), (by_, z0), align=None)
        plate += extrude(tri, amount=3.0, both=True).translate(Vector(rx, 0, 0))

    # 前挡边：与背板底部之间留出手机槽，上沿倒圆
    lip = Box(p["plate_w"], p["lip_t"], p["lip_h"] + 1.0, align=(Align.CENTER, Align.MAX, Align.MIN))
    lip = safe_fillet(lip.edges().filter_by_position(Axis.Z, p["lip_h"] + 0.5, 1e4),
                      [p["lip_t"] * 0.45, p["lip_t"] * 0.25], "挡边上沿") or lip
    lip = lip.translate(Vector(0, plate_y - p["slot"], z0))

    # 参数自检：槽要放得下手机，挡边不能伸出底座前沿
    if plate_y - p["slot"] - p["lip_t"] < -p["base_d"] / 2:
        raise ValueError("挡边伸出了底座前沿：加大 base_d，或减小 slot / lip_t / plate_h")
    return base + plate + lip


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    args = ap.parse_args()
    p = dict(PARAMS)
    for kv in args.set:
        k, v = kv.split("=", 1)
        if k not in p:
            print(f"没有这个参数：{k}。可用参数：{'、'.join(p)}", file=sys.stderr)
            return 2
        p[k] = float(v)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        part = build(p)
    except ValueError as e:
        print(f"参数有冲突：{e}", file=sys.stderr)
        return 2
    if len(part.solids()) != 1 or not part.is_valid:
        print(f"模型不是一个完整实体（{len(part.solids())} 块），检查零件是否接上", file=sys.stderr)
        return 1
    export_step(part, str(out / "模型.step"))
    export_stl_safe(part, out / "模型.stl")
    (out / "参数.json").write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
    bb = part.bounding_box().size
    print(f"已导出 模型.step、模型.stl；外形 {bb.X:.1f}×{bb.Y:.1f}×{bb.Z:.1f} mm")
    for n in NOTES:
        print(f"注意：{n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
