"""塑胶外壳参数化建模：上壳 + 下壳 + 结构特征，按产品参数 JSON 生成，可直接用于工程图、检查和渲染。

用法：python enclosure.py <产品.json> --out <目录>
产品参数见 assets/parts/蓝牙音箱.json：外形（长宽高、竖向圆角、上下边圆角）、壁厚、拔模角、分模高度、
止口、螺丝柱、加强筋、喇叭网孔、按键孔、USB-C 口、脚垫槽。单位毫米、度。
输出：上壳.step/.stl、下壳.step/.stl、装配.step、零件信息.json（体积、质量、外形，给检查和工程图用）。
坐标：原点在底面中心，X 沿长度、Y 沿宽度（-Y 是正面，喇叭网在这一面）、Z 向上。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from build123d import (Align, Axis, Box, Compound, Cylinder, Plane, Pos, RectangleRounded, Rot, export_step, extrude,
                       fillet, loft)

sys.path.insert(0, str(Path(__file__).resolve().parent))

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

DEFAULTS = {
    "name": "蓝牙音箱外壳", "material": "ABS", "density": 1.05,
    "L": 180.0, "W": 72.0, "H": 78.0,          # 外形长、宽、高
    "corner_r": 16.0,                          # 四个竖向圆角
    "edge_r": 5.0,                             # 顶面、底面边缘圆角
    "wall": 2.0,                               # 壁厚
    "draft": 1.0,                              # 侧壁拔模角（度），上小下大
    "split_z": 26.0,                           # 分模线高度（下壳高度）
    "lip_h": 2.0, "lip_t": 1.0, "lip_gap": 0.1,  # 止口：下壳内侧凸起，上壳对应让位，单边间隙
    "boss_inset_x": 20.0, "boss_inset_y": 13.0,  # 螺丝柱中心离外形边缘的距离
    "boss_od": 5.0, "boss_hole_lower": 2.6, "boss_hole_upper": 1.8,  # 螺丝柱外径、下壳过孔、上壳自攻底孔（ST2.2）
    "cbore_d": 4.6, "cbore_depth": 1.6,        # 下壳底面沉头孔
    "rib_t": 1.0, "rib_h": 6.0,                # 下壳螺丝柱根部加强筋厚、高（高 ≤ 3 倍壁厚）
    "grille": {"type": "round", "centers": [[-42, 0], [42, 0]], "dia": 44.0, "hole": 2.2, "pitch": 3.6, "z": 50.0},
    "buttons": {"dia": 9.0, "xs": [-18, 0, 18], "y": 4.0},  # 顶面按键孔
    "usb": {"w": 9.2, "h": 3.6, "x": 50.0, "z": 12.0},     # 背面 USB-C 口（在下壳）
    "feet": {"dia": 10.0, "depth": 0.8, "inset_x": 22.0, "inset_y": 14.0},
    "driver": {"dia": 40.0, "depth": 16.0},     # 喇叭单元（外购件），装在网孔后面
    "colors": {"upper": "#ECE9E3", "lower": "#3A3D42", "button": "#9A9EA5", "driver": "#1C1C1E", "foot": "#2A2A2A"},
}


def load(path: Path) -> dict:
    p = json.loads(json.dumps(DEFAULTS))
    user = json.loads(path.read_text(encoding="utf-8"))
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(p.get(k), dict):
            p[k].update(v)
        else:
            p[k] = v
    return p


def drafted_block(L, W, H, r, edge_r, draft, z0=0.0):
    """带拔模的圆角块：底面 L×W、顶面按拔模角收小，竖向圆角 r，顶底边缘倒圆 edge_r。"""
    dz = H * math.tan(math.radians(draft))
    bottom = Plane.XY.offset(z0) * RectangleRounded(L, W, r)
    top = Plane.XY.offset(z0 + H) * RectangleRounded(L - 2 * dz, W - 2 * dz, max(r - dz, 0.5))
    body = loft([bottom, top])
    if edge_r > 0:
        edges = body.edges().filter_by_position(Axis.Z, z0 + H - 0.01, z0 + H + 0.01) + \
            body.edges().filter_by_position(Axis.Z, z0 - 0.01, z0 + 0.01)
        body = fillet(edges, radius=edge_r)
    return body


def wall_y(p, z, outer=True):
    """某高度处正面（-Y）外壁或内壁的 y 坐标（考虑拔模）。"""
    dz = z * math.tan(math.radians(p["draft"]))
    y = -(p["W"] / 2 - dz)
    return y if outer else y + p["wall"]


def build(p: dict):
    L, W, H, t = p["L"], p["W"], p["H"], p["wall"]
    outer = drafted_block(L, W, H, p["corner_r"], p["edge_r"], p["draft"])
    inner = drafted_block(L - 2 * t, W - 2 * t, H - 2 * t, p["corner_r"] - t, max(p["edge_r"] - t, 0.5), p["draft"], z0=t)
    shell = outer - inner

    zs = p["split_z"]
    big = 4 * max(L, W, H)
    lower = shell & Pos(0, 0, zs - big / 2) * Box(big, big, big)
    upper = shell & Pos(0, 0, zs + big / 2) * Box(big, big, big)

    # 止口：下壳内壁一圈向上凸起，上壳内侧让位（单边留间隙）
    dz = zs * math.tan(math.radians(p["draft"]))
    Li, Wi, ri = L - 2 * t - 2 * dz, W - 2 * t - 2 * dz, p["corner_r"] - t - dz
    lt, lh, gap = p["lip_t"], p["lip_h"], p["lip_gap"]
    ring_out = Plane.XY.offset(zs) * RectangleRounded(Li + 2 * lt, Wi + 2 * lt, ri + lt)
    ring_in = Plane.XY.offset(zs) * RectangleRounded(Li, Wi, ri)
    lip = extrude(ring_out, amount=lh) - extrude(ring_in, amount=lh)
    lower = lower + lip
    groove = Plane.XY.offset(zs - 0.01) * RectangleRounded(Li + 2 * (lt + gap), Wi + 2 * (lt + gap), ri + lt + gap)
    upper = upper - extrude(groove, amount=lh + gap + 0.01)

    # 螺丝柱：下壳从底板到分模线（过孔 + 底面沉头），上壳从顶板向下到分模线（自攻底孔）
    bx, by = L / 2 - p["boss_inset_x"], W / 2 - p["boss_inset_y"]
    od = p["boss_od"]
    for sx in (-1, 1):
        for sy in (-1, 1):
            cx, cy = sx * bx, sy * by
            lb = Pos(cx, cy, t - 0.5) * Cylinder(od / 2, zs - t + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
            # 加强筋：沿 X、Y 方向把螺丝柱连到侧壁
            ribs = Pos(cx + sx * (L / 2 - bx) / 2, cy, t - 0.5) * Box(L / 2 - bx, p["rib_t"], p["rib_h"],
                                                                     align=(Align.CENTER, Align.CENTER, Align.MIN))
            ribs += Pos(cx, cy + sy * (W / 2 - by) / 2, t - 0.5) * Box(p["rib_t"], W / 2 - by, p["rib_h"],
                                                                      align=(Align.CENTER, Align.CENTER, Align.MIN))
            lower = lower + ((lb + ribs) & outer)  # 筋只保留在外形内
            lower = lower - Pos(cx, cy, -1) * Cylinder(p["boss_hole_lower"] / 2, zs + 2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            lower = lower - Pos(cx, cy, -1) * Cylinder(p["cbore_d"] / 2, p["cbore_depth"] + 1, align=(Align.CENTER, Align.CENTER, Align.MIN))
            ub = Pos(cx, cy, zs + gap) * Cylinder(od / 2, H - t - zs - gap + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
            # 上壳螺丝柱又细又长（高径比远超 5），用两条全高加强筋连到侧壁，防止歪斜和断裂
            # 筋从止口上方开始，避开下壳止口（2026-12-11 检查发现筋伸到分模线会和止口干涉 15 mm³）
            rz = zs + lh + gap + 0.5
            uh = H - t - rz + 0.5
            uribs = Pos(cx + sx * (L / 2 - bx) / 2, cy, rz) * Box(L / 2 - bx, p["rib_t"], uh,
                                                                 align=(Align.CENTER, Align.CENTER, Align.MIN))
            uribs += Pos(cx, cy + sy * (W / 2 - by) / 2, rz) * Box(p["rib_t"], W / 2 - by, uh,
                                                                  align=(Align.CENTER, Align.CENTER, Align.MIN))
            upper = upper + ((ub + uribs) & outer)
            upper = upper - Pos(cx, cy, zs) * Cylinder(p["boss_hole_upper"] / 2, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))

    # 正面喇叭网：两个圆形区域内的六角排布小孔，打穿上壳正面
    g = p["grille"]
    holes = []
    rows = int(g["dia"] / (g["pitch"] * 0.866)) + 2
    cols = int(g["dia"] / g["pitch"]) + 2
    for gx, _ in g["centers"]:
        for i in range(-rows, rows + 1):
            for j in range(-cols, cols + 1):
                hx = gx + (j + (0.5 if i % 2 else 0)) * g["pitch"]
                hz = g["z"] + i * g["pitch"] * 0.866
                if (hx - gx) ** 2 + (hz - g["z"]) ** 2 <= (g["dia"] / 2 - g["hole"]) ** 2:
                    holes.append(Pos(hx, wall_y(p, hz) - 2, hz) * (Rot(-90, 0, 0) * Cylinder(g["hole"] / 2, t + 6,
                                                                   align=(Align.CENTER, Align.CENTER, Align.MIN))))
    if holes:  # 网孔区可以跨过分模线：上壳、下壳都开（不跨时下壳那部分切不到任何东西）
        cutter = Compound(children=holes)
        upper = upper - cutter
        lower = lower - cutter

    # 顶面按键孔
    bt = p["buttons"]
    for x in bt["xs"]:
        upper = upper - Pos(x, bt["y"], H - t - 2) * Cylinder(bt["dia"] / 2, t + 6, align=(Align.CENTER, Align.CENTER, Align.MIN))

    # 背面 USB-C 口（在下壳）
    u = p["usb"]
    # 切割体从背面外侧往里（-Y）穿过后壁（2026-12-11 实测：方向写反时切割体朝外，USB 口根本没打出来）
    slot = Plane.XZ.offset(-(W / 2) - 2) * Pos(u["x"], u["z"]) * RectangleRounded(u["w"], u["h"], u["h"] / 2 - 0.01)
    lower = lower - extrude(slot, amount=t + 6, dir=(0, -1, 0))

    # 底面脚垫槽：背面先加一圈局部加厚，挖槽后底板仍保持原壁厚（2026-12-11 检查发现只挖槽会薄到 1.2 mm）
    f = p["feet"]
    for sx in (-1, 1):
        for sy in (-1, 1):
            fx, fy = sx * (L / 2 - f["inset_x"]), sy * (W / 2 - f["inset_y"])
            lower = lower + Pos(fx, fy, t - 0.01) * Cylinder(f["dia"] / 2 + 2, f["depth"] + 0.01,
                                                             align=(Align.CENTER, Align.CENTER, Align.MIN))
            lower = lower - Pos(fx, fy, -1) * Cylinder(f["dia"] / 2, f["depth"] + 1, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return upper, lower, len(holes)


def inner_parts(p: dict):
    """装配里的其他零件：喇叭单元（外购）、按键帽（TPU）、橡胶脚垫。返回 [(名称, 材质, 颜色键, 实体)]。"""
    from build123d import Cone
    L, W, H, t = p["L"], p["W"], p["H"], p["wall"]
    out = []
    dv, g = p["driver"], p["grille"]
    for i, (gx, _) in enumerate(g["centers"], 1):
        y0 = wall_y(p, g["z"], outer=False) + 0.2  # 贴住正面内壁，网孔里能看到黑色喇叭
        rim = Pos(gx, y0, g["z"]) * (Rot(-90, 0, 0) * Cylinder(dv["dia"] / 2, 3, align=(Align.CENTER, Align.CENTER, Align.MIN)))
        cone = Pos(gx, y0 + 3, g["z"]) * (Rot(-90, 0, 0) * Cone(dv["dia"] / 2 - 3, dv["dia"] / 5, dv["depth"] - 3,
                                                              align=(Align.CENTER, Align.CENTER, Align.MIN)))
        out.append((f"喇叭单元{i}", "rubber", "driver", rim + cone))
    bt = p["buttons"]
    for i, x in enumerate(bt["xs"], 1):
        cap = Pos(x, bt["y"], H - t - 1.5) * Cylinder(bt["dia"] / 2 - 0.25, t + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN))  # 凸出顶面约 2.5 mm
        flange = Pos(x, bt["y"], H - t - 2.5) * Cylinder(bt["dia"] / 2 + 1.5, 1.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
        out.append((f"按键帽{i}", "plastic", "button", fillet((cap + flange).edges().group_by(Axis.Z)[-1], 0.8)))
    f = p["feet"]
    for sx in (-1, 1):
        for sy in (-1, 1):
            out.append((f"脚垫", "rubber", "foot", Pos(sx * (L / 2 - f["inset_x"]), sy * (W / 2 - f["inset_y"]), -0.6) *
                        Cylinder(f["dia"] / 2 - 0.2, f["depth"] + 0.6, align=(Align.CENTER, Align.CENTER, Align.MIN))))
    return out


CLAY = {"upper": "#C9C6C0", "lower": "#B5B1AA", "button": "#A8A49D", "driver": "#8E8A84", "foot": "#8E8A84"}


def export_glbs(p: dict, upper, lower, out: Path, plain: bool = False) -> None:
    """组装和爆炸两个 GLB（带颜色和材质名），给网页预览和 Blender 渲染。plain=True 出白模（环节二用，只看形状）。"""
    from shop_3d import export_glb
    c = CLAY if plain else p["colors"]
    base = [(c["upper"], "plastic", "上壳", upper, "upper"), (c["lower"], "plastic", "下壳", lower, "lower")]
    base += [(c[key], mat, name, solid, key) for name, mat, key, solid in inner_parts(p)]
    export_glb(base, out / "装配.glb")
    # 网页预览专用：网孔多，圆孔分段少一点，文件小、手机打开快（渲染仍用上面的精细版）
    export_glb(base, out / "装配_网页.glb", ang=0.5, tol=0.25)
    lift = p["H"] * 0.75
    moves = {"upper": (0, 0, lift), "button": (0, 0, lift * 1.3), "driver": (0, -p["W"] * 0.7, lift * 0.45),
             "foot": (0, 0, -p["H"] * 0.35), "lower": (0, 0, 0)}
    exploded = [(col, mat, name, Pos(*moves[key]) * solid, key) for col, mat, name, solid, key in base]
    export_glb(exploded, out / "爆炸.glb")


def export_stl_safe(part, path: Path) -> None:
    """build123d 的 export_stl 在 Windows 中文路径下会写出乱码文件名，改由 trimesh 写。"""
    import trimesh
    verts, tris = part.tessellate(0.05, 0.2)
    trimesh.Trimesh(vertices=[(v.X, v.Y, v.Z) for v in verts], faces=tris, process=True).export(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("params")
    ap.add_argument("--out", required=True)
    ap.add_argument("--plain", action="store_true", help="GLB 出白模（不上颜色），环节二用")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    p = load(Path(a.params))
    import time
    t0 = time.perf_counter()
    upper, lower, n_holes = build(p)
    info = {"params": p, "grille_holes": n_holes, "seconds": round(time.perf_counter() - t0, 1), "parts": {}}
    for name, part in (("上壳", upper), ("下壳", lower)):
        solids = part.solids()
        bb = part.bounding_box()
        info["parts"][name] = {"solids": len(solids), "valid": part.is_valid, "volume_cm3": round(part.volume / 1000, 2),
                               "mass_g": round(part.volume / 1000 * p["density"], 1),
                               "bbox": [round(v, 2) for v in (bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z)]}
        export_step(part, str(out / f"{name}.step"))
        export_stl_safe(part, out / f"{name}.stl")
    others = inner_parts(p)
    export_step(Compound(children=[upper, lower] + [s for *_, s in others]), str(out / "装配.step"))
    export_glbs(p, upper, lower, out, plain=a.plain)
    info["bom"] = [{"序号": 1, "名称": "上壳", "材料": p["material"], "数量": 1, "来源": "自制（注塑）"},
                   {"序号": 2, "名称": "下壳", "材料": p["material"], "数量": 1, "来源": "自制（注塑）"},
                   {"序号": 3, "名称": "按键帽", "材料": "TPU", "数量": len(p["buttons"]["xs"]), "来源": "自制"},
                   {"序号": 4, "名称": f"喇叭单元 φ{p['driver']['dia']:g}", "材料": "—", "数量": len(p["grille"]["centers"]), "来源": "外购"},
                   {"序号": 5, "名称": "自攻螺丝 ST2.2×8", "材料": "钢", "数量": 4, "来源": "外购（标准件）"},
                   {"序号": 6, "名称": f"橡胶脚垫 φ{p['feet']['dia'] - 0.4:g}", "材料": "硅胶", "数量": 4, "来源": "外购"}]
    (out / "零件信息.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "零件信息.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已导出 上壳/下壳 STEP、STL，装配.step，装配.glb，爆炸.glb；用时 {info['seconds']} 秒；网孔 {n_holes} 个")
    for name, d in info["parts"].items():
        print(f"{name}：{d['solids']} 个实体，{'有效' if d['valid'] else '无效'}，体积 {d['volume_cm3']} cm³，约 {d['mass_g']} 克")
    bad = [n for n, d in info["parts"].items() if d["solids"] != 1 or not d["valid"]]
    if bad:
        print(f"注意：{'、'.join(bad)} 不是单一有效实体，检查参数是否冲突", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
