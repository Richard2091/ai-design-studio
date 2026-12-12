"""平面布置图：读布局 JSON，生成 DXF、PNG 预览和尺寸复核表。

用法：python floor_plan.py <layout.json> --out <输出目录>
布局 JSON 见 assets/layout_example.json。单位一律毫米，原点在房间内墙西南角，x 向东，y 向北。
退出码：0 复核全部通过；1 有不通过项（文件照常输出，复核表里标"否"）；2 输入有误。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import ezdxf
from ezdxf import units
from ezdxf.addons.drawing import matplotlib as dm
from ezdxf import bbox as ezbbox
from ezdxf.enums import TextEntityAlignment

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_lib import ELEVATED, expand  # noqa: E402  平面图和 3D 店铺共用同一套家具解析（款式、自动配椅子）

sys.stdout.reconfigure(encoding="utf-8")  # Agent 经管道读输出，Windows 默认 GBK 会让中文变乱码
sys.stderr.reconfigure(encoding="utf-8")

LAYERS = {"墙体": 7, "门": 1, "家具": 3, "家具细节": 8, "标注": 5, "文字": 7}
ROUND_TYPES = ("table_round", "plant", "stool")
# ezdxf 自带 EZDXF 标注样式默认 dimlfac=100（按米画、按厘米显示），毫米图纸必须改回 1，否则数字放大 100 倍
DIM_OVERRIDE = {"dimtxt": 150, "dimasz": 120, "dimexo": 60, "dimdec": 0, "dimlfac": 1}


def load(path: Path) -> dict:
    lay = json.loads(path.read_text(encoding="utf-8"))
    room = lay["room"]
    if lay.get("unit", "mm") != "mm":
        raise ValueError("unit 只支持 mm，请先把尺寸换算成毫米")
    for k in ("w", "d"):
        if not 500 <= room[k] <= 100000:
            raise ValueError(f"房间 {k}={room[k]} 不在 500~100000 毫米之间，检查是否把米当成了毫米")
    room.setdefault("wall", 120)
    door = lay["door"]
    if door["wall"] not in ("south", "north", "west", "east"):
        raise ValueError("door.wall 只能是 south/north/west/east")
    return lay


def door_geometry(room: dict, door: dict):
    """返回门洞两端点（内墙线上）、门轴点、门扇打开后的端点，以及门洞朝外的法向。"""
    W, D, off, w = room["w"], room["d"], door["offset"], door["width"]
    if door["wall"] == "south":
        a, b, inward = (off, 0), (off + w, 0), (0, 1)
    elif door["wall"] == "north":
        a, b, inward = (off, D), (off + w, D), (0, -1)
    elif door["wall"] == "west":
        a, b, inward = (0, off), (0, off + w), (1, 0)
    else:
        a, b, inward = (W, off), (W, off + w), (-1, 0)
    hinge = a
    leaf_end = (hinge[0] + inward[0] * w, hinge[1] + inward[1] * w)
    return a, b, hinge, leaf_end, inward


def build(lay: dict, dxf_path: Path) -> None:
    room, door = lay["room"], lay["door"]
    W, D, T = room["w"], room["d"], room["wall"]
    doc = ezdxf.new("R2018", setup=True)
    doc.units = units.MM
    doc.header["$INSUNITS"] = units.MM
    doc.styles.add("CN", font=lay.get("font", "msyh.ttc"))
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    msp = doc.modelspace()

    # 墙：内外两圈，在门洞处断开。墙按逆时针编号：南 0、东 1、北 2、西 3
    a, b, hinge, leaf_end, inward = door_geometry(room, door)
    out = (-inward[0] * T, -inward[1] * T)
    i = ("south", "east", "north", "west").index(door["wall"])
    p1, p2 = (a, b) if i in (0, 1) else (b, a)  # 沿逆时针方向，门洞先到 p1 再到 p2
    for corners, q1, q2 in (
        ([(0, 0), (W, 0), (W, D), (0, D)], p1, p2),
        ([(-T, -T), (W + T, -T), (W + T, D + T), (-T, D + T)],
         (p1[0] + out[0], p1[1] + out[1]), (p2[0] + out[0], p2[1] + out[1])),
    ):
        path = [q2] + [corners[(i + k) % 4] for k in (1, 2, 3, 4)] + [q1]
        msp.add_lwpolyline(path, dxfattribs={"layer": "墙体"})
    for p in (a, b):  # 门洞两侧的墙端线
        msp.add_line(p, (p[0] + out[0], p[1] + out[1]), dxfattribs={"layer": "墙体"})
    msp.add_line(hinge, leaf_end, dxfattribs={"layer": "门"})
    import math
    start = math.degrees(math.atan2(b[1] - hinge[1], b[0] - hinge[0]))
    end = math.degrees(math.atan2(leaf_end[1] - hinge[1], leaf_end[0] - hinge[0]))
    if (end - start) % 360 > 180:
        start, end = end, start
    msp.add_arc(hinge, door["width"], start, end, dxfattribs={"layer": "门"})

    # 每件家具在"家具"图层只画一个主轮廓（复核按顺序对照），细节画在"家具细节"图层
    for f in expand(lay):
        x, y, w, d = f["x"], f["y"], f["w"], f["d"]
        if f["type"] in ELEVATED:  # 吊灯、墙面置物架：细线画出位置，标注名称
            if f["type"] == "pendant_lamp":
                msp.add_circle((x + w / 2, y + d / 2), min(w, d) / 2, dxfattribs={"layer": "家具细节"})
            else:
                msp.add_lwpolyline([(x, y), (x + w, y), (x + w, y + d), (x, y + d)], close=True,
                                   dxfattribs={"layer": "家具细节"})
            msp.add_text(f["name"], height=min(100, max(w, d) / max(len(f["name"]), 1)),
                         dxfattribs={"layer": "文字", "style": "CN"}).set_placement(
                (x + w / 2, y + d / 2 - min(w, d) * 0.7), align=TextEntityAlignment.MIDDLE_CENTER)
            continue
        if f["type"] in ROUND_TYPES:
            msp.add_circle((x + w / 2, y + d / 2), min(w, d) / 2, dxfattribs={"layer": "家具"})
        else:
            msp.add_lwpolyline([(x, y), (x + w, y), (x + w, y + d), (x, y + d)], close=True,
                               dxfattribs={"layer": "家具"})
        if f["type"] == "chair":  # 椅子画出靠背那条边
            back = {"north": ((x, y + 40), (x + w, y + 40)), "south": ((x, y + d - 40), (x + w, y + d - 40)),
                    "east": ((x + 40, y), (x + 40, y + d)), "west": ((x + w - 40, y), (x + w - 40, y + d))}[f.get("facing", "north")]
            msp.add_line(*back, dxfattribs={"layer": "家具细节"})
            continue
        h = min(150, w / max(len(f["name"]), 1) * 0.9, d * 0.6)
        msp.add_text(f["name"], height=h, dxfattribs={"layer": "文字", "style": "CN"}).set_placement(
            (x + w / 2, y + d / 2), align=TextEntityAlignment.MIDDLE_CENTER)

    # 尺寸标注：数字由几何自动测量，不手写
    dim = {"layer": "标注"}
    msp.add_linear_dim(base=(0, D + T + 500), p1=(0, D), p2=(W, D), dimstyle="EZDXF",
                       override=DIM_OVERRIDE, dxfattribs=dim).render()
    msp.add_linear_dim(base=(-T - 500, 0), p1=(0, 0), p2=(0, D), angle=90, dimstyle="EZDXF",
                       override=DIM_OVERRIDE, dxfattribs=dim).render()
    vertical = door["wall"] in ("west", "east")
    base = (a[0] + out[0] * 2.5, a[1] + out[1] * 2.5)  # 比总尺寸线靠里，避免北墙、西墙的门宽标注和它重叠
    msp.add_linear_dim(base=base, p1=a, p2=b, angle=90 if vertical else 0, dimstyle="EZDXF",
                       override=DIM_OVERRIDE, dxfattribs=dim).render()
    for f in lay["furniture"]:
        if f.get("dim"):
            msp.add_linear_dim(base=(0, f["y"] - 250), p1=(f["x"], f["y"]), p2=(f["x"] + f["w"], f["y"]),
                               dimstyle="EZDXF", override=DIM_OVERRIDE, dxfattribs=dim).render()

    msp.add_text(f"{lay.get('name', '平面布置图')}  单位：毫米", height=200,
                 dxfattribs={"layer": "文字", "style": "CN"}).set_placement((0, -T - 1100))
    doc.saveas(dxf_path)


def review(lay: dict, dxf_path: Path) -> list[list[str]]:
    """反读 DXF 按图上实际几何和显示文字核对，返回复核表行。"""
    room, door = lay["room"], lay["door"]
    W, D = room["w"], room["d"]
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    rows = [["检查项", "要求", "图上实测", "通过"]]

    def add(name, want, got, ok=None):
        ok = (str(want) == str(got)) if ok is None else ok
        rows.append([name, str(want), str(got), "是" if ok else "否"])

    walls = [[p[:2] for p in e.get_points()] for e in msp.query('LWPOLYLINE[layer=="墙体"]')]
    inner = min(walls, key=lambda ps: max(p[0] for p in ps) - min(p[0] for p in ps))
    add("房间开间(mm)", W, round(max(p[0] for p in inner) - min(p[0] for p in inner)))
    add("房间进深(mm)", D, round(max(p[1] for p in inner) - min(p[1] for p in inner)))

    all_items = expand(lay)
    items = [f for f in all_items if f["type"] not in ELEVATED]
    elevated = [f for f in all_items if f["type"] in ELEVATED]
    furn = list(msp.query('LWPOLYLINE CIRCLE[layer=="家具"]'))
    for f, e in zip(items, furn):
        if f.get("parent"):
            continue  # 自动配的椅子不逐个列尺寸
        ext = ezbbox.extents([e])
        got = f"{round(ext.size.x)}×{round(ext.size.y)}"
        want = f"{f['w']}×{f['d']}" if f["type"] not in ROUND_TYPES else f"{min(f['w'], f['d'])}×{min(f['w'], f['d'])}"
        add(f"{f['name']}尺寸(mm)", want, got)
    chairs = [f for f in items if f.get("parent")]
    if chairs:
        chair_q = 'LINE[layer=="家具细节"]'
        add("自动配椅", f"{len(chairs)} 把", f"{len(list(msp.query(chair_q)))} 把")

    # 家具必须在房间内、互不重叠（招牌挂在外墙上不参与；椅子和自己那张桌子本来就塞在桌下，不算重叠）
    inner_items = [f for f in items if f["type"] != "sign"]
    outside = [f["name"] for f in inner_items + elevated
               if f["x"] < 0 or f["y"] < 0 or f["x"] + f["w"] > W or f["y"] + f["d"] > D]
    add("家具都在房间内", "是", "超出：" + "、".join(outside) if outside else "是", not outside)
    overlaps = []
    fs = inner_items
    for i in range(len(fs)):
        for j in range(i + 1, len(fs)):
            p, q = fs[i], fs[j]
            if p.get("parent") in (q["name"], q.get("parent")) and p.get("parent") or q.get("parent") == p["name"]:
                continue
            if p["x"] < q["x"] + q["w"] and q["x"] < p["x"] + p["w"] and p["y"] < q["y"] + q["d"] and q["y"] < p["y"] + p["d"]:
                overlaps.append(f"{p['name']}与{q['name']}")
    add("家具互不重叠", "是", "重叠：" + "、".join(overlaps) if overlaps else "是", not overlaps)

    # 门扇开启范围（以门轴为圆心、门宽为半径、朝室内的四分之一圆）内不能有家具
    _, _, hinge, _, inward = door_geometry(room, door)
    R = door["width"]
    hit = []
    for f in fs:
        cx = max(f["x"], min(hinge[0], f["x"] + f["w"]))
        cy = max(f["y"], min(hinge[1], f["y"] + f["d"]))
        along = (cx - hinge[0]) * inward[0] + (cy - hinge[1]) * inward[1]
        if ((cx - hinge[0]) ** 2 + (cy - hinge[1]) ** 2) ** 0.5 < R and along >= 0:
            # 只算门所在一侧的家具：家具与门洞方向有重叠
            sx = 1 if door["wall"] in ("south", "north") else 0
            lo = door["offset"]
            span_lo, span_hi = (f["x"], f["x"] + f["w"]) if sx else (f["y"], f["y"] + f["d"])
            if span_hi > lo and span_lo < lo + R:
                hit.append(f["name"])
    add("门扇开启范围内无家具", "是", "冲突：" + "、".join(hit) if hit else "是", not hit)

    # 标注：几何测量值与图上显示文字都要核
    want = [W, D, door["width"]] + [f["w"] for f in fs if f.get("dim")]
    measured = [round(e.get_measurement()) for e in msp.query("DIMENSION")]
    shown = []
    for e in msp.query("DIMENSION"):
        t = [m.plain_text() for m in doc.blocks[e.dxf.geometry].query("MTEXT")]
        shown.append(t[0] if t else "?")
    add("标注测量值", "/".join(map(str, want)), "/".join(map(str, measured)))
    add("标注显示文字", "/".join(map(str, want)), "/".join(shown))
    add("图纸单位", "Millimeters", units.unit_name(doc.header.get("$INSUNITS", 0)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("layout")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        lay = load(Path(args.layout))
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        print(f"输入有误：{e}", file=sys.stderr)
        return 2
    dxf = out / "平面图.dxf"
    build(lay, dxf)
    dm.qsave(ezdxf.readfile(dxf).modelspace(), str(out / "平面图.png"), bg="#FFFFFF", dpi=200)
    from web_preview import write_2d
    write_2d(dxf, out / "平面图预览.html", lay.get("name", "平面布置图"))
    rows = review(lay, dxf)
    with (out / "复核表.csv").open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    for r in rows:
        print(" | ".join(r))
    failed = [r[0] for r in rows[1:] if r[3] == "否"]
    print("复核全部通过" if not failed else f"不通过：{'、'.join(failed)}")
    print(f"网页预览：{out / '平面图预览.html'}（双击用浏览器打开，可缩放拖动）")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
