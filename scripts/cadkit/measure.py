"""测量 / 查看原子能力：只量、不判断——标哪些尺寸、画哪些视图由 Agent 自己定。

每个函数返回原有的结果（dict / list，和 step_inspect.py 逐项一致）；另传 ev=Evidence(...) 时，
把每个数字连同"怎么量的"（method）和依据等级（basis）写进证据，图上每个数都能追溯到这里。

  summary(part)                      特征总览：外形、回转面、平面族、圆角、斜孔（三种角度口径）、高度层
  faces(part) / face_info(i, f)      面清单（类型、参数、面积、范围）
  section(part, origin, normal, up)  任意剖面：每段直线（长度、角度）、圆弧（半径、圆心）、样条（三点拟合半径）
  ray(part, point, direction)        射线穿过零件：进出实体的位置，量壁厚、腔深、孔长
  hole_angles / axis_hits            斜孔三种角度口径、孔轴线与孔口表面的交点
  bbox / volume_area / mesh_check    通用：外包框、体积表面积、网格闭合/破边/连通块
"""
from __future__ import annotations

import copy
import math
from collections import Counter, defaultdict

from .evidence import Evidence
from .io import main_axis  # noqa: F401  兼容：step_inspect.main_axis

try:  # OCP 随 build123d 安装；只用网格函数（mesh_check）时允许没有
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_CurveType, GeomAbs_SurfaceType
    ST = GeomAbs_SurfaceType
    CT = GeomAbs_CurveType
except ImportError:  # 缺库时在用到 B-rep 函数处报 DependencyError
    BRepAdaptor_Curve = BRepAdaptor_Surface = ST = CT = None


def _need_occ():
    if ST is None:
        from .io import require
        require("OCP", "build123d（含 OCP 几何内核）")


# ---------- 小工具 ----------
def vec(s: str):
    return tuple(float(x) for x in s.split(","))


def unit(v):
    ln = math.sqrt(sum(c * c for c in v))
    return tuple(c / ln for c in v)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def r4(v):
    return [round(c, 4) for c in v]


def _fmt(v) -> str:
    return ",".join(f"{c:g}" for c in v)


def start_evidence(tool: str, model=None, params: dict | None = None, role: str = "model") -> Evidence:
    """新建一份证据，并登记输入文件（带 sha256）。"""
    ev = Evidence(tool, params=params)
    if model is not None:
        ev.add_input(model, role)
    return ev


# ---------- 面清单 ----------
def _face_raw(i, f) -> dict:
    """面参数的全精度值（不取整），供 summary 内部计算；对外输出用 face_info（只在输出时取整）。"""
    _need_occ()
    a = BRepAdaptor_Surface(f.wrapped)
    t = a.GetType()
    fb = f.bounding_box()
    c = f.center()
    d = {"id": i, "area": f.area, "center": (c.X, c.Y, c.Z),
         "range": [(fb.min.X, fb.min.Y, fb.min.Z), (fb.max.X, fb.max.Y, fb.max.Z)]}
    span = a.LastUParameter() - a.FirstUParameter()
    if t == ST.GeomAbs_Plane:
        n = f.normal_at(c)
        d.update(type="平面", normal=(n.X, n.Y, n.Z), angle_to_z=math.degrees(math.acos(min(1, abs(n.Z)))))
    elif t == ST.GeomAbs_Cylinder:
        cyl = a.Cylinder()
        ax, lo = cyl.Axis().Direction(), cyl.Axis().Location()
        d.update(type="圆柱", r=cyl.Radius(), axis=(ax.X(), ax.Y(), ax.Z()), loc=(lo.X(), lo.Y(), lo.Z()),
                 sweep=math.degrees(span))
    elif t == ST.GeomAbs_Cone:
        cn = a.Cone()
        ax, lo = cn.Axis().Direction(), cn.Axis().Location()
        d.update(type="圆锥", half_angle=math.degrees(abs(cn.SemiAngle())), ref_r=cn.RefRadius(),
                 axis=(ax.X(), ax.Y(), ax.Z()), loc=(lo.X(), lo.Y(), lo.Z()), sweep=math.degrees(span))
    elif t == ST.GeomAbs_Sphere:
        sp = a.Sphere()
        lo = sp.Location()
        d.update(type="球面", r=sp.Radius(), loc=(lo.X(), lo.Y(), lo.Z()))
    elif t == ST.GeomAbs_Torus:
        tr = a.Torus()
        lo = tr.Axis().Location()
        d.update(type="圆环", r_major=tr.MajorRadius(), r_minor=tr.MinorRadius(), loc=(lo.X(), lo.Y(), lo.Z()))
    else:
        d.update(type=str(t).split("_")[-1])
    return d


# 输出取整位数：长度 4 位、角度 3 位、扫掠角 1 位
_ROUND = {"area": 4, "r": 4, "ref_r": 4, "r_major": 4, "r_minor": 4, "half_angle": 3, "angle_to_z": 3, "sweep": 1}


def _round_face(raw: dict) -> dict:
    d = {}
    for k, v in raw.items():
        if k in _ROUND:
            d[k] = round(v, _ROUND[k])
        elif k == "range":
            d[k] = [r4(v[0]), r4(v[1])]
        elif k in ("center", "normal", "axis", "loc"):
            d[k] = r4(v)
        else:
            d[k] = v
    return d


def face_info(i, f):
    return _round_face(_face_raw(i, f))


def faces(part, ev: Evidence | None = None) -> list:
    """全部面清单（不过滤退化面，逐个核对用）。"""
    res = [face_info(i, f) for i, f in enumerate(part.faces())]
    if ev is not None:
        for d in res:
            src = {"face": d["id"]}
            ev.measure(f"面 {d['id']}（{d['type']}）面积", d["area"], "mm2", "OCC 曲面面积积分", source=src)
            if d["type"] in ("圆柱", "球面"):
                ev.measure(f"面 {d['id']}（{d['type']}）半径", d["r"], "mm", f"{d['type']}曲面参数半径", source=src)
            elif d["type"] == "圆锥":
                ev.measure(f"面 {d['id']}（圆锥）半锥角", d["half_angle"], "deg", "圆锥曲面参数半锥角", source=src)
            elif d["type"] == "圆环":
                ev.measure(f"面 {d['id']}（圆环）小半径", d["r_minor"], "mm", "圆环曲面参数小半径", source=src)
            elif d["type"] == "平面":
                ev.measure(f"面 {d['id']}（平面）法线与 Z 轴夹角", d["angle_to_z"], "deg", "面形心处法线与 Z 轴夹角", source=src)
        cnt = Counter(d["type"] for d in res)
        ev.d["summary"] = f"共 {len(res)} 个面：" + "、".join(f"{k} {v}" for k, v in cnt.items())
        ev.d["coverage"] = "列出了模型的全部面（含面积为 0 的退化面）；样条等自由曲面只给类型和面积，不给尺寸参数"
        ev.d["details"] = {"面清单": copy.deepcopy(res)}
    return res


# ---------- 特征总览 ----------
def hole_angles(center, v):
    """斜孔三种角度口径。v 是孔轴方向（已调成朝外）。
    空间倾角：孔轴与水平面的真实夹角；径向截面投影角：投到过主轴和孔心的竖直平面里量的角（侧视截图上量到的就是它）；
    切向角：孔轴水平投影偏离径向的角度。三者关系 tan(投影角) = tan(空间角) / cos(切向角)。"""
    rr = math.hypot(center[0], center[1])
    ru = (center[0] / rr, center[1] / rr) if rr > 1e-6 else (1.0, 0.0)
    h = math.hypot(v[0], v[1])
    spatial = math.degrees(math.atan2(-v[2], h))
    radial = v[0] * ru[0] + v[1] * ru[1]
    projected = math.degrees(math.atan2(-v[2], radial)) if abs(radial) > 1e-9 else 90.0
    tang = math.degrees(math.atan2(ru[0] * v[1] - ru[1] * v[0], ru[0] * v[0] + ru[1] * v[1])) if h > 1e-9 else 0.0
    return round(spatial, 3), round(projected, 3), round(tang, 3)


def summary(part, ev: Evidence | None = None) -> dict:
    bb = part.bounding_box()
    # 全程用全精度值计算，只在写进 out 时取整（长度 4 位、角度 3 位）；分组用的键按输出精度取整，同值的面才合得到一起
    faces = [_face_raw(i, f) for i, f in enumerate(part.faces()) if f.area > 1e-6]  # 去掉面积为 0 的退化面（NX 导出常见）
    out = {"外形": {"X": round(bb.size.X, 4), "Y": round(bb.size.Y, 4), "Z": round(bb.size.Z, 4)},
           "体积_mm3": round(part.volume, 4), "表面积_mm2": round(part.area, 4), "实体数": len(part.solids()),
           "有效": bool(part.is_valid), "面数": len(faces), "面类型统计": dict(Counter(f["type"] for f in faces))}
    # 主轴上的回转面（同直径合并）
    rev = defaultdict(lambda: {"z0": 1e9, "z1": -1e9, "faces": []})
    holes, fillets = [], defaultdict(list)
    for f in faces:
        if f["type"] in ("圆柱", "圆锥"):
            ax, lo = f["axis"], f["loc"]
            on_axis = abs(abs(ax[2]) - 1) < 1e-6 and abs(lo[0]) < 1e-3 and abs(lo[1]) < 1e-3
            if on_axis:
                val = 2 * f["r"] if f["type"] == "圆柱" else f["half_angle"]
                key = (f["type"], round(val, 4 if f["type"] == "圆柱" else 3))
                g = rev[key]
                g["z0"], g["z1"] = min(g["z0"], f["range"][0][2]), max(g["z1"], f["range"][1][2])
                g["faces"].append(f["id"])
                continue
            if f["type"] == "圆柱" and f["sweep"] > 270:
                holes.append(f)
            elif f["type"] == "圆柱":
                fillets[round(f["r"], 4)].append(f["id"])
        elif f["type"] == "球面":
            fillets[round(f["r"], 4)].append(f["id"])
        elif f["type"] == "圆环":
            fillets[round(f["r_minor"], 4)].append(f["id"])
    out["主轴回转面"] = [{"类型": k[0], ("直径" if k[0] == "圆柱" else "半锥角"): k[1],
                     "z范围": [round(v["z0"], 4), round(v["z1"], 4)], "面": v["faces"]}
                    for k, v in sorted(rev.items(), key=lambda kv: -kv[1]["z1"])]
    out["圆角_部分圆柱球面圆环"] = [{"半径": r, "个数": len(ids), "面": ids} for r, ids in sorted(fillets.items())]
    # 斜孔与非主轴整圈圆柱
    hs = []
    faces_by_id = {i: fo for i, fo in enumerate(part.faces())}
    for f in holes:
        v = f["axis"]
        c = f["center"]
        if v[0] * c[0] + v[1] * c[1] < 0:
            v = tuple(-x for x in v)
        sp, pr, tg = hole_angles(c, v)
        # 参考对称面：孔心方位就近取 45° 的整数倍（设计时一般以坐标面为基准量角，2026-12-11 实测某斜孔零件按对称面量角正好为整数度）
        ref = round(math.degrees(math.atan2(c[1], c[0])) / 45) * 45
        rc = (math.cos(math.radians(ref)), math.sin(math.radians(ref)), 0.0)
        sp2, pr2, tg2 = hole_angles(rc, v)
        vz = cross(v, (0, 0, 1))
        lo = f["loc"]  # 用圆柱轴线上的点算偏心；面的形心不一定在轴线上
        off = abs(dot(lo, vz)) / math.sqrt(dot(vz, vz)) if dot(vz, vz) > 1e-12 else math.hypot(lo[0], lo[1])
        # 孔口中心：孔轴线与孔两端所在表面（和孔壁相邻的面）的精确交点。
        # 不用面的形心（不在轴线上，2026-12-11 实测差 0.18），也不用孔口边界点平均（参数不均匀，四个孔算出来不一样）
        ends = axis_hits(part, faces_by_id[f["id"]], f["loc"], v)
        hs.append({"面": f["id"], "直径": round(2 * f["r"], 4), "孔壁形心（不一定在轴线上）": r4(c),
                   "入口中心_轴线与内表面交点": r4(ends[0]) if ends else None,
                   "出口中心_轴线与外表面交点": r4(ends[-1]) if len(ends) > 1 else None,
                   "轴线上一点": r4(f["loc"]), "轴向_朝外": r4(v),
                   "空间倾角_相对水平面向下": sp, "径向截面投影角": pr, "切向角": tg,
                   "参考对称面方位": ref, "切向角_相对对称面": tg2, "投影角_对称面内": pr2,
                   "孔轴到主轴距离": round(off, 4),
                   "孔长_沿轴线": round(math.dist(ends[0], ends[-1]), 4) if len(ends) > 1 else None,
                   "孔壁平均长度": round(f["area"] / (2 * math.pi * f["r"]), 4), "离主轴距离": round(math.hypot(c[0], c[1]), 4)})
    out["孔_非主轴整圈圆柱"] = hs
    # 平面族：按与 Z 轴夹角分组
    fam = defaultdict(list)
    levels = set()
    for f in faces:
        if f["type"] != "平面":
            continue
        if f["angle_to_z"] < 1e-3:
            levels.add(round(f["center"][2], 4))
        fam[(round(f["angle_to_z"], 2), round(abs(dot(f["normal"], f["center"])), 3))].append(f)  # 同角度、同离原点距离的算一组（内外面分开）
    out["水平面高度"] = sorted(levels)
    out["平面族_按法线与Z轴夹角"] = [
        {"法线与Z轴夹角": k[0], "即面与轴线夹角": round(90 - k[0], 3), "平面到原点距离": k[1], "个数": len(v),
         "总面积": round(sum(x["area"] for x in v), 4),
         "z范围": [round(min(x["range"][0][2] for x in v), 4), round(max(x["range"][1][2] for x in v), 4)],
         "法线": [r4(x["normal"]) for x in v], "面": [x["id"] for x in v]}
        for k, v in sorted(fam.items())]
    out["提示"] = ["面与轴线夹角 0.5~5° 的平面族多半是拔模面；离轴距离可推内腔/外形的方形尺寸（对边距 = 2 × 距离，斜面在不同高度不一样，用 section 量）",
                 "孔有三种角度口径，和别人的图纸或需求比对前先确认对方说的是哪一种",
                 "壁厚、腔深、孔长用 ray 量；倒圆弧、刃口轮廓用 section 量"]
    if ev is not None:
        _summary_evidence(out, ev, n_all=len(faces_by_id))
        ev.d["details"] = copy.deepcopy(out)
    return out


def _summary_evidence(out: dict, ev: Evidence, n_all: int) -> None:
    place = "摆正后坐标（主回转轴在原点、底面 z=0）"
    s = out["外形"]
    for ax in ("X", "Y", "Z"):
        ev.measure(f"外形 {ax}", s[ax], "mm", f"{place}的外包框 {ax} 向边长", source={"summary": "外形"})
    ev.measure("体积", out["体积_mm3"], "mm3", "OCC 实体体积积分", source={"summary": "体积_mm3"})
    ev.measure("表面积", out["表面积_mm2"], "mm2", "OCC 全部面面积之和", source={"summary": "表面积_mm2"})
    ev.measure("实体数", out["实体数"], "个", "模型里独立实体（solid）的个数", source={"summary": "实体数"})
    for g in out["主轴回转面"]:
        ids = g["面"]
        src = {"faces": ids, "z范围": g["z范围"]}
        if g["类型"] == "圆柱":
            ev.measure(f"主轴圆柱 Ø{g['直径']:g}", g["直径"], "mm", f"主轴上圆柱面的曲面参数半径 × 2（面 {ids}）", source=src)
        else:
            ev.measure(f"主轴圆锥 半锥角 {g['半锥角']:g}°", g["半锥角"], "deg", f"主轴上圆锥面的曲面参数半锥角（面 {ids}）", source=src)
        ev.measure(f"主轴{g['类型']}（面 {ids[0]} 等）z 范围", g["z范围"], "mm", f"同参数回转面在{place}下的最低/最高 z", source=src)
    for g in out["圆角_部分圆柱球面圆环"]:
        ev.measure(f"圆角 R{g['半径']:g}", g["半径"], "mm",
                   f"不足整圈的圆柱面半径 / 球面半径 / 圆环小半径，同半径 {g['个数']} 个面", source={"faces": g["面"]})
    for z in out["水平面高度"]:
        ev.measure(f"水平面高度 z={z:g}", z, "mm", f"法线平行 Z 轴的平面形心 z（{place}）", source={"summary": "水平面高度"})
    for g in out["平面族_按法线与Z轴夹角"]:
        src = {"faces": g["面"], "z范围": g["z范围"]}
        ev.measure(f"平面族（面 {g['面'][0]} 等 {g['个数']} 个）与轴线夹角", g["即面与轴线夹角"], "deg",
                   "90° − 面形心处法线与 Z 轴夹角", source=src)
        ev.measure(f"平面族（面 {g['面'][0]} 等 {g['个数']} 个）到原点距离", g["平面到原点距离"], "mm",
                   "|法线 · 面形心|，即平面到摆正后原点的距离", source=src)
    for h in out["孔_非主轴整圈圆柱"]:
        fid = h["面"]
        n = f"孔（面 {fid}）"
        src = {"face": fid, "轴线上一点": h["轴线上一点"], "轴向_朝外": h["轴向_朝外"]}
        ev.measure(f"{n}直径", h["直径"], "mm", "整圈（扫掠角 >270°）非主轴圆柱面的曲面参数半径 × 2", source=src)
        ev.measure(f"{n}空间倾角", h["空间倾角_相对水平面向下"], "deg", "孔轴方向与水平面的真实夹角（向下为正）", basis="derived", source=src)
        ev.measure(f"{n}径向截面投影角", h["径向截面投影角"], "deg", "孔轴投到过主轴和孔壁形心的竖直平面内量得的角", basis="derived", source=src)
        ev.measure(f"{n}切向角", h["切向角"], "deg", "孔轴水平投影偏离孔心径向的角度", basis="derived", source=src)
        ev.measure(f"{n}参考对称面方位", h["参考对称面方位"], "deg", "孔心方位角就近取 45° 的整数倍（假设设计以坐标面为基准）",
                   basis="assumed", source=src)
        ev.measure(f"{n}投影角_对称面内", h["投影角_对称面内"], "deg", f"孔轴投到 {h['参考对称面方位']}° 参考对称面内量得的角",
                   basis="derived", source=src)
        ev.measure(f"{n}切向角_相对对称面", h["切向角_相对对称面"], "deg", f"孔轴水平投影偏离 {h['参考对称面方位']}° 参考对称面的角度",
                   basis="derived", source=src)
        ev.measure(f"{n}孔轴到主轴距离", h["孔轴到主轴距离"], "mm", "孔轴线与主轴（Z 轴）的公垂线长度", basis="derived", source=src)
        if h["入口中心_轴线与内表面交点"] is not None:
            ev.measure(f"{n}入口中心", h["入口中心_轴线与内表面交点"], "mm",
                       "孔轴线与孔壁相邻表面的交点中离主轴近的一个（GeomAPI_IntCS 求交）", source=src)
        if h["出口中心_轴线与外表面交点"] is not None:
            ev.measure(f"{n}出口中心", h["出口中心_轴线与外表面交点"], "mm",
                       "孔轴线与孔壁相邻表面的交点中离主轴远的一个（GeomAPI_IntCS 求交）", source=src)
        if h["孔长_沿轴线"] is not None:
            ev.measure(f"{n}孔长_沿轴线", h["孔长_沿轴线"], "mm", "入口中心到出口中心的直线距离", basis="derived", source=src)
        ev.measure(f"{n}孔壁平均长度", h["孔壁平均长度"], "mm", "孔壁面积 ÷ (2π × 半径)", basis="derived", source=src)
    if not out["有效"]:
        ev.issue("warning", "geometry.invalid", "模型几何校验不通过（is_valid 为 False），部分测量可能不准",
                 next_step="在原 CAD 里修复后重新导出 STEP，或用 section / ray 抽查关键尺寸")
    if out["实体数"] != 1:
        ev.issue("warning", "geometry.solids", f"模型里有 {out['实体数']} 个实体，总览按整体统计",
                 next_step="确认是不是装配体；需要的话拆成单个零件分别测量")
    stat = "、".join(f"{k} {v}" for k, v in out["面类型统计"].items())
    ev.d["summary"] = (f"外形 {s['X']}×{s['Y']}×{s['Z']} mm，体积 {out['体积_mm3']} mm³，{out['面数']} 个面（{stat}）；"
                       f"主轴回转面 {len(out['主轴回转面'])} 组、圆角 {len(out['圆角_部分圆柱球面圆环'])} 种、"
                       f"孔 {len(out['孔_非主轴整圈圆柱'])} 个、平面族 {len(out['平面族_按法线与Z轴夹角'])} 组")
    ev.d["coverage"] = (f"统计了面积大于 1e-6 的 {out['面数']} 个面（模型共 {n_all} 个，其余为退化面）；"
                        "主轴回转面只认轴线与 Z 重合的圆柱/圆锥，孔只认非主轴的整圈圆柱；"
                        "样条等自由曲面只计数不量尺寸；壁厚、腔深没量（用 ray），轮廓圆角没量（用 section）")


def axis_hits(part, hole_face, loc, v):
    """孔轴线和相邻面（孔口所在的表面）的交点，按离主轴由近到远排：入口（腔内）在前、出口（外表面）在后。"""
    from OCP.BRep import BRep_Tool
    from OCP.Geom import Geom_Line
    from OCP.GeomAPI import GeomAPI_IntCS
    from OCP.gp import gp_Dir, gp_Pnt
    hole_edges = hole_face.edges()
    line = Geom_Line(gp_Pnt(*loc), gp_Dir(*v))
    best = {}
    for g in part.faces():
        if g.wrapped.IsSame(hole_face.wrapped) or not any(e.wrapped.IsSame(h.wrapped) for e in g.edges() for h in hole_edges):
            continue
        it = GeomAPI_IntCS(line, BRep_Tool.Surface_s(g.wrapped))
        if not it.IsDone():
            continue
        for i in range(1, it.NbPoints() + 1):
            q = it.Point(i)
            pt = (q.X(), q.Y(), q.Z())
            key = round(dot((pt[0] - loc[0], pt[1] - loc[1], pt[2] - loc[2]), v), 4)
            best[key] = pt
    # 只要最靠近孔壁的两个交点（孔壁两端各一个）
    ts = sorted(best)
    if len(ts) < 2:
        return [best[t] for t in ts]
    fb = hole_face.bounding_box()
    mid = ((fb.min.X + fb.max.X) / 2, (fb.min.Y + fb.max.Y) / 2, (fb.min.Z + fb.max.Z) / 2)
    tm = dot((mid[0] - loc[0], mid[1] - loc[1], mid[2] - loc[2]), v)
    lower = [t for t in ts if t <= tm]
    upper = [t for t in ts if t > tm]
    pts = ([best[max(lower)]] if lower else []) + ([best[min(upper)]] if upper else [])
    return sorted(pts, key=lambda q: math.hypot(q[0], q[1]))


def _fit_r(a, b, c):
    """三点定圆的半径；三点共线返回 None（直线）。"""
    (ax, ay), (bx, by), (cx, cy) = a, b, c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return round(math.hypot(ax - ux, ay - uy), 4)


# ---------- 剖面 ----------
def section(part, origin, normal, up=None, ev: Evidence | None = None):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.TopAbs import TopAbs_ShapeEnum
    from OCP.TopExp import TopExp_Explorer
    from build123d.topology.shape_core import downcast
    n = unit(normal)
    if up is None:
        up = (0, 0, 1) if abs(n[2]) < 0.9 else (0, 1, 0)
    up = unit(up)
    up = unit(tuple(u - dot(up, n) * c for u, c in zip(up, n)))  # 投到剖面内
    xd = cross(up, n)  # 剖面内的横轴：从剖面外（法线一侧）看过去向右

    def p2(p):
        q = (p.X() - origin[0], p.Y() - origin[1], p.Z() - origin[2])
        return (round(dot(q, xd), 4), round(dot(q, up), 4))

    sec = BRepAlgoAPI_Section(part.wrapped, gp_Pln(gp_Pnt(*origin), gp_Dir(*n)))
    sec.Build()
    ex = TopExp_Explorer(sec.Shape(), TopAbs_ShapeEnum.TopAbs_EDGE)
    segs = []
    while ex.More():
        e = downcast(ex.Current())
        c = BRepAdaptor_Curve(e)
        t = c.GetType()
        a, b = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
        item = {"起": p2(a), "止": p2(b)}
        if t == CT.GeomAbs_Line:
            dx, dy = item["止"][0] - item["起"][0], item["止"][1] - item["起"][1]
            item.update(类型="直线", 长度=round(math.hypot(dx, dy), 4), 与竖直线夹角=round(math.degrees(math.atan2(dx, dy)) % 180, 3))
        elif t == CT.GeomAbs_Circle:
            ci = c.Circle()
            item.update(类型="圆弧", 半径=round(ci.Radius(), 4), 圆心=p2(ci.Location()),
                        圆心角=round(math.degrees(c.LastParameter() - c.FirstParameter()), 2))
        elif t == CT.GeomAbs_Ellipse:
            el = c.Ellipse()
            item.update(类型="椭圆弧", 长半轴=round(el.MajorRadius(), 4), 短半轴=round(el.MinorRadius(), 4), 中心=p2(el.Location()))
        else:
            # 样条：给三点拟合半径（倒圆、变半径圆角常被导出成样条）。不要用"两端点坐标差"估半径——
            # 2026-12-11 实测腔角这样估成 R0.56，三点拟合是 R0.61
            f0, f1 = c.FirstParameter(), c.LastParameter()
            pts = [p2(c.Value(f0 + (f1 - f0) * k)) for k in (0.1, 0.5, 0.9)]
            item.update(类型=str(t).split("_")[-1], 拟合半径=_fit_r(*pts))
        segs.append(item)
        ex.Next()
    res = {"剖面横轴": r4(xd), "剖面竖轴": r4(up), "段数": len(segs), "段": segs}
    if ev is not None:
        _section_evidence(res, ev, origin, n)
        ev.d["details"] = copy.deepcopy(res)
    return res


def _section_evidence(res: dict, ev: Evidence, origin, n) -> None:
    where = f"过 ({_fmt(origin)})、法线 ({_fmt(r4(n))}) 的剖面"
    plane = {"origin": list(origin), "normal": r4(n), "横轴": res["剖面横轴"], "竖轴": res["剖面竖轴"]}
    for k, s in enumerate(res["段"], 1):
        src = {"section": plane, "segment": k, "起": list(s["起"]), "止": list(s["止"])}
        tag = f"剖面第 {k} 段{s['类型']}"
        if s["类型"] == "直线":
            ev.measure(f"{tag}长度", s["长度"], "mm", f"{where}上直线段起止点距离", source=src)
            ev.measure(f"{tag}与竖直线夹角", s["与竖直线夹角"], "deg", f"{where}上直线段与剖面竖轴的夹角（0~180°）", source=src)
        elif s["类型"] == "圆弧":
            ev.measure(f"{tag}半径", s["半径"], "mm", f"{where}上圆弧的曲线参数半径", source=src)
            ev.measure(f"{tag}圆心角", s["圆心角"], "deg", f"{where}上圆弧参数范围", source=src)
        elif s["类型"] == "椭圆弧":
            ev.measure(f"{tag}长半轴", s["长半轴"], "mm", f"{where}上椭圆弧的曲线参数长半轴", source=src)
            ev.measure(f"{tag}短半轴", s["短半轴"], "mm", f"{where}上椭圆弧的曲线参数短半轴", source=src)
        elif s.get("拟合半径") is not None:
            ev.measure(f"{tag}拟合半径", s["拟合半径"], "mm",
                       f"{where}上样条在参数 10%/50%/90% 处三点定圆的半径（近似值）", basis="derived", source=src)
    if not res["段"]:
        ev.issue("info", "section.empty", f"{where}没有切到实体", next_step="检查剖面位置是否在零件范围内（先看 summary 的外形）")
    ev.d["summary"] = f"{where}切出 {res['段数']} 段：" + "、".join(
        f"{k} {v}" for k, v in Counter(s["类型"] for s in res["段"]).items())
    ev.d["coverage"] = "只看这一个剖面；坐标为剖面内 (横, 竖)，原点在剖面基点；样条只给三点拟合半径（变半径圆角请在几个位置各切一次）"


# ---------- 射线 ----------
def ray(part, point, direction, ev: Evidence | None = None):
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    d = unit(direction)
    it = IntCurvesFace_ShapeIntersector()
    it.Load(part.wrapped, 1e-7)
    it.Perform(gp_Lin(gp_Pnt(*point), gp_Dir(*d)), -1e4, 1e4)
    ws = sorted({round(it.WParameter(i), 5) for i in range(1, it.NbPnt() + 1)})
    hits = [{"t": w, "点": r4(tuple(p + w * c for p, c in zip(point, d)))} for w in ws]
    spans = [{"实体段": [ws[i], ws[i + 1]], "长度": round(ws[i + 1] - ws[i], 4)} for i in range(0, len(ws) - 1, 2)]
    gaps = [{"空腔段": [ws[i], ws[i + 1]], "长度": round(ws[i + 1] - ws[i], 4)} for i in range(1, len(ws) - 1, 2)]
    res = {"交点": hits, "实体段（壁厚/材料长度）": spans, "空腔段（腔宽/孔深）": gaps,
           "注意": "交点按奇偶配对；射线正好擦过棱边或相切时配对会错，换个位置再量一次"}
    if ev is not None:
        _ray_evidence(res, ev, point, d, len(ws))
        ev.d["details"] = copy.deepcopy(res)
    return res


def _ray_evidence(res: dict, ev: Evidence, point, d, n_hits: int) -> None:
    line = f"射线 ({_fmt(point)})→({_fmt(r4(d))})"
    base = {"ray": {"point": list(point), "dir": r4(d)}}
    for k, s in enumerate(res["实体段（壁厚/材料长度）"], 1):
        ev.measure(f"实体段 {k} 长度", s["长度"], "mm", f"{line} 第 {k} 次穿入到穿出实体的距离",
                   source={**base, "t": s["实体段"]})
    for k, s in enumerate(res["空腔段（腔宽/孔深）"], 1):
        ev.measure(f"空腔段 {k} 长度", s["长度"], "mm", f"{line} 第 {k} 次穿出到下一次穿入实体的距离",
                   source={**base, "t": s["空腔段"]})
    if n_hits == 0:
        ev.issue("info", "ray.miss", f"{line} 没有碰到零件", next_step="换个起点或方向（坐标按摆正后的零件，先看 summary 的外形）")
    elif n_hits % 2:
        ev.issue("warning", "ray.odd_hits", f"{line} 交点数为 {n_hits}（奇数），进出配对可能错",
                 next_step="射线可能擦过棱边或相切，把起点挪开 0.01 再量一次")
    ev.d["summary"] = (f"{line} 交点 {n_hits} 个，实体段 {len(res['实体段（壁厚/材料长度）'])} 段、"
                       f"空腔段 {len(res['空腔段（腔宽/孔深）'])} 段")
    ev.d["coverage"] = "只沿这一条直线（参数 t 在 ±10000 mm 内）；交点按奇偶配对，擦边/相切时会错"


# ---------- 通用：外包框、体积、网格检查 ----------
def _is_mesh(obj) -> bool:
    return hasattr(obj, "bounds") and hasattr(obj, "faces") and hasattr(obj, "vertices")


def bbox(obj, ev: Evidence | None = None, ndigits: int = 4) -> dict:
    """外包框：build123d 形体或 trimesh 网格都行。"""
    if _is_mesh(obj):
        lo, hi = [list(map(float, x)) for x in obj.bounds]
        how = "网格顶点坐标的最小/最大值"
    else:
        b = obj.bounding_box()
        lo, hi = [b.min.X, b.min.Y, b.min.Z], [b.max.X, b.max.Y, b.max.Z]
        how = "OCC 外包框（build123d bounding_box）"
    size = [h - l for l, h in zip(lo, hi)]
    res = {"最小点": r4(lo), "最大点": r4(hi), "外形": {k: round(v, ndigits) for k, v in zip("XYZ", size)}}
    if ev is not None:
        for k in "XYZ":
            ev.measure(f"外形 {k}", res["外形"][k], "mm", f"{how}的 {k} 向边长", source={"min": res["最小点"], "max": res["最大点"]})
        x = res["外形"]
        ev.d["summary"] = ev.d["summary"] or f"外形 {x['X']}×{x['Y']}×{x['Z']} mm"
        ev.d["coverage"] = ev.d["coverage"] or "只量轴向外包框（按当前坐标摆放），不代表最小包围盒"
        ev.d["details"]["外包框"] = copy.deepcopy(res)
    return res


def volume_area(obj, ev: Evidence | None = None, ndigits: int = 4) -> dict:
    """体积、表面积：build123d 形体或 trimesh 网格都行。"""
    how = "网格体积/面积（三角面求和）" if _is_mesh(obj) else "OCC 实体积分"
    res = {"体积_mm3": round(float(obj.volume), ndigits), "表面积_mm2": round(float(obj.area), ndigits)}
    if ev is not None:
        ev.measure("体积", res["体积_mm3"], "mm3", how)
        ev.measure("表面积", res["表面积_mm2"], "mm2", how)
        ev.d["summary"] = ev.d["summary"] or f"体积 {res['体积_mm3']} mm³，表面积 {res['表面积_mm2']} mm²"
        ev.d["coverage"] = ev.d["coverage"] or "整个对象的体积和表面积；网格不闭合时体积不可信（先跑 mesh_check）"
        ev.d["details"]["体积面积"] = dict(res)
    return res


def mesh_check(mesh, ev: Evidence | None = None, ndigits: int | None = 4) -> dict:
    """网格体检：闭合、破边（只被一个三角面用的边）、非流形边（被三个以上三角面用）、连通块数、体积、外形。
    只报事实，不判断能不能打印。ndigits=None 时数值不取整（给需要自己控制显示精度的调用方）。"""
    import numpy as np
    import trimesh
    rd = (lambda x: x) if ndigits is None else (lambda x: round(x, ndigits))
    edges = mesh.edges_sorted
    if len(edges):
        _, counts = np.unique(edges, axis=0, return_counts=True)
        open_edges, nonmanifold = int((counts == 1).sum()), int((counts > 2).sum())
    else:
        open_edges = nonmanifold = 0
    comps = trimesh.graph.connected_components(mesh.face_adjacency, nodes=np.arange(len(mesh.faces)), min_len=1)
    size = (mesh.bounds[1] - mesh.bounds[0]).tolist() if len(mesh.faces) else [0.0, 0.0, 0.0]
    res = {"闭合": bool(mesh.is_watertight), "破边数": open_edges, "非流形边数": nonmanifold, "连通块数": len(comps),
           "三角面数": int(len(mesh.faces)), "顶点数": int(len(mesh.vertices)),
           "体积_mm3": rd(float(mesh.volume)), "表面积_mm2": rd(float(mesh.area)),
           "外形": {k: rd(float(v)) for k, v in zip("XYZ", size)}}
    if ev is not None:
        ev.measure("破边数", res["破边数"], "条", "只被 1 个三角面使用的边（按顶点合并后统计）")
        ev.measure("非流形边数", res["非流形边数"], "条", "被 3 个以上三角面使用的边")
        ev.measure("连通块数", res["连通块数"], "块", "三角面按共边相连分组后的组数")
        ev.measure("三角面数", res["三角面数"], "个", "网格三角面计数")
        ev.measure("体积", res["体积_mm3"], "mm3", "网格体积（三角面有向体积求和，不闭合时不可信）",
                   basis="confirmed" if res["闭合"] else "pending")
        for k in "XYZ":
            ev.measure(f"外形 {k}", res["外形"][k], "mm", f"网格顶点坐标 {k} 向最大值 − 最小值")
        if not res["闭合"]:
            ev.issue("warning", "mesh.not_watertight", f"网格不闭合：破边 {open_edges} 条、非流形边 {nonmanifold} 条",
                     next_step="回到建模脚本找没接上或退化的部件；切片软件可能报错")
        if res["连通块数"] > 1:
            ev.issue("info", "mesh.components", f"网格由 {res['连通块数']} 块互不相连的部分组成",
                     next_step="确认是不是本来就该分开（装配体）还是零件没接上")
        if res["体积_mm3"] <= 0:
            ev.issue("warning", "mesh.volume", "网格体积不为正（法线朝里或不闭合）", next_step="检查法线方向和闭合情况")
        x = res["外形"]
        ev.d["summary"] = (f"{'闭合' if res['闭合'] else '不闭合'}，破边 {open_edges}、连通块 {res['连通块数']}，"
                           f"{res['三角面数']} 个三角面，外形 {x['X']:.2f}×{x['Y']:.2f}×{x['Z']:.2f} mm")
        ev.d["coverage"] = "只查网格拓扑（闭合、破边、非流形边、连通块）和体积外形；不查壁厚、悬垂、打印机尺寸等业务条件"
        ev.d["details"] = copy.deepcopy(res)
    return res
