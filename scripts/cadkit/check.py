"""cadkit.check：按工艺规则包检查几何——与零件、行业无关的原子检查。

每个检查是一个函数：输入几何（build123d 形体 / trimesh 网格 / 建模工具给的清单 / 布局 JSON）+ 规则包 + 参数，
输出 Evidence（cadkit.evidence/1）。每条问题带规则 id（code）、标准出处（rule）、位置（where）、下一步（next_step）；
每个测量值带 method（怎么量的）和 basis（已确认 / 推导 / 假设 / 待确认）。

  wall_thickness(obj, pack, material=..., nominal=...)   射线采样壁厚分布（最小/中位/最大/均匀性），与 wall.nominal / wall.min / wall.uniformity 比
  draft(shape, pull_dir, pack, texture_depth=0)          逐面拔模角（相对开模方向），不足的面；沿开模方向的倒扣（undercut.none）
  min_radius(shape, pack, wall=..., tool_axis=...)       内凹尖角与内圆角半径（radius.inner.min），外尖角（radius.outer.min）
  holes(shape, pack, thickness=...)                      孔径、孔边距、孔间距、深径比；同轴凸柱（螺丝柱）外径与柱壁
  molding_features(info, pack)                           建模清单里的筋、螺丝柱、止口（rib.* / boss.* / lip.gap / wall.nominal）
  sheet_metal(info, pack)                                钣金清单：板厚系列、折弯内半径、翻边高度、孔到折弯线、孔边距、让位槽、K 因子展开
  printability(obj, pack, process="fdm", printer=None)   最小壁厚、悬垂面积占比、最小孔/柱径、机型成型尺寸、网格闭合
  clearance(shapes, min_gap=...) / interference(shapes)  装配间隙 / 干涉体积
  layout_aisles(layout, pack, venue=None)                布局通道：门口到各家具跟前的最窄净宽、门净宽、轮椅回转、桌距

规则数值全部从规则包按 id 取（standards/*.yaml），代码里不写标准数字；包里没有或不是 check: auto 的规则跳过并写进 coverage。
规则 value 的通用写法（LimitSpec、by 分表）见 standards/README.md。

命令行（之后统一接进 cadkit_cli）：
    python scripts/cadkit/check.py <检查名> <模型...> --pack <规则包> [参数] --json 证据.json
    检查名：wall / draft / radius / holes / molding / sheet-metal / print / clearance / interference / aisles
返回码：0 无 error；1 有 error；2 输入错；3 不支持；4 缺依赖（见 errors.EXIT_CODES）。
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # 直接按文件运行：python scripts/cadkit/check.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "cadkit"

from . import __version__  # noqa: E402
from . import standards  # noqa: E402
from .errors import EXIT_CODES, CadkitError, InputError, UnsupportedError  # noqa: E402
from .evidence import Evidence  # noqa: E402

MAX_EXAMPLES = 10
GRAZE_COS = 0.5  # 壁厚射线穿出处 |法线·射线| < 0.5（夹角 > 60°）算擦着侧面走出去，量的不是壁厚（端面、尖角附近）
CATEGORY_ZH = {"input": "输入问题", "unsupported": "不支持", "dependency": "缺依赖"}
BY_PARAM = {"material": "material", "material_family": "material", "process": "process", "venue": "venue",
            "printer": "printer"}


# ====================================================================== 规则取值
def _load_pack(pack) -> standards.Pack:
    return pack if isinstance(pack, standards.Pack) else standards.load(pack)


def _match(table: dict, key: str | None) -> str | None:
    if key is None:
        return None
    for k in table:
        if str(k).lower() == str(key).lower():
            return k
    return None


def pick(pack: standards.Pack, rid: str, key: str | None = None) -> tuple[Any, str | None, bool]:
    """取规则 value；规则带 by（按材料/工艺/场所/机型分表）时按 key 取。返回 (值, 用到的表键, 是否按 default 假设)。
    分表里查不到 key → UnsupportedError；没给 key 且表里有 default → 用 default（标假设）；否则 InputError。"""
    r = pack.rule(rid)
    v, by = r["value"], r.get("by")
    if not by:
        return v, None, False
    if not isinstance(v, dict):
        raise InputError(f"规则包 {pack.id} 的 {rid} 写了 by: {by}，value 却不是表", f"在 {pack.path.name} 里把 {rid} 的 value 改成 {{键: 值}} 的表")
    param = BY_PARAM.get(by, by)
    keys = [k for k in v if k != "default"]
    if key is None:
        if "default" in v:
            return v["default"], "default", True
        raise InputError(f"规则 {rid} 按 {by} 分表取值，需要给 {param}（可选：{'、'.join(map(str, keys))}）",
                         f"调用时传 {param}=...（命令行 --{param} ...）")
    look = key
    fam = r.get("families")
    if isinstance(fam, dict):
        fk = _match(fam, key)
        if fk is None:
            raise UnsupportedError(f"规则包 {pack.id} 的 {rid} 不支持材料 {key}（已收录：{'、'.join(map(str, fam))}）",
                                   f"换用已收录的材料，或在 {pack.path.name} 的 {rid}.families 里补上 {key} 并给出来源")
        look = fam[fk]
    k = _match(v, look)
    if k is None:
        raise UnsupportedError(f"规则包 {pack.id} 的 {rid} 不支持 {param}={key}（已收录：{'、'.join(map(str, keys))}）",
                               f"换用已收录的{param}，或在 {pack.path.name} 的 {rid} 下补上 {key} 的数值和来源")
    return v[k], str(k), False


_TERMS = {"per_thickness": ("t", "板厚/壁厚 t"), "per_radius": ("r", "折弯内半径 r"),
          "per_diameter": ("D", "孔径 D"), "per_depth": ("H", "型腔深度 H")}


def limit(spec, *, t=None, r=None, D=None, H=None) -> tuple[float, str, list[str]]:
    """按 LimitSpec 算限值：数 = mm；映射 = mm + per_thickness·t + per_radius·r + per_diameter·D + per_depth·H，
    再与 at_least 取大；{max_of: [spec, ...]} 或列表 = 各项取大。缺变量的项跳过并在第三个返回值里列出。"""
    vars_ = {"t": t, "r": r, "D": D, "H": H}
    if isinstance(spec, (int, float)):
        return float(spec), f"{spec:g}", []
    if isinstance(spec, list) or (isinstance(spec, dict) and "max_of" in spec):
        items = spec if isinstance(spec, list) else spec["max_of"]
        res = [limit(s, t=t, r=r, D=D, H=H) for s in items]
        usable = [x for x in res if x[1]]
        if not usable:
            raise InputError("规则限值的各项都缺变量，算不出来", "给出板厚/壁厚 t、孔径 D 等参数后重试")
        best = max(usable, key=lambda x: x[0])
        return best[0], "max(" + ", ".join(x[1] for x in usable) + ")", sorted({m for x in res for m in x[2]})
    if not isinstance(spec, dict):
        raise InputError(f"规则限值写法不认识：{spec!r}", "按 standards/README.md 的 LimitSpec 写法改规则包")
    total, parts, missing = float(spec.get("mm", 0) or 0), [], []
    if spec.get("mm"):
        parts.append(f"{spec['mm']:g}")
    for key, (var, zh) in _TERMS.items():
        if key in spec and spec[key]:
            if vars_[var] is None:
                missing.append(zh)
                continue
            total += float(spec[key]) * float(vars_[var])
            parts.append(f"{spec[key]:g}{var}")
    formula = " + ".join(parts)
    if "at_least" in spec and spec["at_least"] is not None:
        if not parts or float(spec["at_least"]) > total:
            total = float(spec["at_least"])
        formula = f"max({formula}, {spec['at_least']:g})" if parts else f"{spec['at_least']:g}"
    if not formula:
        need = "、".join(missing) or "数值"
        raise InputError(f"规则限值需要 {need}，调用时没给", f"传入 {need} 后重试")
    return total, formula, missing


def _rule_basis(pack, rid, assumed=False) -> str:
    if assumed:
        return "assumed"
    return "confirmed" if pack.rule(rid)["verified"] else "pending"


def _rule_tag(pack, rid) -> str:
    r = pack.rule(rid)
    tag = f"{pack.cite(rid)}（{r.get('basis') or '—'}"
    return tag + ("，数值待核" if not r["verified"] else "") + "）"


def _ensure_auto(pack, rid, covered: list, skipped: list) -> bool:
    if pack.auto(rid):
        covered.append(rid)
        return True
    if rid in pack:
        skipped.append(f"{rid}（{pack.rule(rid)['check']}）")
    else:
        skipped.append(f"{rid}（包里没有）")
    return False


def _issue(ev, pack, rid, message, where=None, level=None, next_step=None):
    ev.issue(level or pack.severity(rid), rid, message, rule=_rule_tag(pack, rid), where=where or {},
             next_step=next_step or pack.next_step(rid, "按规则包要求修改后重新检查"))


def _limit_measure(ev, pack, rid, value, formula, unit="mm", assumed=False, key=None, missing=None):
    how = f"规则包 {pack.id} 的 {rid} 取值" + (f"（{key}）" if key else "") + (f"：{formula}" if formula else "")
    if missing:
        how += f"；缺 {'、'.join(missing)}，该项未计入"
    return ev.measure(f"{rid} 限值", round(value, 4) if isinstance(value, float) else value, unit, how,
                      basis="assumed" if (assumed or missing) else _rule_basis(pack, rid), source={"rule": rid})


def _finish(ev, pack, covered, skipped, extra_cov="") -> Evidence:
    unver = [rid for rid in covered if not pack.rule(rid)["verified"]]
    cov = f"规则包 {pack.id}：自动检查了 {'、'.join(covered) or '（无）'}"
    if skipped:
        cov += f"；未自动检查：{'、'.join(skipped)}"
    if unver:
        cov += f"；其中数值待核（verified: false）：{'、'.join(unver)}"
    ev.d["coverage"] = cov + (f"。{extra_cov}" if extra_cov else "")
    ev.d["params"].setdefault("pack", str(pack.path))
    return ev


def _p(v, nd=2):
    return [round(float(x), nd) for x in v]


# ====================================================================== 几何底层
def _is_mesh(obj) -> bool:
    return hasattr(obj, "vertices") and hasattr(obj, "faces") and hasattr(obj, "bounds") and not hasattr(obj, "wrapped")


def _np():
    from .io import require
    return require("numpy")


def _need_shape(obj, what: str):
    if _is_mesh(obj) or not hasattr(obj, "wrapped"):
        raise UnsupportedError(f"{what}需要 B-rep 实体（STEP / build123d 形体），网格没有面和曲面信息",
                               "改用建模脚本导出的 STEP；只有 STL 时这项只能人工看")
    from .io import require
    require("OCP", "build123d（含 OCP 几何内核）")


class _Rays:
    """射线求交：B-rep 用 OCC 精确求交（只加载一次），网格用 numpy Möller–Trumbore。hits 返回沿射线前进方向的交点参数（升序、去重）。"""

    def __init__(self, obj):
        self.np = _np()
        self.mesh = _is_mesh(obj)
        if self.mesh:
            tri = self.np.asarray(obj.triangles, dtype=float)
            self.v0, self.e1, self.e2 = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
            self.method = "网格三角面求交（Möller–Trumbore）"
        else:
            from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
            from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
            self._gp = (gp_Dir, gp_Lin, gp_Pnt)
            self.it = IntCurvesFace_ShapeIntersector()
            self.it.Load(obj.wrapped, 1e-7)
            self.method = "OCC 曲面精确求交（IntCurvesFace_ShapeIntersector）"

    def hits(self, o, d, tmax=1e5) -> list[float]:
        return [t for t, _c in self.hits_cos(o, d, tmax)]

    def hits_cos(self, o, d, tmax=1e5) -> list[tuple[float, float]]:
        """交点参数和交点处 |面法线·射线方向|（1 = 垂直穿过，接近 0 = 擦着面走），按参数升序、去重。"""
        np = self.np
        if self.mesh:
            o, d = np.asarray(o, float), np.asarray(d, float)
            p = np.cross(d, self.e2)
            det = (self.e1 * p).sum(1)
            ok = np.abs(det) > 1e-12
            inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
            tv = o - self.v0
            u = (tv * p).sum(1) * inv
            q = np.cross(tv, self.e1)
            v = (q * d).sum(1) * inv
            t = (self.e2 * q).sum(1) * inv
            m = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 1e-9) & (t < tmax)
            nn = np.cross(self.e1[m], self.e2[m])
            cs = np.abs(nn @ d) / np.maximum(np.linalg.norm(nn, axis=1), 1e-300)
            ts = sorted(zip(t[m].tolist(), cs.tolist()))
        else:
            from OCP.BRepAdaptor import BRepAdaptor_Surface
            from OCP.gp import gp_Vec
            gp_Dir, gp_Lin, gp_Pnt = self._gp
            self.it.Perform(gp_Lin(gp_Pnt(*map(float, o)), gp_Dir(*map(float, d))), 1e-9, tmax)
            ts = []
            for i in range(1, self.it.NbPnt() + 1):
                srf = BRepAdaptor_Surface(self.it.Face(i))
                pt, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                srf.D1(self.it.UParameter(i), self.it.VParameter(i), pt, du, dv)
                nv = du.Crossed(dv)
                mag = nv.Magnitude()
                cs = abs(nv.X() * d[0] + nv.Y() * d[1] + nv.Z() * d[2]) / mag if mag > 1e-300 else 0.0
                ts.append((self.it.WParameter(i), cs))
            ts.sort()
        out = []
        for x, cs in ts:  # 棱边、公共边会被相邻两个面各报一次
            if not out or x - out[-1][0] > 1e-5:
                out.append((x, cs))
        return out


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-12:
        raise InputError(f"方向向量 {v} 长度为 0", "给一个非零方向，如 0,0,1")
    return tuple(c / n for c in v)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _perp_basis(a):
    a = _unit(a)
    h = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
    e1 = _unit(_cross(a, h))
    return e1, _cross(a, e1)


class _Normals:
    """B-rep 面的外法线（指向实体外）。build123d 的 normal_at 对放样/回转出来的部分圆锥、回转面会给反向法线
    （2026-12-12 实测音箱上壳：8 个圆锥面采样点沿 normal_at 偏 0.05 落在实体内），所以每个面用实体分类器定一次方向。"""

    def __init__(self, shape):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.gp import gp_Pnt
        from OCP.TopAbs import TopAbs_IN
        self._pnt, self._IN = gp_Pnt, TopAbs_IN
        self.clf = BRepClass3d_SolidClassifier(shape.wrapped)
        self.sign: dict = {}

    def inside(self, q) -> bool:
        self.clf.Perform(self._pnt(*map(float, q)), 1e-7)
        return self.clf.State() == self._IN

    def _sign(self, face) -> int:
        """在面内部几个点（三角化后最大的三角形形心）上沿 normal_at 两侧各偏 δ 问分类器，定这个面的法线朝向。"""
        from build123d import Vector
        votes = 0
        for q in _face_points(face, 3):
            v = face.normal_at(Vector(*q))
            n = (v.X, v.Y, v.Z)
            delta = 0.01
            out_in = self.inside(tuple(q[i] + delta * n[i] for i in range(3)))
            back_in = self.inside(tuple(q[i] - delta * n[i] for i in range(3)))
            votes += -1 if (out_in and not back_in) else 1 if (back_in and not out_in) else 0
        return -1 if votes < 0 else 1

    def at(self, face, p):
        from build123d import Vector
        v = face.normal_at(Vector(*p))
        key = (hash(face.wrapped), str(face.wrapped.Orientation()))
        if key not in self.sign:
            self.sign[key] = self._sign(face)
        s = self.sign[key]
        return (s * v.X, s * v.Y, s * v.Z)


def _surface_samples(obj, n: int, seed: int = 0, normals: "_Normals | None" = None):
    """表面按面积均匀随机取点：返回 [(点, 外法线, 面号或 None)]。B-rep 法线用曲面精确法线，网格用三角面法线。"""
    np = _np()
    rng = np.random.default_rng(seed)
    if _is_mesh(obj):
        tri = np.asarray(obj.triangles, float)
        area = np.asarray(obj.area_faces, float)
        normals = np.asarray(obj.face_normals, float)
        idx = rng.choice(len(tri), size=n, p=area / area.sum())
        out = []
        for i in idx:
            a, b = rng.random(2)
            if a + b > 1:
                a, b = 1 - a, 1 - b
            p = tri[i, 0] + a * (tri[i, 1] - tri[i, 0]) + b * (tri[i, 2] - tri[i, 0])
            out.append((tuple(p), tuple(normals[i]), None))
        return out
    normals = normals or _Normals(obj)
    tris, owner = [], []
    faces = obj.faces()
    for fi, f in enumerate(faces):
        if f.area < 1e-6:
            continue
        verts, ts = f.tessellate(0.02, 0.1)
        pts = [(v.X, v.Y, v.Z) for v in verts]
        for t in ts:
            tris.append([pts[t[0]], pts[t[1]], pts[t[2]]])
            owner.append(fi)
    tri = np.asarray(tris, float)
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    idx = rng.choice(len(tri), size=n, p=area / area.sum())
    out = []
    for i in idx:
        a, b = rng.random(2)
        if a + b > 1:
            a, b = 1 - a, 1 - b
        p = tri[i, 0] + a * (tri[i, 1] - tri[i, 0]) + b * (tri[i, 2] - tri[i, 0])
        nv = normals.at(faces[owner[i]], tuple(p))  # 点在三角化面上（弦高 ≤ 0.02），法线取曲面精确法线并定向朝外
        out.append((tuple(p), nv, owner[i]))
    return out


def _thickness_at(rays: _Rays, p, n, delta=0.1, eps_surface=0.12):
    """沿内法线量一点的壁厚：从表面外 delta 处向里打射线，第一次穿入到穿出的长度。量不到（擦边、点不在表面）返回 None。"""
    o = tuple(pi + delta * ni for pi, ni in zip(p, n))
    d = tuple(-x for x in n)
    hs = rays.hits_cos(o, d)
    if len(hs) < 2 or hs[0][0] > delta + eps_surface:
        return None
    if hs[1][1] < GRAZE_COS:
        return "graze"
    return hs[1][0] - hs[0][0]


def _exterior(rays: _Rays, p, n, delta=0.1) -> bool:
    """点沿外法线向外打射线碰不到零件 → 在外表面（看得见的外壁）上。"""
    o = tuple(pi + delta * ni for pi, ni in zip(p, n))
    return not rays.hits(o, n)


def _tilted(rays: _Rays, p, n, delta=0.1, azimuths: int = 8):
    """与内法线成 45° 的 azimuths 条射线：第一段实体长度 × cos45° 的最小值（平行壁上等于壁厚，尖角附近远小于法向长度）。"""
    o = tuple(pi + delta * ni for pi, ni in zip(p, n))
    e1, e2 = _perp_basis(n)
    c = math.cos(math.radians(45))
    best = None
    for k in range(azimuths):
        a = 2 * math.pi * k / azimuths
        d = tuple(-c * n[i] + c * (math.cos(a) * e1[i] + math.sin(a) * e2[i]) for i in range(3))
        hs = rays.hits(o, d)
        if len(hs) < 2:
            continue
        est = (hs[1] - hs[0]) * c
        best = est if best is None else min(best, est)
    return best


def _chord(rays: _Rays, p, n, depth=0.05):
    """点下方 depth 处沿表面切向两个方向的实体弦长（取较短的一条）：判断法向射线是不是沿筋/柱长度方向穿进去了。"""
    q = tuple(pi - depth * ni for pi, ni in zip(p, n))
    best = None
    for e in _perp_basis(n):
        tot = 0.0
        for s in (1, -1):
            d = tuple(s * c for c in e)
            hs = rays.hits(q, d)
            tot += hs[0] if hs else 1e5
        best = tot if best is None else min(best, tot)
    return best


# ====================================================================== 1 壁厚
def wall_thickness(obj, pack, material: str | None = None, nominal: float | None = None, samples: int = 600,
                   skin: str = "outer", seed: int = 0, ev: Evidence | None = None, process: str | None = None) -> Evidence:
    """射线法量壁厚分布并与规则比较。
    skin="outer"：只从外表面（沿外法线看得见外面的点）向里量，量的是外壳壁厚，筋/柱等内部特征由 molding_features/holes 管；
    skin="all"：所有表面都量（打印件最小壁厚用）。法向射线沿筋、柱长度方向穿入的点（切向弦长 < 法向长度的一半）不计入，单列。
    规则：wall.nominal（名义壁厚范围，by material）、wall.min（最小壁厚，by material/process）、wall.uniformity（局部偏离名义壁厚）。"""
    pack = _load_pack(pack)
    if skin not in ("outer", "all"):
        raise InputError(f"skin 只能是 outer / all，收到 {skin!r}", "外壳件用 outer，打印件最小壁厚用 all")
    if samples < 20:
        raise InputError(f"采样点 {samples} 太少", "samples 至少 20，常用 400~1000")
    ev = ev or Evidence("check.wall_thickness", __version__)
    ev.d["params"].update({"material": material, "process": process, "nominal": nominal, "samples": samples, "skin": skin, "seed": seed})
    covered, skipped = [], []
    rays = _Rays(obj)
    pts = _surface_samples(obj, samples, seed)
    good, ends, failed, hidden, grazed = [], [], 0, 0, 0
    for p, n, fid in pts:
        if skin == "outer" and not _exterior(rays, p, n):
            hidden += 1
            continue
        t = _thickness_at(rays, p, n)
        if t is None:
            failed += 1
            continue
        if t == "graze":
            grazed += 1
            continue
        rec = {"t": t, "p": p, "n": n, "face": fid}
        ch = _chord(rays, p, n)
        if ch is not None and ch < 0.5 * t:
            rec["chord"] = ch
            ends.append(rec)
        else:
            good.append(rec)
    if len(good) < 5:
        raise InputError(f"有效壁厚采样只有 {len(good)} 个（{len(pts)} 个点里：内部点 {hidden}、射线量不到 {failed}、"
                         f"擦侧面穿出 {grazed}、筋柱端面 {len(ends)}）",
                         "确认模型是封闭实体；外壳件用 skin=outer，实心件或打印件用 skin=all；或加大 samples")
    # 法向射线在尖角外棱附近会顺着相邻壁走很远（2026-12-12 实测：锥度杯底面贴棱的点量出 25 mm）。
    # 对明显偏厚（> 1.25 × 中位数）的点再沿与内法线成 45° 的 8 个方向各打一条射线，取 实体长度 × cos45° 的最小值；
    # 斜向复核也不厚 → 判为尖角处测量假象，不计入；仍然厚 → 真厚区（如螺丝柱与壁相接处）。
    med0 = statistics.median(r["t"] for r in good)
    artifacts = []
    for r in list(good):
        if r["t"] > 1.25 * med0:
            est = _tilted(rays, r["p"], r["n"])
            r["tilted"] = est
            if est is not None and est <= 1.25 * med0:
                good.remove(r)
                artifacts.append(r)
    ts = sorted(r["t"] for r in good)
    med = statistics.median(ts)
    p05 = ts[int(0.05 * len(ts))]
    method = f"表面按面积随机取点（种子 {seed}），沿内法线打射线取第一段实体长度；{rays.method}"
    ev.measure("壁厚采样数", len(good), "个", f"{len(pts)} 个表面点中有效 {len(good)} 个（内部点 {hidden}、量不到 {failed}、"
               f"擦侧面穿出 {grazed}、筋/柱端面 {len(ends)}、法向偏厚但斜向复核不厚（尖角、筋根） {len(artifacts)} 个不计入；穿出处面与射线夹角 > 60° 算擦侧面；"
               "偏厚点用 45° 斜向射线复核）")
    ev.measure("壁厚最小值", round(ts[0], 3), "mm", method, source=_where(min(good, key=lambda r: r["t"])))
    ev.measure("壁厚 5% 分位", round(p05, 3), "mm", method + "；排序后第 5% 个")
    ev.measure("壁厚中位数", round(med, 3), "mm", method + "；全部有效采样的中位数", basis="derived")
    ev.measure("壁厚最大值", round(ts[-1], 3), "mm", method, source=_where(max(good, key=lambda r: r["t"])))
    nom, nom_basis = (float(nominal), "设计给定") if nominal is not None else (med, "实测中位数")
    ev.measure("名义壁厚", round(nom, 3), "mm", f"{nom_basis}" + ("" if nominal is not None else "（没给 nominal，用中位数代替）"),
               basis="confirmed" if nominal is not None else "derived")
    tol = pack.tol("length") if "length" in pack.tolerances else 0.0
    lo_lim = hi_lim = None
    if "wall.nominal" in pack and _ensure_auto(pack, "wall.nominal", covered, skipped):
        rng_, key, assumed = pick(pack, "wall.nominal", material)
        lo_lim, hi_lim = float(rng_[0]), float(rng_[1])
        _limit_measure(ev, pack, "wall.nominal", [lo_lim, hi_lim], "", assumed=assumed, key=key)
        if not (lo_lim - tol <= nom <= hi_lim + tol):
            _issue(ev, pack, "wall.nominal", f"名义壁厚 {nom:.2f} mm（{nom_basis}）不在 {key} 推荐范围 {lo_lim:g}~{hi_lim:g} mm 内",
                   where={"nominal": round(nom, 3), "range": [lo_lim, hi_lim], "material": key})
    elif "wall.min" in pack and _ensure_auto(pack, "wall.min", covered, skipped):
        spec, key, assumed = pick(pack, "wall.min", material if material is not None else process)
        lo_lim, formula, miss = limit(spec)
        _limit_measure(ev, pack, "wall.min", lo_lim, formula, assumed=assumed, key=key, missing=miss)
    else:
        skipped.append("wall.nominal / wall.min（包里都没有 auto）")
    if lo_lim is not None:
        thin = [r for r in good if r["t"] < lo_lim - tol]
        rid = "wall.nominal" if "wall.nominal" in covered else "wall.min"
        if thin:
            _issue(ev, pack, rid, f"{len(thin)} 个采样点壁厚小于 {lo_lim:g} mm，最薄 {min(r['t'] for r in thin):.2f} mm",
                   where=_examples(thin, key=lambda r: r["t"]))
    if "wall.uniformity" not in pack:
        skipped.append("wall.uniformity（包里没有）")
    elif _ensure_auto(pack, "wall.uniformity", covered, skipped):
        dev = float(pack.value("wall.uniformity")["max_deviation"])
        _limit_measure(ev, pack, "wall.uniformity", dev, f"局部壁厚偏离名义壁厚不超过 ±{dev:.0%}", unit="比例")
        low = [r for r in good if r["t"] < nom * (1 - dev) - tol and (lo_lim is None or r["t"] >= lo_lim - tol)]
        high = [r for r in good if r["t"] > nom * (1 + dev) + tol]
        if low:
            _issue(ev, pack, "wall.uniformity", f"{len(low)} 个采样点比名义壁厚 {nom:.2f} 薄超过 {dev:.0%}，最薄 {min(r['t'] for r in low):.2f} mm",
                   where=_examples(low, key=lambda r: r["t"]))
        if high:
            _issue(ev, pack, "wall.uniformity",
                   f"{len(high)} 个采样点比名义壁厚 {nom:.2f} 厚超过 {dev:.0%}（最厚 {max(r['t'] for r in high):.2f} mm），"
                   "多在筋/螺丝柱根部或尖角处，注塑件易缩痕",
                   where=_examples(high, key=lambda r: -r["t"]))
    ev.d["details"]["壁厚采样"] = [{"t": round(r["t"], 3), **_where(r)} for r in good]
    ev.d["details"]["法向偏厚但斜向复核不厚（未计入）"] = [{"t": round(r["t"], 3), "tilted": round(r["tilted"], 3), **_where(r)} for r in artifacts]
    ev.d["details"]["筋柱端面（未计入）"] = [{"t": round(r["t"], 3), "chord": round(r["chord"], 3), **_where(r)} for r in ends]
    ev.d["summary"] = (f"壁厚 {len(good)} 个采样：最薄 {ts[0]:.2f}、中位 {med:.2f}、最厚 {ts[-1]:.2f} mm；"
                       f"问题 {len(ev.d['issues'])} 条")
    return _finish(ev, pack, covered, skipped,
                   f"采样 {samples} 点（{'只量外表面' if skin == 'outer' else '全部表面'}）；随机采样不保证命中所有薄处，"
                   "关键部位用 measure.ray 定点复核；尖角外棱附近的点射线可能沿相邻壁穿行而偏厚")


def _where(r) -> dict:
    d = {"point": _p(r["p"]), "normal": _p(r["n"], 3)}
    if r.get("face") is not None:
        d["face"] = r["face"]
    return d


def _examples(items, key) -> dict:
    items = sorted(items, key=key)
    ex = []
    for r in items[:MAX_EXAMPLES]:
        e = {k: v for k, v in r.items() if k not in ("p", "n", "face")}
        e = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in e.items()}
        if "p" in r:
            e.update(_where(r))
        ex.append(e)
    return {"count": len(items), "examples": ex}


# ====================================================================== 2 拔模与倒扣
def draft(shape, pull_dir, pack, texture_depth: float = 0.0, undercut: bool = True, per_face: int = 4,
          ev: Evidence | None = None) -> Evidence:
    """逐面算相对开模方向的拔模角（面与开模方向的夹角 = asin|n·d|，在面内若干点取最小），低于 draft.min 的面列出；
    undercut=True 时再查倒扣：面上的点沿它脱模的方向（n·d>0 走 +d，<0 走 -d，竖直面两个方向任一）打射线，被零件挡住即倒扣。
    假设两板模、沿 ±pull_dir 开模；分型面位置不检查。"""
    pack = _load_pack(pack)
    _need_shape(shape, "拔模检查")
    d = _unit(tuple(float(x) for x in pull_dir))
    if texture_depth < 0:
        raise InputError(f"纹深 {texture_depth} 不能为负", "光面写 0，蚀纹写纹深（mm）")
    ev = ev or Evidence("check.draft", __version__)
    ev.d["params"].update({"pull_dir": list(d), "texture_depth": texture_depth, "undercut": undercut, "per_face": per_face})
    covered, skipped = [], []
    atol = pack.tol("angle") if "angle" in pack.tolerances else 0.0
    need = None
    if "draft.min" in pack and _ensure_auto(pack, "draft.min", covered, skipped):
        v = pack.value("draft.min")
        need = float(v["smooth"]) + (texture_depth / float(v["texture_step_mm"])) * float(v["per_texture_step"] if texture_depth else 0)
        _limit_measure(ev, pack, "draft.min", round(need, 3),
                       f"光面 {v['smooth']}° + 纹深 {texture_depth:g}/{v['texture_step_mm']} × {v['per_texture_step']}°", unit="deg")
    elif "draft.min" not in pack:
        skipped.append("draft.min（包里没有）")
    check_uc = undercut and "undercut.none" in pack and _ensure_auto(pack, "undercut.none", covered, skipped)
    if undercut and "undercut.none" not in pack:
        skipped.append("undercut.none（包里没有）")
    rays = _Rays(shape) if check_uc else None
    normals = _Normals(shape)
    low, uc, rows = [], [], []
    sin_tol = math.sin(math.radians(max(atol, 0.01)))
    for fi, f in enumerate(shape.faces()):
        if f.area < 1e-6:
            continue
        pts = _face_points(f, per_face)
        angs, blocked = [], 0
        for p in pts:
            n = normals.at(f, p)
            s = _dot(n, d)
            angs.append(math.degrees(math.asin(min(1.0, abs(s)))))
            if rays is not None:
                o = tuple(pi + 0.05 * ni for pi, ni in zip(p, n))
                dirs = [d] if s > sin_tol else [tuple(-x for x in d)] if s < -sin_tol else [d, tuple(-x for x in d)]
                if all(rays.hits(o, dd) for dd in dirs):
                    blocked += 1
        verts = f.tessellate(0.05, 0.2)[0]  # 三角化顶点都在曲面上，含边界：曲面（如横孔孔壁）两侧的极值点靠它们取到
        for v in verts[:: max(1, len(verts) // 64)]:
            n = normals.at(f, (v.X, v.Y, v.Z))
            angs.append(math.degrees(math.asin(min(1.0, abs(_dot(n, d))))))
        c = f.center()
        row = {"face": fi, "type": str(f.geom_type).split(".")[-1], "area": round(f.area, 3), "min_draft": round(min(angs), 3),
               "point": _p(pts[0]), "center": _p((c.X, c.Y, c.Z))}
        rows.append(row)
        if need is not None and min(angs) < need - atol:
            low.append(row)
        if blocked:
            uc.append({**row, "blocked_points": blocked, "points": len(pts)})
    ev.measure("面数", len(rows), "个", "面积 > 1e-6 的 B-rep 面")
    if rows:
        ev.measure("最小拔模角", min(r["min_draft"] for r in rows), "deg",
                   f"每个面在三角化顶点（最多 64 个）和 {per_face} 个三角形形心（投到曲面上）处算 asin|n·d| 取最小，"
                   f"d=({','.join(f'{x:g}' for x in d)})")
    if low:
        area = sum(r["area"] for r in low)
        _issue(ev, pack, "draft.min", f"{len(low)} 个面拔模角小于 {need:.2f}°（共 {area:.0f} mm²），最小 {min(r['min_draft'] for r in low):.2f}°",
               where=_examples(low, key=lambda r: -r["area"]))
    if uc:
        area = sum(r["area"] for r in uc)
        _issue(ev, pack, "undercut.none", f"{len(uc)} 个面沿开模方向被挡住（倒扣，共 {area:.0f} mm²），需要滑块/斜顶或改结构",
               where=_examples(uc, key=lambda r: -r["area"]))
    ev.d["details"]["逐面拔模角"] = rows
    ev.d["summary"] = (f"{len(rows)} 个面：拔模不足 {len(low)} 个" + (f"（要求 ≥ {need:.2f}°）" if need is not None else "")
                       + (f"，倒扣 {len(uc)} 个" if check_uc else ""))
    return _finish(ev, pack, covered, skipped,
                   f"按两板模沿 ±({','.join(f'{x:g}' for x in d)}) 开模；每面 {per_face} 个采样点，曲面上采样点之间的拔模角不保证；分型面位置、斜顶滑块方案未查")


def _face_points(f, k: int):
    """面上的 k 个点：三角化后按面积从大到小取三角形形心（保证在修剪后的面内）。"""
    verts, ts = f.tessellate(0.05, 0.2)
    pts = [(v.X, v.Y, v.Z) for v in verts]
    cand = []
    for t in ts:
        a, b, c = pts[t[0]], pts[t[1]], pts[t[2]]
        area = 0.5 * math.sqrt(sum(x * x for x in _cross(tuple(b[i] - a[i] for i in range(3)), tuple(c[i] - a[i] for i in range(3)))))
        cand.append((area, tuple((a[i] + b[i] + c[i]) / 3 for i in range(3))))
    if not cand:
        c = f.center()
        return [(c.X, c.Y, c.Z)]
    cand.sort(key=lambda x: -x[0])
    step = max(1, len(cand) // k)
    return [_project(f, cand[i][1]) for i in range(0, len(cand), step)][:k]


def _project(f, p):
    """把三角形形心投到真实曲面上（形心在弦上，凸曲面处会落进实体里 0.05 以内，2026-12-12 实测会让倒扣射线误判）。"""
    from OCP.BRep import BRep_Tool
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt
    pr = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), BRep_Tool.Surface_s(f.wrapped))
    if pr.NbPoints() == 0:
        return p
    q = pr.NearestPoint()
    return (q.X(), q.Y(), q.Z())


# ====================================================================== 曲面分类（孔、柱、圆角）
def _curved_faces(shape):
    """圆柱/圆锥/圆环/球面的参数与凹凸：concave=True 表示面朝向曲率中心（孔壁、内圆角），False 为外凸（柱、外圆角）。"""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType as ST
    normals = _Normals(shape)
    out = []
    for fi, f in enumerate(shape.faces()):
        if f.area < 1e-6:
            continue
        a = BRepAdaptor_Surface(f.wrapped)
        t = a.GetType()
        p = f.position_at(0.5, 0.5)
        p = (p.X, p.Y, p.Z)
        n = normals.at(f, p)
        if t == ST.GeomAbs_Cylinder:
            cyl = a.Cylinder()
            ax, lo = cyl.Axis().Direction(), cyl.Axis().Location()
            axis, loc = (ax.X(), ax.Y(), ax.Z()), (lo.X(), lo.Y(), lo.Z())
            w = _dot(tuple(p[i] - loc[i] for i in range(3)), axis)
            foot = tuple(loc[i] + w * axis[i] for i in range(3))
            radial = tuple(p[i] - foot[i] for i in range(3))
            v0, v1 = a.FirstVParameter(), a.LastVParameter()
            ends = [tuple(loc[i] + v * axis[i] for i in range(3)) for v in (v0, v1)]
            out.append({"face": fi, "kind": "cylinder", "r": cyl.Radius(), "axis": axis, "loc": loc, "ends": ends,
                        "sweep": math.degrees(a.LastUParameter() - a.FirstUParameter()), "concave": _dot(n, radial) < 0,
                        "area": f.area, "point": p})
        elif t == ST.GeomAbs_Torus:
            tr = a.Torus()
            ax, lo = tr.Axis().Direction(), tr.Axis().Location()
            axis, loc = (ax.X(), ax.Y(), ax.Z()), (lo.X(), lo.Y(), lo.Z())
            rel = tuple(p[i] - loc[i] for i in range(3))
            inplane = tuple(rel[i] - _dot(rel, axis) * axis[i] for i in range(3))
            ln = math.sqrt(_dot(inplane, inplane)) or 1.0
            c_tube = tuple(loc[i] + tr.MajorRadius() * inplane[i] / ln for i in range(3))
            out.append({"face": fi, "kind": "torus", "r": tr.MinorRadius(), "concave": _dot(n, tuple(p[i] - c_tube[i] for i in range(3))) < 0,
                        "area": f.area, "point": p})
        elif t == ST.GeomAbs_Sphere:
            sp = a.Sphere()
            c = sp.Location()
            out.append({"face": fi, "kind": "sphere", "r": sp.Radius(),
                        "concave": _dot(n, (p[0] - c.X(), p[1] - c.Y(), p[2] - c.Z())) < 0, "area": f.area, "point": p})
    return out


def _cylinder_groups(curved):
    """同轴同半径的圆柱面合并（STEP 常把一圈孔壁拆成两半），扫掠角相加，轴向范围合并。"""
    groups = {}
    for c in curved:
        if c["kind"] != "cylinder":
            continue
        ax = c["axis"]
        if (ax[0], ax[1], ax[2]) < (0, 0, 0):
            ax = tuple(-x for x in ax)
        loc = c["loc"]
        foot = tuple(loc[i] - _dot(loc, ax) * ax[i] for i in range(3))
        key = (round(c["r"], 3), tuple(round(x, 4) for x in ax), tuple(round(x, 2) for x in foot), c["concave"])
        g = groups.setdefault(key, {"r": c["r"], "axis": ax, "foot": foot, "concave": c["concave"], "sweep": 0.0,
                                    "w": [], "faces": [], "area": 0.0})
        g["sweep"] += c["sweep"]
        g["faces"].append(c["face"])
        g["area"] += c["area"]
        g["w"] += [_dot(e, ax) for e in c["ends"]]
    out = []
    for g in groups.values():
        w0, w1 = min(g["w"]), max(g["w"])
        g["w0"], g["w1"] = w0, w1
        g["depth"] = w1 - w0
        g["center"] = tuple(g["foot"][i] + 0.5 * (w0 + w1) * g["axis"][i] for i in range(3))
        out.append(g)
    return out


# ====================================================================== 3 圆角 / 尖角
def min_radius(shape, pack, wall: float | None = None, depth: float | None = None, tool_axis=None,
               outer: bool = True, ev: Evidence | None = None) -> Evidence:
    """内凹尖角（两面夹角处没有圆角）与内圆角半径是否满足 radius.inner.min；outer=True 时外凸尖角对 radius.outer.min 给提示。
    tool_axis（机加工）：只查与刀轴平行的内凹棱和内圆角（立铣刀做不出的竖直内角），底面与侧壁的交线不算。
    wall：壁厚（LimitSpec 的 per_thickness）；depth：型腔深度（per_depth）。"""
    pack = _load_pack(pack)
    _need_shape(shape, "圆角检查")
    from build123d import Edge, Face
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.collections import IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as EdgeFaceMap
    from build123d.topology.shape_core import downcast
    ev = ev or Evidence("check.min_radius", __version__)
    ax = _unit(tuple(float(x) for x in tool_axis)) if tool_axis is not None else None
    ev.d["params"].update({"wall": wall, "depth": depth, "tool_axis": list(ax) if ax else None, "outer": outer})
    covered, skipped = [], []
    need_in = need_out = None
    if "radius.inner.min" in pack and _ensure_auto(pack, "radius.inner.min", covered, skipped):
        need_in, f_in, miss = limit(pack.value("radius.inner.min"), t=wall, H=depth)
        _limit_measure(ev, pack, "radius.inner.min", need_in, f_in, missing=miss)
    elif "radius.inner.min" not in pack:
        skipped.append("radius.inner.min（包里没有）")
    if outer and "radius.outer.min" in pack and _ensure_auto(pack, "radius.outer.min", covered, skipped):
        need_out, f_out, miss = limit(pack.value("radius.outer.min"), t=wall, H=depth)
        _limit_measure(ev, pack, "radius.outer.min", need_out, f_out, missing=miss)
    tol = pack.tol("length") if "length" in pack.tolerances else 0.0
    cos_par = math.cos(math.radians(10))
    # 圆角面
    small_in, small_out = [], []
    for c in _curved_faces(shape):
        partial = c["kind"] != "cylinder" or c["sweep"] < 270
        if not partial:
            continue
        if ax is not None and not (c["kind"] == "cylinder" and abs(_dot(c["axis"], ax)) > cos_par):
            continue
        row = {"face": c["face"], "kind": c["kind"], "r": round(c["r"], 4), "p": c["point"], "n": (0, 0, 0)}
        if c["concave"] and need_in is not None and c["r"] < need_in - tol:
            small_in.append(row)
        if not c["concave"] and need_out is not None and c["r"] < need_out - tol:
            small_out.append(row)
    # 尖棱：两相邻面法线夹角 > 10°，用 q = p + ε(n1 − n2) 是否在实体内判断凹凸（在内 → 内凹）
    emap = EdgeFaceMap()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, emap)
    normals = _Normals(shape)
    sharp_in, sharp_out, n_edges = [], [], 0
    for i in range(1, emap.Extent() + 1):
        fl = emap.FindFromIndex(i)
        if fl.Extent() != 2:
            continue
        f1, f2 = (downcast(x) for x in fl)
        if f1.IsSame(f2):
            continue  # 圆柱接缝
        e = downcast(emap.FindKey(i))
        E, F1, F2 = Edge(e), Face(f1), Face(f2)
        if E.length < 1e-4:
            continue
        n_edges += 1
        pm = E.position_at(0.5)
        tv = E.tangent_at(0.5)
        n1, n2 = normals.at(F1, (pm.X, pm.Y, pm.Z)), normals.at(F2, (pm.X, pm.Y, pm.Z))
        cosang = max(-1.0, min(1.0, _dot(n1, n2)))
        if cosang > math.cos(math.radians(10)):
            continue  # 相切或近似相切（圆角过渡），不是尖棱
        if ax is not None and abs(_dot((tv.X, tv.Y, tv.Z), ax)) < cos_par:
            continue
        eps = min(0.02, 0.1 * E.length)
        q = tuple(getattr(pm, k) + eps * (a - b) for k, a, b in zip("XYZ", n1, n2))
        concave = normals.inside(q)
        row = {"edge": i, "angle_between_faces": round(180 - math.degrees(math.acos(cosang)), 2) if not concave
               else round(180 + math.degrees(math.acos(cosang)), 2), "length": round(E.length, 3),
               "p": (pm.X, pm.Y, pm.Z), "n": tuple((a + b) / 2 for a, b in zip(n1, n2))}
        (sharp_in if concave else sharp_out).append(row)
    ev.measure("检查的棱数", n_edges, "条", "两侧各有一个面的 B-rep 棱（去掉接缝和极短棱）")
    ev.measure("内凹尖棱数", len(sharp_in), "条", "两面法线夹角 > 10° 且 p+ε(n1−n2) 落在实体内（OCC 实体分类）的棱"
               + ("，只计与刀轴平行的" if ax else ""))
    ev.measure("外凸尖棱数", len(sharp_out), "条", "两面法线夹角 > 10° 且 p+ε(n1−n2) 落在实体外的棱")
    if need_in is not None:
        if sharp_in:
            _issue(ev, pack, "radius.inner.min", f"{len(sharp_in)} 条内凹尖棱没有圆角（R0 < 要求 R{need_in:g}）",
                   where=_examples(sharp_in, key=lambda r: -r["length"]))
        if small_in:
            _issue(ev, pack, "radius.inner.min", f"{len(small_in)} 个内圆角面半径小于 R{need_in:g}，最小 R{min(r['r'] for r in small_in):g}",
                   where=_examples(small_in, key=lambda r: r["r"]))
    if need_out is not None:
        if sharp_out:
            _issue(ev, pack, "radius.outer.min", f"{len(sharp_out)} 条外凸尖棱没有圆角（要求外圆角 ≥ R{need_out:g}）",
                   where=_examples(sharp_out, key=lambda r: -r["length"]))
        if small_out:
            _issue(ev, pack, "radius.outer.min", f"{len(small_out)} 个外圆角面半径小于 R{need_out:g}，最小 R{min(r['r'] for r in small_out):g}",
                   where=_examples(small_out, key=lambda r: r["r"]))
    ev.d["details"].update({"内凹尖棱": [{k: v for k, v in r.items() if k != "n"} for r in sharp_in],
                            "外凸尖棱": [{k: v for k, v in r.items() if k != "n"} for r in sharp_out],
                            "过小内圆角": small_in, "过小外圆角": small_out})
    ev.d["summary"] = f"内凹尖棱 {len(sharp_in)} 条、过小内圆角 {len(small_in)} 个；外凸尖棱 {len(sharp_out)} 条、过小外圆角 {len(small_out)} 个"
    return _finish(ev, pack, covered, skipped,
                   f"查了 {n_edges} 条棱和全部部分圆柱/圆环/球面圆角面；样条等自由曲面圆角不认（看 measure.section 的拟合半径）"
                   + ("；只查与刀轴平行的棱和圆角" if ax else ""))


sharp_edges = min_radius  # 同一个检查的别名：尖棱（内凹/外凸）清单就在 min_radius 的证据里


# ====================================================================== 4 孔
def holes(shape, pack, thickness: float | None = None, material: str | None = None, process: str | None = None,
          directions: int = 24, ev: Evidence | None = None) -> Evidence:
    """孔（内凹整圈圆柱，扫掠 > 270°）与柱（外凸整圈圆柱）：
    孔径（hole.diameter.min）、柱径（pin.diameter.min）、深径比（hole.depth_ratio.max，盲/通孔沿轴线打射线判断）、
    孔边到零件边（hole.edge_distance.min：孔深中点处沿径向 directions 个方向打射线，第一段实体长度；穿到别的孔的方向不算边距）、
    孔间距（hole.spacing.min：轴线平行且轴向范围重叠的孔，轴距 − 两半径）；
    孔外同轴有外凸圆柱的算螺丝柱：柱外径（boss.od）、柱壁 (外径−孔径)/2（boss.wall.max），柱壁不再当孔边距。
    thickness：壁厚/板厚 t（LimitSpec 的 per_thickness）；material/process：规则按材料/工艺分表时用。"""
    pack = _load_pack(pack)
    _need_shape(shape, "孔检查")
    ev = ev or Evidence("check.holes", __version__)
    ev.d["params"].update({"thickness": thickness, "material": material, "process": process, "directions": directions})
    covered, skipped = [], []
    key = material if material is not None else process
    tol = pack.tol("length") if "length" in pack.tolerances else 0.0
    groups = _cylinder_groups(_curved_faces(shape))
    hs = [g for g in groups if g["concave"] and g["sweep"] > 270]
    pins = [g for g in groups if not g["concave"] and g["sweep"] > 270]
    rays = _Rays(shape)
    for g in hs:  # 盲孔/通孔：从孔中心沿轴线两个方向打射线，半个孔深内碰到材料 → 那一端封闭
        closed = 0
        for s in (1, -1):
            hh = rays.hits(g["center"], tuple(s * x for x in g["axis"]))
            if hh and hh[0] <= g["depth"] / 2 + 0.05:
                closed += 1
        g["through"] = closed == 0
    # 同轴凸柱 → 螺丝柱
    for g in hs:
        g["boss"] = None
        for pn in pins:
            if abs(abs(_dot(g["axis"], pn["axis"])) - 1) < 1e-6 and pn["r"] > g["r"]:
                rel = tuple(pn["foot"][i] - g["foot"][i] for i in range(3))
                if math.sqrt(_dot(rel, rel)) < 1e-3 and min(g["w1"], pn["w1"]) > max(g["w0"], pn["w0"]):
                    if g["boss"] is None or pn["r"] < g["boss"]["r"]:
                        g["boss"] = pn
    # 径向射线量孔边距
    for g in hs:
        e1, e2 = _perp_basis(g["axis"])
        best, bestp = None, None
        for k in range(directions):
            a = 2 * math.pi * k / directions
            dvec = tuple(math.cos(a) * e1[i] + math.sin(a) * e2[i] for i in range(3))
            hh = rays.hits(g["center"], dvec)
            if len(hh) < 2 or abs(hh[0] - g["r"]) > 0.05 + 0.01 * g["r"]:
                continue
            q = tuple(g["center"][i] + hh[1] * dvec[i] for i in range(3))
            if _on_other_cylinder(q, g, groups):
                continue
            lig = hh[1] - hh[0]
            if best is None or lig < best:
                best, bestp = lig, q
        g["edge"], g["edge_point"] = best, bestp
    # 孔间距（平行孔）
    for g in hs:
        g["spacing"], g["neighbor"] = None, None
        for h2 in hs:
            if h2 is g or abs(abs(_dot(g["axis"], h2["axis"])) - 1) > 1e-6:
                continue
            rel = tuple(h2["foot"][i] - g["foot"][i] for i in range(3))
            rel = tuple(rel[i] - _dot(rel, g["axis"]) * g["axis"][i] for i in range(3))
            dist = math.sqrt(_dot(rel, rel))
            if dist < 1e-3:
                continue  # 同轴（沉头孔 + 通孔）
            sgn = 1 if _dot(g["axis"], h2["axis"]) > 0 else -1
            w0, w1 = sorted((sgn * h2["w0"], sgn * h2["w1"]))
            if min(g["w1"], w1) <= max(g["w0"], w0):
                continue
            sp = dist - g["r"] - h2["r"]
            if g["spacing"] is None or sp < g["spacing"]:
                g["spacing"], g["neighbor"] = sp, h2
    rows = []
    for i, g in enumerate(hs, 1):
        g["id"] = f"H{i}"
        rows.append({"id": g["id"], "faces": g["faces"], "D": round(2 * g["r"], 4), "depth": round(g["depth"], 4),
                     "D_pair": round(2 * max(g["r"], g["neighbor"]["r"]), 4) if g["neighbor"] else round(2 * g["r"], 4),
                     "through": g["through"], "center": _p(g["center"], 3), "axis": _p(g["axis"], 4),
                     "edge_distance": None if g["edge"] is None else round(g["edge"], 4),
                     "spacing": None if g["spacing"] is None else round(g["spacing"], 4),
                     "boss_od": round(2 * g["boss"]["r"], 4) if g["boss"] else None})
    prow = [{"id": f"P{i}", "faces": pn["faces"], "D": round(2 * pn["r"], 4), "height": round(pn["depth"], 4),
             "center": _p(pn["center"], 3), "axis": _p(pn["axis"], 4)} for i, pn in enumerate(pins, 1)]
    ev.measure("孔数", len(hs), "个", "内凹、扫掠角之和 > 270° 的同轴同径圆柱面组")
    ev.measure("柱数", len(pins), "个", "外凸、扫掠角之和 > 270° 的同轴同径圆柱面组")
    for r in rows[:200]:
        src = {"hole": r["id"], "faces": r["faces"], "center": r["center"], "axis": r["axis"]}
        ev.measure(f"{r['id']} 孔径", r["D"], "mm", "圆柱面参数半径 × 2", source=src)
        ev.measure(f"{r['id']} 孔深", r["depth"], "mm", "孔壁圆柱面轴向参数范围", source=src)
        if r["edge_distance"] is not None:
            ev.measure(f"{r['id']} 孔边到零件边", r["edge_distance"], "mm",
                       f"孔深中点沿径向 {directions} 个方向打射线，第一段实体长度的最小值（穿到别的孔的方向除外）", basis="derived", source=src)
        if r["spacing"] is not None:
            ev.measure(f"{r['id']} 到最近孔的孔边距", r["spacing"], "mm", "平行孔轴线间距 − 两孔半径", basis="derived", source=src)
    # ---- 规则比较
    def rule_limit(rid, D=None, tval=thickness):
        spec, k, assumed = pick(pack, rid, key)
        return (*limit(spec, t=tval, D=D), k, assumed)

    def run(rid, items, value_of, d_of, msg, cmp="lt"):
        if rid not in pack:
            skipped.append(f"{rid}（包里没有）")
            return
        if not _ensure_auto(pack, rid, covered, skipped) or not items:
            return
        bad, shown = [], False
        for it in items:
            val = value_of(it)
            if val is None:
                continue
            lim, formula, miss, k, assumed = rule_limit(rid, D=d_of(it))
            if not shown:
                _limit_measure(ev, pack, rid, lim, formula, assumed=assumed, key=k, missing=miss)
                shown = True
            if (val < lim - tol) if cmp == "lt" else (val > lim + tol):
                bad.append({"id": it["id"], "value": round(val, 4), "limit": round(lim, 4), "p": it["center"], "n": it["axis"]})
        if bad:
            _issue(ev, pack, rid, msg(bad), where=_examples(bad, key=lambda r: r["value"] - r["limit"] if cmp == "lt" else r["limit"] - r["value"]))

    run("hole.diameter.min", [dict(r, center=g["center"], axis=g["axis"]) for r, g in zip(rows, hs)], lambda it: it["D"],
        lambda it: it["D"], lambda b: f"{len(b)} 个孔孔径小于下限，最小 Ø{min(x['value'] for x in b):g}")
    run("pin.diameter.min", [dict(r, center=pn["center"], axis=pn["axis"]) for r, pn in zip(prow, pins)], lambda it: it["D"],
        lambda it: it["D"], lambda b: f"{len(b)} 根柱直径小于下限，最小 Ø{min(x['value'] for x in b):g}")
    no_boss = [dict(r, center=g["center"], axis=g["axis"]) for r, g in zip(rows, hs) if g["boss"] is None]
    run("hole.edge_distance.min", no_boss, lambda it: it["edge_distance"], lambda it: it["D"],
        lambda b: f"{len(b)} 个孔离零件边太近，最近 {min(x['value'] for x in b):.2f} mm")
    run("hole.spacing.min", [dict(r, center=g["center"], axis=g["axis"]) for r, g in zip(rows, hs)], lambda it: it["spacing"],
        lambda it: it["D_pair"],
        lambda b: f"{len(b)} 个孔与相邻孔太近，最近孔边距 {min(x['value'] for x in b):.2f} mm")
    if "hole.depth_ratio.max" in pack:
        if _ensure_auto(pack, "hole.depth_ratio.max", covered, skipped) and hs:
            v = pack.value("hole.depth_ratio.max")
            _limit_measure(ev, pack, "hole.depth_ratio.max", v, "盲孔/通孔 深÷径 上限", unit="比值")
            bad = []
            for r, g in zip(rows, hs):
                lim = float(v["through"] if g["through"] else v["blind"])
                ratio = g["depth"] / (2 * g["r"])
                if ratio > lim + 1e-6:
                    bad.append({"id": r["id"], "value": round(ratio, 3), "limit": lim, "through": g["through"], "p": g["center"], "n": g["axis"]})
            if bad:
                _issue(ev, pack, "hole.depth_ratio.max", f"{len(bad)} 个孔深径比超限，最大 {max(x['value'] for x in bad):.2f}",
                       where=_examples(bad, key=lambda r: -r["value"]))
    else:
        skipped.append("hole.depth_ratio.max（包里没有）")
    bosses = [(r, g) for r, g in zip(rows, hs) if g["boss"] is not None]
    for r, g in bosses:
        ev.measure(f"{r['id']} 螺丝柱外径", r["boss_od"], "mm", "与孔同轴的外凸圆柱面半径 × 2", source={"hole": r["id"]})
        ev.measure(f"{r['id']} 螺丝柱壁厚", round(g["boss"]["r"] - g["r"], 4), "mm", "(柱外径 − 孔径) / 2", basis="derived", source={"hole": r["id"]})
    _boss_rules(ev, pack, [{"id": r["id"], "od": 2 * g["boss"]["r"], "hole": 2 * g["r"], "p": g["center"], "n": g["axis"]} for r, g in bosses],
                thickness, covered, skipped, tol)
    ev.d["details"].update({"孔": rows, "柱": prow})
    ev.d["summary"] = f"孔 {len(hs)} 个（通孔 {sum(g['through'] for g in hs)}）、柱 {len(pins)} 根、螺丝柱 {len(bosses)} 个；问题 {len(ev.d['issues'])} 条"
    return _finish(ev, pack, covered, skipped,
                   "只认整圈圆柱孔/柱（腰形孔、方孔、锥孔不认）；孔边距按孔深中点一圈射线量，离边最近处可能在两条射线之间（方向越多越准）；"
                   "孔间距只算轴线平行的孔")


def _on_other_cylinder(q, g, groups, tol=0.02) -> bool:
    for h in groups:
        if h is g or not h["concave"]:
            continue
        rel = tuple(q[i] - h["foot"][i] for i in range(3))
        w = _dot(rel, h["axis"])
        if w < h["w0"] - tol or w > h["w1"] + tol:
            continue
        rad = tuple(rel[i] - w * h["axis"][i] for i in range(3))
        if abs(math.sqrt(_dot(rad, rad)) - h["r"]) < tol:
            return True
    return False


def _boss_rules(ev, pack, bosses, wall, covered, skipped, tol):
    if not bosses:
        return
    if "boss.od" in pack and _ensure_auto(pack, "boss.od", covered, skipped):
        k = float(pack.value("boss.od")["min_ratio_to_hole"])
        _limit_measure(ev, pack, "boss.od", k, "外径 ≥ k × 孔径", unit="倍")
        bad = [{"id": b["id"], "value": round(b["od"], 3), "limit": round(k * b["hole"], 3), "p": b["p"], "n": b["n"]}
               for b in bosses if b["od"] < k * b["hole"] - tol]
        if bad:
            _issue(ev, pack, "boss.od", f"{len(bad)} 个螺丝柱外径小于 {k:g} 倍孔径", where=_examples(bad, key=lambda r: r["value"]))
    if "boss.wall.max" in pack and _ensure_auto(pack, "boss.wall.max", covered, skipped):
        k = float(pack.value("boss.wall.max")["max_ratio"])
        if wall is None:
            raise InputError("检查螺丝柱壁厚（boss.wall.max）需要名义壁厚", "传 wall/thickness=名义壁厚（命令行 --wall），或先跑 wall_thickness 取中位数")
        _limit_measure(ev, pack, "boss.wall.max", round(k * wall, 4), f"{k:g} × 名义壁厚 {wall:g}")
        bad = [{"id": b["id"], "value": round((b["od"] - b["hole"]) / 2, 3), "limit": round(k * wall, 3), "p": b["p"], "n": b["n"]}
               for b in bosses if (b["od"] - b["hole"]) / 2 > k * wall + tol]
        if bad:
            _issue(ev, pack, "boss.wall.max", f"{len(bad)} 个螺丝柱柱壁厚于 {k:g} 倍名义壁厚（{k * wall:.2f} mm），外表面易缩痕",
                   where=_examples(bad, key=lambda r: -r["value"]))


# ====================================================================== 5 注塑特征清单（筋、柱、止口）
def _read_info(info) -> dict:
    if isinstance(info, dict):
        return info
    p = Path(info)
    if not p.is_file():
        raise InputError(f"找不到清单文件 {p}", "给建模工具输出的 JSON 清单路径")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise InputError(f"清单不是合法 JSON：{p}（{e}）", "修正 JSON 语法后重试") from e


def molding_features(info, pack, ev: Evidence | None = None) -> Evidence:
    """注塑件特征清单检查（清单由建模工具给出，本工具不认零件）。清单格式：
    {"material": "ABS", "wall": 2.0, "ribs": [{"id", "thickness", "height"}], "bosses": [{"id", "od", "hole"}],
     "lip": {"gap": 0.1}}（各项可缺，缺的项跳过）。"""
    pack = _load_pack(pack)
    info = _read_info(info)
    ev = ev or Evidence("check.molding_features", __version__)
    ev.d["params"].update({"info": info})
    covered, skipped = [], []
    tol = pack.tol("length") if "length" in pack.tolerances else 0.0
    t, mat = info.get("wall"), info.get("material")
    if t is None:
        raise InputError("清单里没有 wall（名义壁厚）", "在清单里写 \"wall\": 名义壁厚（mm）")
    t = float(t)
    ev.measure("名义壁厚", t, "mm", "建模清单给定")
    if "wall.nominal" in pack and _ensure_auto(pack, "wall.nominal", covered, skipped):
        rng_, k, assumed = pick(pack, "wall.nominal", mat)
        _limit_measure(ev, pack, "wall.nominal", rng_, "", assumed=assumed, key=k)
        if not (rng_[0] - tol <= t <= rng_[1] + tol):
            _issue(ev, pack, "wall.nominal", f"名义壁厚 {t:g} mm 不在 {k} 推荐范围 {rng_[0]:g}~{rng_[1]:g} mm", where={"wall": t, "material": k})
    for rb in info.get("ribs", []):
        rid_ = rb.get("id", "rib")
        ev.measure(f"筋 {rid_} 厚", rb["thickness"], "mm", "建模清单给定", source={"rib": rid_})
        ev.measure(f"筋 {rid_} 高", rb["height"], "mm", "建模清单给定", source={"rib": rid_})
        if "rib.thickness" in pack and _ensure_auto(pack, "rib.thickness", covered, skipped):
            v, k, _ = pick(pack, "rib.thickness", mat)
            lo, hi = float(v["min_ratio"]) * t, float(v["max_ratio"]) * t
            if not (lo - tol <= rb["thickness"] <= hi + tol):
                _issue(ev, pack, "rib.thickness", f"筋 {rid_} 厚 {rb['thickness']:g} mm，应为壁厚的 {v['min_ratio']:g}~{v['max_ratio']:g} 倍（{lo:.2f}~{hi:.2f} mm）",
                       where={"rib": rid_, "value": rb["thickness"], "range": [round(lo, 3), round(hi, 3)]})
        if "rib.height.max" in pack and _ensure_auto(pack, "rib.height.max", covered, skipped):
            k = float(pack.value("rib.height.max")["max_ratio"])
            if rb["height"] > k * t + tol:
                _issue(ev, pack, "rib.height.max", f"筋 {rid_} 高 {rb['height']:g} mm 超过 {k:g} 倍壁厚（{k * t:.2f} mm）",
                       where={"rib": rid_, "value": rb["height"], "limit": k * t})
    bosses = [{"id": b.get("id", "boss"), "od": float(b["od"]), "hole": float(b["hole"]), "p": (0, 0, 0), "n": (0, 0, 0)}
              for b in info.get("bosses", [])]
    for b in bosses:
        ev.measure(f"螺丝柱 {b['id']} 外径", b["od"], "mm", "建模清单给定", source={"boss": b["id"]})
        ev.measure(f"螺丝柱 {b['id']} 孔径", b["hole"], "mm", "建模清单给定", source={"boss": b["id"]})
    _boss_rules(ev, pack, bosses, t, covered, skipped, tol)
    for it in ev.d["issues"]:  # 清单检查没有坐标
        for ex in it["where"].get("examples", []):
            ex.pop("point", None)
            ex.pop("normal", None)
    lip = info.get("lip")
    if lip and "gap" in lip and "lip.gap" in pack and _ensure_auto(pack, "lip.gap", covered, skipped):
        lo, hi = pack.value("lip.gap")
        ev.measure("止口单边间隙", lip["gap"], "mm", "建模清单给定")
        _limit_measure(ev, pack, "lip.gap", [lo, hi], "")
        if not (lo - tol <= lip["gap"] <= hi + tol):
            _issue(ev, pack, "lip.gap", f"止口单边间隙 {lip['gap']:g} mm 不在 {lo:g}~{hi:g} mm", where={"value": lip["gap"], "range": [lo, hi]})
    for rid in ("rib.thickness", "rib.height.max", "boss.od", "boss.wall.max", "lip.gap"):
        if rid not in pack and f"{rid}（包里没有）" not in skipped:
            skipped.append(f"{rid}（包里没有）")
    ev.d["summary"] = f"筋 {len(info.get('ribs', []))} 条、螺丝柱 {len(bosses)} 个、止口 {'有' if lip else '无'}；问题 {len(ev.d['issues'])} 条"
    return _finish(ev, pack, sorted(set(covered), key=covered.index), skipped,
                   "只查清单里给出的特征尺寸，不量几何；几何实测用 wall_thickness / holes")


# ====================================================================== 6 钣金
def sheet_metal(info, pack, ev: Evidence | None = None) -> Evidence:
    """钣金清单检查（清单由建模工具给出，本工具不认零件）。清单格式：
    {"material": "SPCC", "thickness": 1.5,
     "bends": [{"id": "B1", "inner_radius": 1.5, "angle": 90, "flange": 10, "relief": {"width": 2, "depth": 4}}],
     "holes": [{"id": "H1", "diameter": 5, "to_bend": 6, "to_edge": 4, "to_hole": 8, "bend": "B1"}]}
    flange 量法、to_bend 量法以规则包 bend.flange.min / hole.bend_distance.min 的 note 为准。"""
    pack = _load_pack(pack)
    info = _read_info(info)
    ev = ev or Evidence("check.sheet_metal", __version__)
    ev.d["params"].update({"info": info})
    covered, skipped = [], []
    tol = pack.tol("length") if "length" in pack.tolerances else 0.0
    if "thickness" not in info or "material" not in info:
        raise InputError("钣金清单需要 thickness（板厚）和 material（材料）", "在清单里写 \"thickness\": 板厚, \"material\": \"SPCC\" 等")
    t, mat = float(info["thickness"]), str(info["material"])
    ev.measure("板厚", t, "mm", "建模清单给定")
    bends = {b.get("id", f"B{i}"): b for i, b in enumerate(info.get("bends", []), 1)}
    if "sheet.thickness.series" in pack and _ensure_auto(pack, "sheet.thickness.series", covered, skipped):
        v, k, assumed = pick(pack, "sheet.thickness.series", mat)
        _limit_measure(ev, pack, "sheet.thickness.series", v, "", unit="mm", key=k, assumed=assumed)
        series = v.get("preferred") if isinstance(v, dict) else v
        rng_ = v.get("range") if isinstance(v, dict) else None
        if rng_ and not (rng_[0] - tol <= t <= rng_[1] + tol):
            _issue(ev, pack, "sheet.thickness.series", f"板厚 {t:g} mm 超出 {k} 常用范围 {rng_[0]:g}~{rng_[1]:g} mm", where={"thickness": t})
        elif series and not any(abs(t - s) <= tol for s in series):
            _issue(ev, pack, "sheet.thickness.series", f"板厚 {t:g} mm 不在 {k} 常用厚度系列里（{', '.join(f'{s:g}' for s in series)}）",
                   where={"thickness": t})
    rr = {}
    for bid, b in bends.items():
        r = float(b["inner_radius"])
        rr[bid] = r
        ev.measure(f"折弯 {bid} 内半径", r, "mm", "建模清单给定", source={"bend": bid})
        if "bend.radius.min" in pack and _ensure_auto(pack, "bend.radius.min", covered, skipped):
            spec, k, assumed = pick(pack, "bend.radius.min", mat)
            lim, formula, miss = limit(spec, t=t)
            if r < lim - tol:
                _issue(ev, pack, "bend.radius.min", f"折弯 {bid} 内半径 R{r:g} 小于 {k} 最小值 R{lim:g}（{formula}，t={t:g}）",
                       where={"bend": bid, "value": r, "limit": round(lim, 4)})
        if "flange" in b and "bend.flange.min" in pack and _ensure_auto(pack, "bend.flange.min", covered, skipped):
            lim, formula, miss = limit(pack.value("bend.flange.min"), t=t, r=r)
            ev.measure(f"折弯 {bid} 翻边高度", b["flange"], "mm", "建模清单给定", source={"bend": bid})
            if b["flange"] < lim - tol:
                _issue(ev, pack, "bend.flange.min", f"折弯 {bid} 翻边高度 {b['flange']:g} mm 小于 {lim:g} mm（{formula}）",
                       where={"bend": bid, "value": b["flange"], "limit": round(lim, 4)})
        if "relief" in b and "bend.relief.min" in pack and _ensure_auto(pack, "bend.relief.min", covered, skipped):
            v = pack.value("bend.relief.min")
            for dim, zh in (("width", "宽"), ("depth", "深")):
                if dim in b["relief"]:
                    lim, formula, miss = limit(v[dim], t=t, r=r)
                    if b["relief"][dim] < lim - tol:
                        _issue(ev, pack, "bend.relief.min", f"折弯 {bid} 让位槽{zh} {b['relief'][dim]:g} mm 小于 {lim:g} mm（{formula}）",
                               where={"bend": bid, dim: b["relief"][dim], "limit": round(lim, 4)})
        if "bend.k_factor" in pack and _ensure_auto(pack, "bend.k_factor", covered, skipped):
            ang = float(b.get("angle", 90))
            kf = next((s["k"] for s in pack.value("bend.k_factor") if r / t <= s["r_over_t_max"]), None)
            if kf is None:
                raise UnsupportedError(f"K 因子表覆盖不到 r/t = {r / t:.2f}", "在规则包 bend.k_factor 末段补 r_over_t_max: 999")
            ba = math.pi * (r + kf * t) * ang / 180
            ossb = (r + t) * math.tan(math.radians(ang) / 2)
            ev.measure(f"折弯 {bid} K 因子", kf, "", f"按 r/t = {r / t:.2f} 查 bend.k_factor 分段表", basis=_rule_basis(pack, "bend.k_factor"), source={"bend": bid})
            ev.measure(f"折弯 {bid} 折弯补偿 BA", round(ba, 4), "mm", f"π·(r + K·t)·{ang:g}/180", basis="derived", source={"bend": bid})
            ev.measure(f"折弯 {bid} 折弯扣除 BD", round(2 * ossb - ba, 4), "mm", "2·(r + t)·tan(角度/2) − BA", basis="derived", source={"bend": bid})
    for i, h in enumerate(info.get("holes", []), 1):
        hid = h.get("id", f"H{i}")
        D = float(h["diameter"])
        r = rr.get(h.get("bend"), min(rr.values()) if rr else None)
        ev.measure(f"孔 {hid} 直径", D, "mm", "建模清单给定", source={"hole": hid})
        checks = (("hole.diameter.min", D, "孔径"), ("hole.bend_distance.min", h.get("to_bend"), "孔边到折弯处"),
                  ("hole.edge_distance.min", h.get("to_edge"), "孔边到板边"), ("hole.spacing.min", h.get("to_hole"), "孔边到相邻孔边"))
        for rid, val, zh in checks:
            if val is None or rid not in pack or not _ensure_auto(pack, rid, covered, skipped):
                continue
            spec, k, assumed = pick(pack, rid, mat)
            if rid == "hole.bend_distance.min" and r is None and "per_radius" in json.dumps(spec):
                raise InputError(f"孔 {hid} 的 to_bend 需要对应折弯的内半径", "在孔里写 \"bend\": 折弯 id，并在 bends 里给 inner_radius")
            lim, formula, miss = limit(spec, t=t, r=r, D=D)
            if rid != "hole.diameter.min":
                ev.measure(f"孔 {hid} {zh}", val, "mm", "建模清单给定", source={"hole": hid})
            if float(val) < lim - tol:
                _issue(ev, pack, rid, f"孔 {hid} {zh} {val:g} mm 小于 {lim:g} mm（{formula}，t={t:g}"
                       + (f"，r={r:g}" if r is not None and "r" in formula else "") + f"，D={D:g}）",
                       where={"hole": hid, "value": val, "limit": round(lim, 4)})
    for rid in ("sheet.thickness.series", "bend.radius.min", "bend.flange.min", "bend.relief.min", "bend.k_factor",
                "hole.diameter.min", "hole.bend_distance.min", "hole.edge_distance.min", "hole.spacing.min"):
        if rid not in pack:
            skipped.append(f"{rid}（包里没有）")
    covered = sorted(set(covered), key=covered.index)
    for rid in covered:
        if rid in ("bend.k_factor", "sheet.thickness.series"):
            continue
        spec = pack.value(rid)
        ev.measure(f"{rid} 规则取值", json.dumps(spec, ensure_ascii=False), "", f"规则包 {pack.id} 原值（按 t、r、D 代入）",
                   basis=_rule_basis(pack, rid), source={"rule": rid})
    ev.d["summary"] = f"{mat} 板厚 {t:g}：折弯 {len(bends)} 处、孔 {len(info.get('holes', []))} 个；问题 {len(ev.d['issues'])} 条"
    return _finish(ev, pack, covered, skipped, "只查清单里给出的数值，不量几何；清单里没写的距离不检查")


# ====================================================================== 7 可打印性
def printability(obj, pack, process: str = "fdm", printer: str | None = None, up=(0, 0, 1), samples: int = 600,
                 seed: int = 0, ev: Evidence | None = None) -> Evidence:
    """打印前检查：网格闭合、最小壁厚（wall.min，全部表面射线采样）、悬垂（overhang.max_angle：朝下的面与竖直方向夹角超限的面积，
    贴打印平台的面不算）、最小孔径/柱径（hole.diameter.min / pin.diameter.min，B-rep 才查）、机型成型尺寸（build.volume，给 printer 时查）。"""
    pack = _load_pack(pack)
    np = _np()
    from .io import to_trimesh
    from .measure import mesh_check
    ev = ev or Evidence("check.printability", __version__)
    ev.d["params"].update({"process": process, "printer": printer, "up": list(up), "samples": samples, "seed": seed})
    covered, skipped = [], []
    mesh = obj if _is_mesh(obj) else to_trimesh(obj, 0.05, 0.2)
    mc = mesh_check(mesh)
    ev.measure("网格闭合", mc["闭合"], "", "trimesh is_watertight")
    ev.measure("破边数", mc["破边数"], "条", "只被 1 个三角面使用的边")
    if not mc["闭合"]:
        ev.issue("warning", "mesh.not_watertight", f"网格不闭合：破边 {mc['破边数']} 条", rule="几何事实（切片软件要求封闭网格）",
                 next_step="回建模脚本找没接上的部件，重新导出")
    # 壁厚
    if "wall.min" in pack:
        sub = wall_thickness(obj, pack, process=process, samples=samples, skin="all", seed=seed)
        sd = sub.to_dict()
        for m in sd["measurements"]:
            if m["name"].startswith("壁厚") or m["name"].startswith("wall.min"):
                ev.measure(m["name"], m["value"], m["unit"], m["method"], basis=m["basis"], source=m["source"])
        for it in sd["issues"]:
            if it["code"] == "wall.min":
                ev.d["issues"].append(it)
        covered += [x for x in ("wall.min",) if pack.auto(x)]
        if not pack.auto("wall.min"):
            skipped.append(f"wall.min（{pack.rule('wall.min')['check']}）")
    else:
        skipped.append("wall.min（包里没有）")
    # 悬垂
    if "overhang.max_angle" in pack and _ensure_auto(pack, "overhang.max_angle", covered, skipped):
        amax, k, assumed = pick(pack, "overhang.max_angle", process)
        atol = pack.tol("angle") if "angle" in pack.tolerances else 0.0
        _limit_measure(ev, pack, "overhang.max_angle", float(amax), "面与竖直方向夹角上限", unit="deg", key=k, assumed=assumed)
        u = np.asarray(_unit(tuple(float(x) for x in up)))
        nrm = np.asarray(mesh.face_normals)
        area = np.asarray(mesh.area_faces)
        s = -(nrm @ u)
        ang = np.degrees(np.arcsin(np.clip(s, -1, 1)))  # 朝下的面：与竖直方向的夹角；竖直壁 0°，朝下水平面 90°
        h = np.asarray(mesh.triangles) @ u
        zmin = float((np.asarray(mesh.vertices) @ u).min())
        on_bed = h.max(axis=1) <= zmin + 0.05
        over = (ang > float(amax) + atol) & ~on_bed
        ratio = float(area[over].sum() / area.sum())
        ev.measure("悬垂面积", round(float(area[over].sum()), 2), "mm2",
                   f"朝下且与竖直方向夹角 > {amax}° 的三角面面积之和（贴平台 z≤最低点+0.05 的面不算）", basis="derived")
        ev.measure("悬垂面积占比", round(ratio, 4), "比例", "悬垂面积 ÷ 总表面积", basis="derived")
        if over.any():
            import trimesh
            idx = np.nonzero(over)[0]
            adj = mesh.face_adjacency
            keep = np.isin(adj[:, 0], idx) & np.isin(adj[:, 1], idx)
            comps = trimesh.graph.connected_components(adj[keep], nodes=idx, min_len=1)
            regs = []
            for c in comps:
                c = np.asarray(c)
                regs.append({"area": round(float(area[c].sum()), 2), "max_angle": round(float(ang[c].max()), 2),
                             "p": tuple(mesh.triangles_center[c[np.argmax(area[c])]]), "n": tuple(nrm[c[0]])})
            _issue(ev, pack, "overhang.max_angle",
                   f"{len(regs)} 处悬垂超过 {amax}°（共 {area[over].sum():.0f} mm²，占表面 {ratio:.1%}），需要支撑或换摆放方向",
                   where=_examples(regs, key=lambda r: -r["area"]))
    elif "overhang.max_angle" not in pack:
        skipped.append("overhang.max_angle（包里没有）")
    # 孔、柱
    if not _is_mesh(obj):
        sub = holes(obj, pack, process=process)
        sd = sub.to_dict()
        for it in sd["issues"]:
            if it["code"] in ("hole.diameter.min", "pin.diameter.min"):
                ev.d["issues"].append(it)
        for m in sd["measurements"]:
            if m["name"] in ("孔数", "柱数") or ("限值" in m["name"] and "diameter" in m["name"]):
                ev.measure(m["name"], m["value"], m["unit"], m["method"], basis=m["basis"], source=m["source"])
        covered += [x for x in ("hole.diameter.min", "pin.diameter.min") if pack.auto(x)]
    else:
        skipped.append("hole.diameter.min / pin.diameter.min（网格没有圆柱面信息，给 STEP 才查）")
    # 成型尺寸
    ext = (mesh.bounds[1] - mesh.bounds[0]).tolist()
    ev.measure("外形", _p(ext), "mm", "网格外包框 X/Y/Z 边长（按当前摆放）")
    if "build.volume" in pack:
        if printer is None:
            fits = []
            for name, vol in pack.value("build.volume").items():
                if _fits(ext, vol, up):
                    fits.append(name)
            ev.measure("放得下的机型", fits, "", "按当前朝上方向、XY 可旋转 90° 比外包框与规则包 build.volume", basis=_rule_basis(pack, "build.volume"))
            skipped.append("build.volume（没给 printer，只列出放得下的机型）")
        elif _ensure_auto(pack, "build.volume", covered, skipped):
            vol, k, assumed = pick(pack, "build.volume", printer)
            _limit_measure(ev, pack, "build.volume", vol, "成型尺寸 X×Y×Z", key=k, assumed=assumed)
            if not _fits(ext, vol, up):
                _issue(ev, pack, "build.volume", f"外形 {ext[0]:.0f}×{ext[1]:.0f}×{ext[2]:.0f} mm 放不进 {k}（{vol[0]:g}×{vol[1]:g}×{vol[2]:g}）",
                       where={"size": _p(ext), "printer": k, "volume": vol})
    ev.d["summary"] = (f"{process} 打印：{'闭合' if mc['闭合'] else '不闭合'}，外形 {ext[0]:.0f}×{ext[1]:.0f}×{ext[2]:.0f} mm；"
                       f"问题 {len(ev.d['issues'])} 条")
    return _finish(ev, pack, sorted(set(covered), key=covered.index), skipped,
                   "悬垂按三角面法线算（不判断能否靠桥接打出来）；桥接长度、最小凸起/凹陷细节未自动查；摆放方向按 up 参数")


def _fits(ext, vol, up) -> bool:
    u = _unit(tuple(float(x) for x in up))
    zi = max(range(3), key=lambda i: abs(u[i]))
    xy = sorted(ext[i] for i in range(3) if i != zi)
    vxy = sorted(vol[:2])
    return xy[0] <= vxy[0] + 1e-6 and xy[1] <= vxy[1] + 1e-6 and ext[zi] <= vol[2] + 1e-6


# ====================================================================== 8 装配：干涉与间隙
def interference(shapes, names=None, min_volume: float = 1e-3, ev: Evidence | None = None) -> Evidence:
    """两两求交（布尔交）体积：> min_volume 记为干涉（error）。min_volume 是数值噪声门槛，不是标准值。"""
    shapes = list(shapes)
    if len(shapes) < 2:
        raise InputError("干涉检查至少要两个零件", "传入两个及以上的形体（命令行给多个 STEP）")
    for s in shapes:
        _need_shape(s, "干涉检查")
    names = names or [f"零件{i + 1}" for i in range(len(shapes))]
    ev = ev or Evidence("check.interference", __version__)
    ev.d["params"].update({"names": names, "min_volume": min_volume})
    pairs = []
    for i in range(len(shapes)):
        for j in range(i + 1, len(shapes)):
            inter = shapes[i] & shapes[j]
            vol = float(getattr(inter, "volume", 0.0) or 0.0) if inter is not None else 0.0
            pairs.append({"a": names[i], "b": names[j], "volume": round(vol, 4)})
            ev.measure(f"{names[i]} ∩ {names[j]} 重叠体积", round(vol, 4), "mm3", "OCC 布尔交的实体体积",
                       source={"pair": [names[i], names[j]]})
            if vol > min_volume:
                bb = inter.bounding_box()
                ev.issue("error", "assembly.interference", f"{names[i]} 与 {names[j]} 干涉，重叠体积 {vol:.3f} mm³",
                         rule="几何事实（两零件实体重叠）",
                         where={"pair": [names[i], names[j]], "bbox_min": _p((bb.min.X, bb.min.Y, bb.min.Z)),
                                "bbox_max": _p((bb.max.X, bb.max.Y, bb.max.Z))},
                         next_step="按重叠区域的外包框找到冲突特征，加间隙或改尺寸")
    ev.d["details"]["两两重叠"] = pairs
    bad = [p for p in pairs if p["volume"] > min_volume]
    ev.d["summary"] = f"{len(shapes)} 个零件两两求交 {len(pairs)} 对：干涉 {len(bad)} 对"
    ev.d["coverage"] = f"查了全部 {len(pairs)} 对的实体重叠体积（门槛 {min_volume} mm³）；运动过程中的干涉未查"
    return ev


def clearance(shapes, min_gap: float | None = None, pack=None, rule: str = "clearance.assembly", key: str | None = None,
              names=None, ev: Evidence | None = None) -> Evidence:
    """两两最小距离（BRepExtrema）：0 表示接触或重叠（重叠体积看 interference）；0 < 间隙 < min_gap 报问题。
    min_gap 直接给，或从规则包 rule 取（clearance.assembly 按 process 分表；lip.gap 这类 [min,max] 取 min）。"""
    shapes = list(shapes)
    if len(shapes) < 2:
        raise InputError("间隙检查至少要两个零件", "传入两个及以上的形体")
    for s in shapes:
        _need_shape(s, "间隙检查")
    names = names or [f"零件{i + 1}" for i in range(len(shapes))]
    ev = ev or Evidence("check.clearance", __version__)
    p = None
    covered, skipped = [], []
    src = "调用参数"
    if min_gap is None:
        if pack is None:
            raise InputError("没给 min_gap，也没给规则包", "传 min_gap=最小间隙（mm），或给规则包和 rule（如 additive-print 的 clearance.assembly）")
        p = _load_pack(pack)
        if not _ensure_auto(p, rule, covered, skipped):
            raise UnsupportedError(f"规则包 {p.id} 里 {rule} 不是自动检查项", f"换含 {rule}（check: auto）的规则包，或直接给 min_gap")
        v, k, assumed = pick(p, rule, key)
        min_gap = float(v[0] if isinstance(v, list) else v)
        _limit_measure(ev, p, rule, min_gap, "", key=k, assumed=assumed)
        src = f"规则包 {p.id} {rule}"
    ev.d["params"].update({"min_gap": min_gap, "names": names, "rule": rule if p else None, "key": key})
    pairs = []
    for i in range(len(shapes)):
        for j in range(i + 1, len(shapes)):
            d, pa, pb = shapes[i].distance_to_with_closest_points(shapes[j])
            pairs.append({"a": names[i], "b": names[j], "gap": round(d, 4)})
            ev.measure(f"{names[i]} 与 {names[j]} 最小距离", round(d, 4), "mm", "OCC BRepExtrema 两实体最近点距离",
                       source={"pair": [names[i], names[j]], "pa": _p((pa.X, pa.Y, pa.Z), 3), "pb": _p((pb.X, pb.Y, pb.Z), 3)})
            if 1e-6 < d < min_gap - 1e-9:
                where = {"pair": [names[i], names[j]], "gap": round(d, 4), "pa": _p((pa.X, pa.Y, pa.Z), 3), "pb": _p((pb.X, pb.Y, pb.Z), 3)}
                if p is not None:
                    _issue(ev, p, rule, f"{names[i]} 与 {names[j]} 间隙 {d:.3f} mm 小于 {min_gap:g} mm", where=where)
                else:
                    ev.issue("warning", "assembly.clearance", f"{names[i]} 与 {names[j]} 间隙 {d:.3f} mm 小于 {min_gap:g} mm",
                             rule=f"调用参数 min_gap={min_gap:g}", where=where, next_step="加大配合间隙或移开零件")
    ev.d["details"]["两两距离"] = pairs
    touch = [x for x in pairs if x["gap"] <= 1e-6]
    ev.d["summary"] = f"{len(pairs)} 对：接触/重叠 {len(touch)} 对，间隙不足 {len(ev.d['issues'])} 对（要求 ≥ {min_gap:g} mm，{src}）"
    cov = f"只算每对零件的全局最近距离；距离 0 的对是接触或重叠（重叠看 interference），配合面上其他位置的间隙不逐点查"
    if p is not None:
        return _finish(ev, p, covered, skipped, cov)
    ev.d["coverage"] = cov
    return ev


# ====================================================================== 9 布局通道
def layout_aisles(layout, pack, venue: str | None = None, ev: Evidence | None = None) -> Evidence:
    """从布局 JSON 量通道：栅格（边长 = 规则包 tolerances.grid）上算每格到最近障碍（墙、家具外框）的距离 c，
    从门口出发找"最宽路径"（使路径上最小 2c 最大），到每件家具跟前（直径 2c 的圆碰到该家具）的瓶颈宽度即该家具的通道净宽。
    主通道 = 到服务台（bar_counter，或家具写 "aisle": "main"）；次通道 = 到其他桌、柜、架。
    规则：aisle.main.min_width、aisle.secondary.min_width、door.clear_width.min、accessible.route.min_width（主通道）、
    accessible.turning.diameter（可到达处最大空圆）、seating.table_spacing.min（桌边到桌边，正对的桌）。"""
    pack = _load_pack(pack)
    np = _np()
    lay = layout if isinstance(layout, dict) else _read_info(layout)
    scripts_dir = str(Path(__file__).resolve().parents[1])
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import layout_lib  # noqa: E402  只读家具外框（expand 补全款式、自动配椅子）
    ev = ev or Evidence("check.layout_aisles", __version__)
    venue = venue or lay.get("venue")
    ev.d["params"].update({"venue": venue})
    covered, skipped = [], []
    try:
        room, door = lay["room"], lay["door"]
        W, D = float(room["w"]), float(room["d"])
        items = layout_lib.expand(lay)
    except KeyError as e:
        raise InputError(f"布局 JSON 缺字段 {e}", "布局需要 room{w,d}、door{wall,offset,width}、furniture[{name,x,y,w,d}]") from e
    g = pack.tol("grid") if "grid" in pack.tolerances else None
    if g is None:
        raise InputError(f"规则包 {pack.id} 的 tolerances 里没有 grid（通道分析栅格边长）", "在规则包 tolerances 里加 grid: {value: 20, unit: mm}")
    ltol = pack.tol("length") if "length" in pack.tolerances else 0.0
    obst, targets = [], []
    for f in items:
        t = f["type"]
        if t in layout_lib.ELEVATED or t == "sign" or f.get("kind") == "sign":
            continue
        rect = (float(f["x"]), float(f["y"]), float(f["x"]) + float(f["w"]), float(f["y"]) + float(f["d"]))
        obst.append((f["name"], rect))
        if t not in ("chair", "plant", "partition"):
            targets.append({"name": f["name"], "type": t, "rect": rect, "main": f.get("aisle") == "main" or t == "bar_counter"})
    # 墙：房间内表面四条边，门洞处断开
    off, dw = float(door["offset"]), float(door["width"])
    walls = {"south": ((0, 0), (W, 0)), "north": ((0, D), (W, D)), "west": ((0, 0), (0, D)), "east": ((W, 0), (W, D))}
    segs = []
    for side, (a, b) in walls.items():
        if side != door["wall"]:
            segs.append((f"{side}墙", a, b))
            continue
        horiz = side in ("south", "north")
        L = W if horiz else D
        for s0, s1 in ((0, off), (off + dw, L)):
            if s1 - s0 > 1e-6:
                pa = (s0, a[1]) if horiz else (a[0], s0)
                pb = (s1, a[1]) if horiz else (a[0], s1)
                segs.append((f"{side}墙", pa, pb))
    xs = np.arange(g / 2, W, g)
    ys = np.arange(g / 2, D, g)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    dist_all, names = [], []
    for name, (x0, y0, x1, y1) in obst:
        dx = np.maximum(np.maximum(x0 - X, X - x1), 0)
        dy = np.maximum(np.maximum(y0 - Y, Y - y1), 0)
        inside = (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)
        dist_all.append(np.where(inside, 0.0, np.hypot(dx, dy)))
        names.append(name)
    for name, a, b in segs:
        ax_, ay_ = a
        bx_, by_ = b
        vx, vy = bx_ - ax_, by_ - ay_
        ll = vx * vx + vy * vy
        tt = np.clip(((X - ax_) * vx + (Y - ay_) * vy) / ll, 0, 1)
        dist_all.append(np.hypot(X - (ax_ + tt * vx), Y - (ay_ + tt * vy)))
        names.append(name)
    stack = np.stack(dist_all)
    c = stack.min(axis=0)
    nearest = stack.argmin(axis=0)
    inward = {"south": (0, 1), "north": (0, -1), "west": (1, 0), "east": (-1, 0)}[door["wall"]]
    mid = {"south": (off + dw / 2, 0), "north": (off + dw / 2, D), "west": (0, off + dw / 2), "east": (W, off + dw / 2)}[door["wall"]]
    start = (mid[0] + inward[0] * dw / 2, mid[1] + inward[1] * dw / 2)
    si = (min(len(xs) - 1, max(0, int(start[0] // g))), min(len(ys) - 1, max(0, int(start[1] // g))))
    # 门洞前半径 = 门宽的入口区不计通道宽：门本身按 door.clear_width.min 单独查，否则门框会把每条通道都卡成门宽
    zone = (np.hypot(X - mid[0], Y - mid[1]) < dw) & (c > 0)
    ce = np.where(zone, np.inf, c)
    best = np.full(c.shape, -1.0)
    parent = {}
    best[si] = ce[si]
    heap = [(-ce[si], si)]
    nb = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]
    while heap:
        v, (i, j) = heapq.heappop(heap)
        v = -v
        if v < best[i, j]:
            continue
        for di, dj in nb:
            a, b = i + di, j + dj
            if 0 <= a < c.shape[0] and 0 <= b < c.shape[1] and c[a, b] > 0:
                nv = min(v, ce[a, b])
                if nv > best[a, b]:
                    best[a, b] = nv
                    parent[(a, b)] = (i, j)
                    heapq.heappush(heap, (-nv, (a, b)))
    method = (f"栅格 {g:g} mm（量宽误差约 ±{g:g} mm）上每格到最近墙/家具外框的距离 c；从门内 {dw / 2:g} mm 处出发求最宽路径，"
              f"家具跟前 = 直径 2c 的圆碰到该家具的格子；通道净宽 = 路径上最小的 2c（门洞中心 {dw:g} mm 内的入口区不计）")
    res = []
    for tg in targets:
        x0, y0, x1, y1 = tg["rect"]
        dx = np.maximum(np.maximum(x0 - X, X - x1), 0)
        dy = np.maximum(np.maximum(y0 - Y, Y - y1), 0)
        dti = np.hypot(dx, dy)
        touch = (dti - c <= g) & (best > 0)
        if not touch.any():
            res.append({**tg, "width": 0.0, "bottleneck": None, "between": None})
            continue
        cand = np.where(touch, best, -1)
        k = np.unravel_index(int(cand.argmax()), cand.shape)
        w = 2 * float(best[k])
        if math.isinf(w):
            res.append({**tg, "width": w, "bottleneck": None, "between": None})
            continue
        # 瓶颈格：从门口沿路径往里走，第一次窄到 w/2 的格子（之后同样窄的格子是并列最优路径上的，不是卡点）
        path, cur = [k], k
        while cur in parent:
            cur = parent[cur]
            path.append(cur)
        bn = next(q for q in reversed(path) if best[q] <= best[k] + 1e-9)
        pos = (float(xs[bn[0]]), float(ys[bn[1]]))
        order = np.argsort(stack[:, bn[0], bn[1]])[:2]
        res.append({**tg, "width": w, "bottleneck": [round(pos[0]), round(pos[1])], "between": [names[o] for o in order]})
    for r in res:
        ev.measure(f"到 {r['name']} 的通道最窄净宽", "入口区内（不计）" if math.isinf(r["width"]) else round(r["width"]), "mm", method,
                   basis="derived",
                   source={"target": r["name"], "bottleneck": r["bottleneck"], "between": r["between"]})
    reach = best > 0
    turn = 2 * float(c[reach].max()) if reach.any() else 0.0

    def ok_rule(rid):
        if rid not in pack:
            skipped.append(f"{rid}（包里没有）")
            return False
        return _ensure_auto(pack, rid, covered, skipped)

    def lim_of(rid):
        v, k, assumed = pick(pack, rid, venue)
        val, formula, miss = limit(v)
        _limit_measure(ev, pack, rid, val, formula, key=k, assumed=assumed)
        return val, k

    mains = [r for r in res if r["main"]]
    secs = [r for r in res if not r["main"]]
    if ok_rule("aisle.main.min_width"):
        if not mains:
            skipped.append("aisle.main.min_width（布局里没有服务台 bar_counter 或 aisle: main 的家具）")
            covered.remove("aisle.main.min_width")
        else:
            lim, k = lim_of("aisle.main.min_width")
            bad = [r for r in mains if r["width"] < lim - ltol]
            for r in bad:
                _issue(ev, pack, "aisle.main.min_width", _aisle_msg(r, lim, k, "主通道"),
                       where={"target": r["name"], "width": round(r["width"]), "limit": lim, "bottleneck": r["bottleneck"], "between": r["between"]})
    if ok_rule("aisle.secondary.min_width"):
        lim, k = lim_of("aisle.secondary.min_width")
        for r in secs:
            if r["width"] < lim - ltol:
                _issue(ev, pack, "aisle.secondary.min_width", _aisle_msg(r, lim, k, "次通道"),
                       where={"target": r["name"], "width": round(r["width"]), "limit": lim, "bottleneck": r["bottleneck"], "between": r["between"]})
    if ok_rule("door.clear_width.min"):
        lim, k = lim_of("door.clear_width.min")
        ev.measure("门净宽", dw, "mm", "布局 JSON door.width（按净宽理解）", basis="assumed")
        if dw < lim - ltol:
            _issue(ev, pack, "door.clear_width.min", f"门宽 {dw:g} mm 小于 {k} 要求 {lim:g} mm", where={"door": door, "limit": lim})
    if ok_rule("accessible.route.min_width"):
        lim, _k = lim_of("accessible.route.min_width")
        for r in mains:
            if r["width"] < lim - ltol:
                _issue(ev, pack, "accessible.route.min_width", f"门口到 {r['name']} 最窄 {r['width']:.0f} mm，轮椅通道要求 ≥ {lim:g} mm",
                       where={"target": r["name"], "width": round(r["width"]), "bottleneck": r["bottleneck"], "between": r["between"]})
    if ok_rule("accessible.turning.diameter"):
        lim, _k = lim_of("accessible.turning.diameter")
        ev.measure("可到达处最大空圆直径", round(turn), "mm", "从门口能走到的格子里 2c 的最大值（栅格法）", basis="derived")
        if turn < lim - ltol:
            _issue(ev, pack, "accessible.turning.diameter", f"店内能走到的地方最大只能放下直径 {turn:.0f} mm 的圆，轮椅回转需要 {lim:g} mm",
                   where={"max_circle": round(turn), "limit": lim})
    if ok_rule("seating.table_spacing.min"):
        tables = [t for t in targets if t["type"] in ("table_square", "table_round")]
        lim, k = lim_of("seating.table_spacing.min")
        for i in range(len(tables)):
            for j in range(i + 1, len(tables)):
                a, b = tables[i]["rect"], tables[j]["rect"]
                gx = max(b[0] - a[2], a[0] - b[2], 0)
                gy = max(b[1] - a[3], a[1] - b[3], 0)
                if gx > 0 and gy > 0:
                    continue  # 斜向错开的桌按正对桌距不适用（见规则包 table 附表）
                gap = gx if gx > 0 else gy
                ev.measure(f"{tables[i]['name']} 与 {tables[j]['name']} 桌边净距", round(gap), "mm", "两桌外框在正对方向上的净距（不含椅子）")
                if gap < lim - ltol:
                    _issue(ev, pack, "seating.table_spacing.min", f"{tables[i]['name']} 与 {tables[j]['name']} 桌边净距 {gap:.0f} mm，小于 {lim:g} mm",
                           where={"pair": [tables[i]["name"], tables[j]["name"]], "gap": round(gap), "limit": lim})
    ev.d["details"]["通道"] = [{k2: v for k2, v in r.items() if k2 != "rect"} | {"rect": list(r["rect"])} for r in res]
    finite = [r for r in res if not math.isinf(r["width"])]
    narrow = min(finite, key=lambda r: r["width"]) if finite else None
    if narrow is None:
        ev.d["summary"] = f"{len(res)} 件家具都在门口入口区内或没有目标家具；问题 {len(ev.d['issues'])} 条"
    elif narrow["bottleneck"] is None:
        ev.d["summary"] = f"{len(res)} 件家具：{narrow['name']} 从门口走不到；问题 {len(ev.d['issues'])} 条"
    else:
        ev.d["summary"] = (f"{len(res)} 件家具：最窄通道 {narrow['width']:.0f} mm（到 {narrow['name']}，卡在 {'与'.join(narrow['between'])}）；"
                           f"问题 {len(ev.d['issues'])} 条")
    return _finish(ev, pack, covered, skipped,
                   f"家具按外框（含自动配的椅子）当障碍，吊灯、墙面置物架、招牌不算；栅格 {g:g} mm；门扇开启范围、疏散距离未查"
                   + (f"；场所类型 {venue}" if venue else "；没给场所类型（venue），分表规则用 default"))


def _aisle_msg(r, lim, k, what):
    if r["bottleneck"] is None:
        return f"{r['name']} 从门口走不到（被围住了），{what}要求 ≥ {lim:g} mm（{k}）"
    return (f"门口到 {r['name']} 的{what}最窄 {r['width']:.0f} mm（在 ({r['bottleneck'][0]}, {r['bottleneck'][1]}) 附近，"
            f"卡在 {'与'.join(r['between'])} 之间），要求 ≥ {lim:g} mm（{k}）")


# ====================================================================== 命令行
CHECKS = ("wall", "draft", "radius", "holes", "molding", "sheet-metal", "print", "clearance", "interference", "aisles")


def _load_model(path: str):
    p = Path(path)
    suf = p.suffix.lower()
    from . import io
    if suf in (".step", ".stp"):
        return io.import_step_raw(p)
    if suf in (".stl", ".glb", ".gltf", ".obj"):
        return io.load_mesh(p)
    raise InputError(f"不认识的模型格式：{p.name}", "给 STEP（.step/.stp）或网格（.stl/.glb）")


def _vec(s: str | None):
    if s is None:
        return None
    try:
        v = tuple(float(x) for x in s.split(","))
    except ValueError as e:
        raise InputError(f"方向写法不对：{s}", "写成 x,y,z，如 0,0,1") from e
    if len(v) != 3:
        raise InputError(f"方向要 3 个数：{s}", "写成 x,y,z，如 0,0,1")
    return v


def run(a) -> Evidence:
    models = a.models
    if a.check in ("clearance", "interference"):
        shapes = [_load_model(m) for m in models]
        names = [Path(m).stem for m in models]
        ev = (interference(shapes, names=names) if a.check == "interference"
              else clearance(shapes, min_gap=a.min_gap, pack=a.pack, rule=a.rule or "clearance.assembly",
                             key=a.process or a.material, names=names))
    else:
        if len(models) != 1:
            raise InputError(f"检查 {a.check} 只收一个模型/清单，收到 {len(models)} 个", "一次检查一个文件")
        if not a.pack:
            raise InputError("没给规则包", "加 --pack injection-molding / sheet-metal / cnc-machining / additive-print / interior-layout")
        m = models[0]
        if a.check in ("molding", "sheet-metal", "aisles"):
            info = _read_info(m)
            ev = (molding_features(info, a.pack) if a.check == "molding" else sheet_metal(info, a.pack) if a.check == "sheet-metal"
                  else layout_aisles(info, a.pack, venue=a.venue))
        else:
            obj = _load_model(m)
            if a.check == "wall":
                ev = wall_thickness(obj, a.pack, material=a.material, process=a.process, nominal=a.nominal, samples=a.samples,
                                    skin=a.skin)
            elif a.check == "draft":
                ev = draft(obj, _vec(a.pull) or (0, 0, 1), a.pack, texture_depth=a.texture_depth)
            elif a.check == "radius":
                ev = min_radius(obj, a.pack, wall=a.wall, depth=a.depth, tool_axis=_vec(a.tool_axis))
            elif a.check == "holes":
                ev = holes(obj, a.pack, thickness=a.wall, material=a.material, process=a.process)
            else:
                ev = printability(obj, a.pack, process=a.process or "fdm", printer=a.printer, up=_vec(a.up) or (0, 0, 1),
                                  samples=a.samples)
    for m in models:
        if Path(m).is_file():
            ev.add_input(m, "model" if Path(m).suffix.lower() not in (".json",) else "info")
    ev.d["params"].update({"check": a.check})
    return ev


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="check", description="按工艺规则包检查模型 / 清单 / 布局，输出证据 JSON")
    ap.add_argument("check", choices=CHECKS, help="检查名")
    ap.add_argument("models", nargs="+", help="模型（STEP/STL）、清单 JSON 或布局 JSON；clearance/interference 给多个")
    ap.add_argument("--pack", help="规则包名（standards/<名>.yaml）或 yaml 路径")
    ap.add_argument("--json", help="证据 JSON 输出路径")
    ap.add_argument("--material")
    ap.add_argument("--process", help="打印工艺 fdm / sla 等")
    ap.add_argument("--printer", help="打印机型（规则包 build.volume 的键）")
    ap.add_argument("--venue", help="场所类型（retail / food …）")
    ap.add_argument("--wall", type=float, help="名义壁厚 / 板厚 t（mm）")
    ap.add_argument("--nominal", type=float, help="壁厚检查的名义壁厚（不给用实测中位数）")
    ap.add_argument("--depth", type=float, help="型腔深度 H（mm，机加工内圆角）")
    ap.add_argument("--pull", help="开模方向 x,y,z，默认 0,0,1")
    ap.add_argument("--texture-depth", type=float, default=0.0, help="蚀纹深度（mm），光面 0")
    ap.add_argument("--tool-axis", help="机加工刀轴方向 x,y,z（只查与刀轴平行的内角）")
    ap.add_argument("--up", help="打印朝上方向 x,y,z，默认 0,0,1")
    ap.add_argument("--samples", type=int, default=600, help="壁厚采样点数")
    ap.add_argument("--skin", default="outer", choices=("outer", "all"), help="壁厚从外表面量还是全部表面")
    ap.add_argument("--min-gap", type=float, help="最小间隙（mm）")
    ap.add_argument("--rule", help="clearance 取哪条规则（默认 clearance.assembly）")
    a = ap.parse_args(argv)
    try:
        ev = run(a)
    except CadkitError as e:
        ev = Evidence(f"check.{a.check}", tool_version=__version__, params={"check": a.check, "models": a.models, "pack": a.pack})
        ev.fail(e.category, e.message, e.next_step)
        ev.d["summary"] = f"出错（{CATEGORY_ZH[e.category]}）：{e.message}"
        ev.d["coverage"] = "未完成检查"
        if a.json:
            ev.write(a.json)
        print(f"错误（{CATEGORY_ZH[e.category]}）：{e.message}\n下一步：{e.next_step}", file=sys.stderr)
        return EXIT_CODES[e.category]
    d = ev.to_dict()
    if a.json:
        print(f"证据：{ev.write(a.json)}")
    print(d["summary"])
    for it in d["issues"]:
        print(f"  [{it['level']}] {it['code']}：{it['message']}")
    return EXIT_CODES[d["status"]]


if __name__ == "__main__":
    sys.exit(main())
