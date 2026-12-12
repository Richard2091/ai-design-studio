"""3D 店铺：直接读平面布置图用的同一份布局 JSON，拉出墙体、留出门洞，按家具款式建出细节并标上材质。

用法：python shop_3d.py <layout.json> --out <目录> [--wall-h 2800] [--door-h 2100] [--show-h 1200] [--sandbox 50]
输出：店铺预览.html（网页 3D 预览）、店铺.step、店铺.stl、店铺.glb（带颜色和材质名）、
      店铺_展示_墙高1200.glb（墙剖低，给渲染和网页预览）、部件尺寸.csv；加 --sandbox 50 再出 1:50 沙盘 STL
家具款式、高度、配色、材质、自动配椅子的写法见 layout_lib.py 开头和 references/shop-3d.md。
退出码：0 成功；1 模型不完整；2 输入有误。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import trimesh
from build123d import (Align, Box, Circle, Cylinder, Pos, Rectangle, RectangleRounded, Rot, export_step, extrude,
                       fillet)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_lib import expand, facing_center, palette  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

MIN = (Align.MIN, Align.MIN, Align.MIN)
CB = (Align.CENTER, Align.CENTER, Align.MIN)  # 底面居中
OPPOSITE = {"south": "north", "north": "south", "west": "east", "east": "west"}
ANGLE = {"south": 0, "east": 90, "north": 180, "west": -90}  # 局部正面朝 -Y，转到世界朝向
FLOATING = ("pendant_lamp",)
# 白模（环节二）：只看形状，墙、地面、家具用三种灰区分，材质和配色留到环节三
CLAY = {"paint": "#E4E2DD", "floor": "#C9C5BE"}
CLAY_FURNITURE = "#B7B0A5"


def clay(parts):
    return [(CLAY.get(mat, CLAY_FURNITURE), "glass" if mat == "glass" else "default", name, solid, t)
            for color, mat, name, solid, t in parts]  # 本来就悬空的款式：不并进打印用的实体


def box(x, y, z, w, d, h):
    """以左下角 (x, y, z) 为起点的长方体（世界坐标）。"""
    return Pos(x, y, z) * Box(w, d, h, align=MIN)


def lbox(cx, cy, z, w, d, h):
    """以底面中心 (cx, cy, z) 为基准的长方体（局部坐标用）。"""
    return Pos(cx, cy, z) * Box(w, d, h, align=CB)


def cyl(cx, cy, z, r, h):
    return Pos(cx, cy, z) * Cylinder(r, h, align=CB)


def blob(cx, cy, top, r, k=1.4):
    """圆润的团块（树冠、灯罩）：两头倒大圆角的圆柱。不用球体：球的极点三角化会退化，STL 不闭合（2026-12-11 实测）。"""
    b = Cylinder(r, k * r, align=(Align.CENTER, Align.CENTER, Align.MAX))
    return Pos(cx, cy, top) * fillet(b.edges(), radius=min(0.6 * r, 0.45 * k * r))


def oriented(f: dict, front: str):
    """返回 (局部宽, 局部深, 放置函数)。局部坐标：中心在原点，正面朝 -Y；放置函数把局部实体转到世界。"""
    lw, ld = (f["w"], f["d"]) if front in ("south", "north") else (f["d"], f["w"])
    cx, cy = f["x"] + f["w"] / 2, f["y"] + f["d"] / 2
    return lw, ld, lambda s: Pos(cx, cy, 0) * (Rot(0, 0, ANGLE[front]) * s)


def furniture(f: dict, pal: dict, room: dict, wall_h: float, door_h: float):
    """按款式返回 [(颜色, 材质, 部件名, 实体), ...]。"""
    t, x, y, w, d, h = f["type"], f["x"], f["y"], f["w"], f["d"], float(f["h"])
    main, n = f.get("color"), f["name"]
    cx, cy = x + w / 2, y + d / 2
    wood, metal = main or pal["wood"], pal["dark"]

    if t in ("table_square", "table_round"):
        top_t = 30
        if t == "table_round":
            top = cyl(cx, cy, h - top_t, min(w, d) / 2, top_t)
        else:
            top = Pos(cx, cy, h - top_t) * extrude(RectangleRounded(w, d, min(40, min(w, d) / 4)), amount=top_t)
        out = [(wood, "wood", f"{n}·桌面", top)]
        if t == "table_round" or f.get("legs", "pedestal") == "pedestal":  # 单柱金属底座
            base = min(w, d) * 0.6
            out += [(metal, "metal", f"{n}·中柱", cyl(cx, cy, 20, 35, h - top_t - 20)),
                    (metal, "metal", f"{n}·底座", Pos(cx, cy, 0) * extrude(RectangleRounded(base, base, base / 6), amount=20))]
        else:
            for lx in (x + 50, x + w - 50):
                for ly in (y + 50, y + d - 50):
                    out.append((wood, "wood", f"{n}·腿", cyl(lx, ly, 0, 20, h - top_t)))
        return out

    if t == "chair":
        lw, ld, put = oriented(f, f.get("facing", "north"))
        seat_z = 450
        seat = Pos(0, 0, seat_z - 50) * extrude(RectangleRounded(lw - 20, ld - 20, 40), amount=50)
        out = [(f.get("seat_color") or pal["fabric"], "fabric", f"{n}·坐垫", put(seat))]
        for lx in (-lw / 2 + 35, lw / 2 - 35):
            out.append((wood, "wood", f"{n}·前腿", put(cyl(lx, -ld / 2 + 35, 0, 15, seat_z - 50))))
            out.append((wood, "wood", f"{n}·后腿", put(cyl(lx, ld / 2 - 35, 0, 15, seat_z + 140))))
        # 弧形靠背：大圆环截出靠后的一段，向后凸
        rb, tb = lw * 1.1, 25
        band = (Circle(rb) - Circle(rb - tb)).translate((0, ld / 2 - rb))
        band = band & Rectangle(lw - 20, 120).translate((0, ld / 2 - 60))
        back = Pos(0, 0, seat_z + 80) * extrude(band, amount=h - seat_z - 80)
        out.append((wood, "wood", f"{n}·靠背", put(back)))
        return out

    if t == "stool":
        r = min(w, d) / 2
        return [(f.get("seat_color") or pal["fabric"], "fabric", f"{n}·座面", cyl(cx, cy, h - 50, r, 50)),
                (metal, "metal", f"{n}·中柱", cyl(cx, cy, 20, 25, h - 70)),
                (metal, "metal", f"{n}·脚踏", cyl(cx, cy, h * 0.4, r * 0.75, 15)),
                (metal, "metal", f"{n}·底盘", cyl(cx, cy, 0, r * 0.8, 20))]

    if t == "bar_counter":
        lw, ld, put = oriented(f, f.get("front") or facing_center(f, room))
        top_t, kick_h, kick_d, over = 40, 100, 60, 40
        body = lbox(0, 0, kick_h, lw, ld, h - top_t - kick_h)
        # 正面竖向装饰缝：每 300 毫米一道，深 5 毫米
        k = int(lw // 300)
        for i in range(1, k):
            body = body - lbox(-lw / 2 + i * lw / k, -ld / 2, kick_h + 40, 10, 10, h - top_t - kick_h - 80)
        out = [(wood, "wood", f"{n}·柜体", put(body)),
               (metal, "metal", f"{n}·踢脚", put(lbox(0, kick_d / 2, 0, lw, ld - kick_d, kick_h))),
               (pal["top"], "stone", f"{n}·台面", put(lbox(0, -over / 2, h - top_t, lw + 40, ld + over, top_t)))]
        return out

    if t == "display_cabinet":
        lw, ld, put = oriented(f, f.get("front") or facing_center(f, room))
        base_h, post, top_t, g = min(400, h * 0.35), 30, 30, 6
        mid = h - top_t - base_h
        out = [(wood, "wood", f"{n}·底柜", put(lbox(0, 0, 0, lw, ld, base_h))),
               (wood, "wood", f"{n}·顶板", put(lbox(0, 0, h - top_t, lw, ld, top_t)))]
        for px in (-lw / 2 + post / 2, lw / 2 - post / 2):
            for py in (-ld / 2 + post / 2, ld / 2 - post / 2):
                out.append((metal, "metal", f"{n}·立柱", put(lbox(px, py, base_h, post, post, mid))))
        # 四面玻璃（与立柱重叠，保证连成一体）和两层玻璃层板，层板上放点心摆件
        out += [(pal["glass"], "glass", f"{n}·玻璃", put(lbox(0, -ld / 2 + g / 2, base_h, lw, g, mid))),
                (pal["glass"], "glass", f"{n}·玻璃", put(lbox(0, ld / 2 - g / 2, base_h, lw, g, mid))),
                (pal["glass"], "glass", f"{n}·玻璃", put(lbox(-lw / 2 + g / 2, 0, base_h, g, ld, mid))),
                (pal["glass"], "glass", f"{n}·玻璃", put(lbox(lw / 2 - g / 2, 0, base_h, g, ld, mid)))]
        for k in (0, 1, 2):
            z = base_h + mid * k / 3 if k else base_h
            if k:
                out.append((pal["glass"], "glass", f"{n}·层板", put(lbox(0, 0, z, lw, ld, 10))))
            cnt = max(1, int(lw // 250))
            for i in range(cnt):
                px = -lw / 2 + (i + 0.5) * lw / cnt
                out.append((pal["accent"], "ceramic", f"{n}·点心", put(cyl(px, 0, z + (10 if k else 0), min(60, ld / 4), 50))))
        return out

    if t == "shelf":
        lw, ld, put = oriented(f, f.get("front") or facing_center(f, room))
        side_t = 20
        out = [(wood, "wood", f"{n}·侧板", put(lbox(-lw / 2 + side_t / 2, 0, 0, side_t, ld, h))),
               (wood, "wood", f"{n}·侧板", put(lbox(lw / 2 - side_t / 2, 0, 0, side_t, ld, h))),
               (wood, "wood", f"{n}·背板", put(lbox(0, ld / 2 - 5, 0, lw, 10, h)))]
        layers = max(3, int(h // 400))
        for k in range(layers + 1):
            z = min(k * (h - 20) / layers, h - 20)
            out.append((wood, "wood", f"{n}·隔板", put(lbox(0, 0, z, lw, ld, 20))))
            if k < layers:  # 每层摆几件商品
                cnt = max(2, int(lw // 300))
                for i in range(cnt):
                    px = -lw / 2 + (i + 0.5) * lw / cnt
                    color = pal["accent"] if (i + k) % 2 else pal["fabric"]
                    out.append((color, "fabric", f"{n}·商品", put(lbox(px, 0, z + 20, lw / cnt * 0.6, ld * 0.6,
                                                                       (h - 20) / layers * 0.55))))
        return out

    if t == "sofa":
        lw, ld, put = oriented(f, f.get("front") or facing_center(f, room))
        seat_h, back_t, arm = 420, 180, 150
        fab = main or pal["fabric"]
        seat = Pos(0, 0, 0) * extrude(RectangleRounded(lw, ld, 40), amount=seat_h)
        out = [(fab, "fabric", f"{n}·座", put(seat)),
               (fab, "fabric", f"{n}·靠背", put(lbox(0, ld / 2 - back_t / 2, seat_h, lw, back_t, h - seat_h))),
               (fab, "fabric", f"{n}·扶手", put(lbox(-lw / 2 + arm / 2, 0, seat_h, arm, ld, 200))),
               (fab, "fabric", f"{n}·扶手", put(lbox(lw / 2 - arm / 2, 0, seat_h, arm, ld, 200)))]
        return out

    if t == "plant":
        r = min(w, d) / 2
        pot_h = min(400, h * 0.3)
        crown = r * 0.95
        pot = cyl(cx, cy, 0, r * 0.6, pot_h)
        return [(pal["pot"], "ceramic", f"{n}·花盆", pot),
                (pal["dark"], "wood", f"{n}·树干", cyl(cx, cy, pot_h - 10, 18, max(10, h - pot_h - crown * 0.6))),
                (main or pal["green"], "plant", f"{n}·树冠", blob(cx, cy, h, crown)),
                (main or pal["green"], "plant", f"{n}·树冠", blob(cx + crown * 0.45, cy - crown * 0.2, h - crown * 0.55, crown * 0.7))]

    if t == "pendant_lamp":
        if h >= wall_h:  # 墙剖低的展示版没有吊顶，不画吊灯，免得悬空
            return []
        r = min(w, d) / 2
        return [(metal, "metal", f"{n}·吊线", cyl(cx, cy, h + r * 0.5, 4, wall_h - h - r * 0.5)),
                (pal["lamp"], "lamp", f"{n}·灯罩", blob(cx, cy, h + r * 0.7, r, k=0.7))]

    if t == "wall_shelf":
        z = float(f.get("z", 1500))
        if z + 200 > wall_h:  # 展示版墙剖低了，置物架会悬空，不画
            return []
        lw, ld, put = oriented(f, f.get("front") or facing_center(f, room))
        out = [(wood, "wood", f"{n}·隔板", put(lbox(0, 0, z, lw, ld, 30)))]
        for bx in (-lw / 3, lw / 3):
            out.append((metal, "metal", f"{n}·托架", put(lbox(bx, ld / 2 - 10, z - 150, 20, 20, 150))))
        cnt = max(2, int(lw // 200))
        for i in range(cnt):
            px = -lw / 2 + (i + 0.5) * lw / cnt
            out.append((pal["pot"], "ceramic", f"{n}·杯具", put(cyl(px, 0, z + 30, min(40, ld / 3), 90))))
        return out

    if t == "partition":
        return [(main or pal["partition"], "paint", n, box(x, y, 0, w, d, min(h, wall_h)))]
    if t == "sign":
        z = min(float(f.get("z", door_h + 100)), wall_h - h)  # 墙剖低时跟着墙顶往下放，不悬空
        return [(main or pal["sign"], "metal", n, box(x, y, z, w, d, h))]
    return [(wood, "wood", n, box(x, y, float(f.get("z", 0)), w, d, h))]


def build(lay: dict, wall_h: float, door_h: float):
    room, door = lay["room"], lay["door"]
    W, D, T = room["w"], room["d"], room.get("wall", 120)
    pal = palette(lay)
    parts = [(pal["floor"], "floor", "地面", Pos(W / 2, D / 2, -50) * Box(W + 2 * T, D + 2 * T, 100))]
    walls = box(-T, -T, 0, W + 2 * T, D + 2 * T, wall_h) - box(0, 0, -1, W, D, wall_h + 2)
    off, dw = door["offset"], door["width"]
    if door["wall"] in ("south", "north"):
        y0 = -2 * T if door["wall"] == "south" else D - T
        walls = walls - box(off, y0, 0, dw, 3 * T, door_h)
    else:
        x0 = -2 * T if door["wall"] == "west" else W - T
        walls = walls - box(x0, off, 0, 3 * T, dw, door_h)
    parts.append((pal["wall"], "paint", "墙体", walls))
    items = expand(lay)
    for f in items:
        for color, mat, name, solid in furniture(f, pal, room, wall_h, door_h):
            parts.append((color, mat, name, solid, f["type"]))
    return [p if len(p) == 5 else (*p, "") for p in parts], items


def to_mesh(solid, scale=1.0, tol=0.5, ang=0.3) -> trimesh.Trimesh:
    # 先清掉已有网格：几何内核会复用之前更精细的三角化，粗参数不生效（2026-12-11 实测网页预览大小纹丝不动）
    from OCP.BRepTools import BRepTools
    BRepTools.Clean_s(solid.wrapped)
    verts, tris = solid.tessellate(tol, ang)
    return trimesh.Trimesh(vertices=[(v.X * scale, v.Y * scale, v.Z * scale) for v in verts], faces=tris, process=True)


def srgb_to_linear255(c: int) -> int:
    v = c / 255
    return round(255 * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4))


ROUGH = {"metal": 0.35, "stone": 0.3, "glass": 0.05, "ceramic": 0.35, "lamp": 0.6}


def export_glb(parts, path: Path, ang: float = 0.45, tol: float = 2.0) -> None:
    """GLB 按 glTF 规范：单位米、Y 轴朝上、颜色写线性值；材质名写成"材质类型_颜色"，Blender 和网页预览按前缀出质感。
    2026-12-11 实测：不转坐标，Blender 里整个店铺会立起来；颜色直接写屏幕色值会被冲淡发白。"""
    scene = trimesh.Scene()
    for color, mat, name, solid, _ in parts:
        m = to_mesh(solid, 0.001, tol=tol, ang=ang)  # 网页和渲染用，粗一点省体积；打印用的 STL 仍按 0.5 毫米
        r, g, b = (srgb_to_linear255(int(color.lstrip("#")[i:i + 2], 16)) for i in (0, 2, 4))
        m.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            name=f"{mat}_{color.lstrip('#')}", baseColorFactor=[r, g, b, 90 if mat == "glass" else 255],
            metallicFactor=1.0 if mat == "metal" else 0.0, roughnessFactor=ROUGH.get(mat, 0.75),
            alphaMode="BLEND" if mat == "glass" else "OPAQUE"))
        m.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
        scene.add_geometry(m, node_name=name)
    scene.export(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("layout")
    ap.add_argument("--out", required=True)
    ap.add_argument("--wall-h", type=float, default=2800, help="墙高（毫米），默认 2800")
    ap.add_argument("--door-h", type=float, default=2100, help="门洞高（毫米），默认 2100")
    ap.add_argument("--show-h", type=float, default=1200, help="展示版墙高（毫米），默认 1200，用于渲染和网页预览")
    ap.add_argument("--sandbox", type=float, help="再出一份 1:N 桌面沙盘 STL，例如 50")
    ap.add_argument("--plain", action="store_true", help="白模：不上材质和配色（环节二用）")
    ap.add_argument("--glb-only", action="store_true", help="只出带材质的 GLB 和网页预览（环节三用，模型已在环节二检查过）")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        lay = json.loads(Path(a.layout).read_text(encoding="utf-8"))
        b = lay.get("build", {})  # 环节二可在布局里记墙高、门高；命令行没给就用它
        if "--wall-h" not in sys.argv and "wall_h" in b:
            a.wall_h = float(b["wall_h"])
        if "--door-h" not in sys.argv and "door_h" in b:
            a.door_h = float(b["door_h"])
        parts, items = build(lay, a.wall_h, a.door_h)
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        print(f"布局数据有误：{e}", file=sys.stderr)
        return 2

    finish = clay if a.plain else (lambda ps: ps)
    show_glb = out / f"店铺_展示_墙高{a.show_h:g}.glb"
    title = (f"{lay.get('name', '店铺').replace('平面布置图', '')}（{'白模' if a.plain else '材质版'}·展示版，"
             f"墙剖到 {a.show_h / 1000:g} 米，实际墙高 {a.wall_h / 1000:g} 米）")
    if a.glb_only:  # 环节三：几何已在环节二检查过，只换材质和配色
        export_glb(finish(parts), out / "店铺.glb")
        export_glb(finish(build(lay, a.show_h, a.door_h)[0]), show_glb)
        from web_preview import load_meshes, write_3d
        write_3d(load_meshes(show_glb, "#CCCCCC"), out / "店铺预览.html", title)
        print(f"已导出 店铺.glb、{show_glb.name}、店铺预览.html（{'白模' if a.plain else '材质版'}）")
        return 0
    solid_parts = [p for p in parts if p[4] not in FLOATING]
    whole = solid_parts[0][3]
    for p in solid_parts[1:]:
        whole = whole + p[3]
    if not whole.is_valid:
        print("合并后的模型无效，检查家具是否和墙体重叠得很奇怪", file=sys.stderr)
        return 1
    loose = []
    for so in whole.solids()[1:]:  # 有零件没接上：沙盘打印会掉件、STL 也不闭合
        b = so.bounding_box()
        loose.append(f"x {b.min.X:.0f}~{b.max.X:.0f}、y {b.min.Y:.0f}~{b.max.Y:.0f}、z {b.min.Z:.0f}~{b.max.Z:.0f}")
    if loose:
        print(f"注意：有 {len(loose)} 个零件没和店铺接上（只碰到棱或悬空）：" + "；".join(loose))
    export_step(whole, str(out / "店铺.step"))
    to_mesh(whole).export(out / "店铺.stl")  # 不用 build123d 的 export_stl：Windows 中文路径会写出乱码文件名
    export_glb(finish(parts), out / "店铺.glb")
    export_glb(finish(build(lay, a.show_h, a.door_h)[0]), show_glb)
    from web_preview import load_meshes, write_3d
    write_3d(load_meshes(show_glb, "#CCCCCC"), out / "店铺预览.html", title)

    with (out / "部件尺寸.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.writer(fh)
        wr.writerow(["家具", "款式", "宽(mm)", "深(mm)", "高(mm)", "说明"])
        for f in items:
            wr.writerow([f["name"], f["type"], round(f["w"]), round(f["d"]), round(float(f["h"])),
                         f"随{f['parent']}自动配" if f.get("parent") else ""])

    bb = whole.bounding_box().size
    chairs = sum(1 for f in items if f.get("parent"))
    print(f"已导出 店铺.step、店铺.stl、店铺.glb、{show_glb.name}、店铺预览.html；外形 {bb.X:.0f}×{bb.Y:.0f}×{bb.Z:.0f} mm"
          f"（含墙厚和 100 mm 地面）；家具 {len(items) - chairs} 件，自动配椅 {chairs} 把；零件 {len(parts)} 个")
    print(f"网页预览：{out / '店铺预览.html'}（双击用浏览器打开，可旋转缩放）")
    if a.sandbox:
        sb = to_mesh(whole, 1.0 / a.sandbox)
        name = f"沙盘_1比{a.sandbox:g}.stl"
        sb.export(out / name)
        s = sb.bounds[1] - sb.bounds[0]
        wall_mm = lay["room"].get("wall", 120) / a.sandbox
        print(f"已导出 {name}：{s[0]:.0f}×{s[1]:.0f}×{s[2]:.0f} mm，沙盘墙厚 {wall_mm:.1f} mm")
        if wall_mm < 1.2:
            print(f"注意：沙盘墙厚低于 1.2 mm 可能打印不出来，把 JSON 里 room.wall 加大到 {1.2 * a.sandbox:.0f} 以上再出沙盘")
        if any(f["type"] in ("chair", "stool") or (f["type"] == "table_square" and f.get("legs") == "4") for f in items):
            print(f"注意：1:{a.sandbox:g} 沙盘里椅腿、桌腿只有约 {30 / a.sandbox:.1f} 毫米粗，打印容易断；"
                  "沙盘建议去掉 seats 不配椅子，桌子用 \"legs\": \"pedestal\"")
    return 1 if loose else 0


if __name__ == "__main__":
    sys.exit(main())
