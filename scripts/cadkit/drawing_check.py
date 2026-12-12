"""cadkit.drawing_check：读 DXF，按制图规则包（默认 standards/gb-drawing.yaml）做合规检查，产出证据 JSON。

用法：
    python scripts/cadkit/drawing_check.py 图.dxf [--json 证据.json] [--standard gb-drawing] [--binding/--no-binding]
    python scripts/cadkit_cli.py check-drawing 图.dxf ...       （同上，由总入口转发）
    from cadkit.drawing_check import check;  ev = check("图.dxf")

只按规则 id 取值（sheet.* / title_block.* / text.* / lines.* / layers.* / dimension.* / scale.* / layout.*），
不写 GB 专有分支；换 ISO 规则包时用同名 id 即可。包里没有或不是 check: auto 的规则跳过，并写进 coverage。
返回码：0 无 error；1 有 error；2 输入错；3 不支持；4 缺依赖（见 errors.EXIT_CODES）。
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

if __package__ in (None, ""):  # 直接按文件运行：python scripts/cadkit/drawing_check.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "cadkit"

from . import __version__  # noqa: E402
from . import standards  # noqa: E402
from .errors import EXIT_CODES, CadkitError, DependencyError, InputError, UnsupportedError  # noqa: E402
from .evidence import Evidence  # noqa: E402

TOOL = "drawing_check.check"
CJK_RE = re.compile(r"[\u2E80-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF]")
RATIO_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)")
MTEXT_H_RE = re.compile(r"\\H(\d*\.?\d+)(x?);")
TEXT_TYPES = ("TEXT", "MTEXT", "ATTRIB", "ATTDEF")
MAX_EXAMPLES = 8
CATEGORY_ZH = {"input": "输入问题", "unsupported": "不支持", "dependency": "缺依赖"}


# ---------------------------------------------------------------- 数据收集
class Seg:
    __slots__ = ("x1", "y1", "x2", "y2", "lw", "layer", "handle", "etype")

    def __init__(self, x1, y1, x2, y2, lw, layer, handle, etype):
        self.x1, self.y1, self.x2, self.y2 = float(x1), float(y1), float(x2), float(y2)
        self.lw, self.layer, self.handle, self.etype = lw, layer, handle, etype

    @property
    def horizontal(self) -> bool:
        return abs(self.y1 - self.y2) < 1e-6 and abs(self.x1 - self.x2) > 1e-6

    @property
    def vertical(self) -> bool:
        return abs(self.x1 - self.x2) < 1e-6 and abs(self.y1 - self.y2) > 1e-6

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)


class Drawing:
    """模型空间拍平后的数据：线段、文字、标注、线宽统计。块（INSERT）展开成世界坐标。"""

    def __init__(self, doc):
        self.doc = doc
        self.msp = doc.modelspace()
        self.lw_default = int(doc.header.get("$LWDEFAULT", 25))
        self.segs: list[Seg] = []
        self.texts: list[dict] = []
        self.dims: list = []
        self.hatches: list[tuple] = []  # (HATCH 实体, 图层, 句柄)
        self.circles: list[tuple[float, float, float]] = []  # (cx, cy, r) 世界坐标
        self.lw_uses: list[tuple[int, str, str]] = []  # (线宽 1/100mm, 图层, 句柄)
        self.layers_used: Counter = Counter()
        self.skipped: list[str] = []
        for e in self.msp:
            self._add(e, None, None, None)

    def layer_lw(self, name: str) -> int:
        lay = self.doc.layers.get(name) if self.doc.layers.has_entry(name) else None
        lw = lay.dxf.lineweight if lay is not None else -3
        return self.lw_default if lw < 0 else int(lw)

    def eff_lw(self, e, layer: str, block_lw: int | None) -> int:
        lw = e.dxf.get("lineweight", -1)
        if lw == -1:
            return self.layer_lw(layer)
        if lw == -2:
            return block_lw if block_lw is not None else self.layer_lw(layer)
        if lw == -3:
            return self.lw_default
        return int(lw)

    def _add(self, e, block_layer, block_lw, top_handle):
        t = e.dxftype()
        layer = e.dxf.get("layer", "0")
        if layer == "0" and block_layer:
            layer = block_layer
        handle = top_handle or e.dxf.get("handle", "")
        self.layers_used[layer] += 1
        if t == "INSERT":
            lw = self.eff_lw(e, layer, block_lw)
            for a in e.attribs:
                self._add_text(a, layer, handle, in_block=True)
            try:
                children = list(e.virtual_entities())
            except (ValueError, ArithmeticError, AttributeError) as ex:
                self.skipped.append(f"块 {e.dxf.get('name')}（句柄 {handle}）无法展开：{ex}")
                return
            for c in children:
                self._add(c, layer, lw, handle)
            return
        if t == "DIMENSION":
            self.dims.append(e)
            self.lw_uses.append((self.eff_lw(e, layer, block_lw), layer, handle))
            return
        if t in TEXT_TYPES:
            self._add_text(e, layer, handle, in_block=top_handle is not None)
            return
        lw = self.eff_lw(e, layer, block_lw)
        self.lw_uses.append((lw, layer, handle))
        if t == "HATCH":
            self.hatches.append((e, layer, handle))
        if t == "CIRCLE":
            c = e.dxf.center
            self.circles.append((float(c.x), float(c.y), float(e.dxf.radius)))
        if t == "LINE":
            s, en = e.dxf.start, e.dxf.end
            self.segs.append(Seg(s.x, s.y, en.x, en.y, lw, layer, handle, t))
        elif t == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            self._poly(pts, e.closed, lw, layer, handle, t)
        elif t == "POLYLINE" and e.is_2d_polyline:
            pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
            self._poly(pts, e.is_closed, lw, layer, handle, t)

    def _poly(self, pts, closed, lw, layer, handle, t):
        if closed and len(pts) > 2:
            pts = pts + [pts[0]]
        for a, b in zip(pts, pts[1:]):
            self.segs.append(Seg(a[0], a[1], b[0], b[1], lw, layer, handle, t))

    def _add_text(self, e, layer, handle, in_block):
        t = e.dxftype()
        style_name = e.dxf.get("style", "Standard")
        style = self.doc.styles.get(style_name) if self.doc.styles.has_entry(style_name) else None
        font = (style.dxf.get("font", "") if style is not None else "") or ""
        bigfont = (style.dxf.get("bigfont", "") if style is not None else "") or ""
        style_w = float(style.dxf.get("width", 1.0) or 1.0) if style is not None else 1.0
        if t == "MTEXT":
            raw = e.text
            text = e.plain_text()
            base = float(e.dxf.get("char_height", 0) or 0)
            heights = [base] if base > 0 else []
            for v, rel in MTEXT_H_RE.findall(raw):
                heights.append(base * float(v) if rel else float(v))
            wf = style_w
            rot = float(e.get_rotation())
        else:
            text = e.dxf.get("text", "")
            heights = [float(e.dxf.get("height", 0) or 0)]
            wf = float(e.dxf.get("width", style_w) or style_w)
            rot = float(e.dxf.get("rotation", 0) or 0)
        ins = e.dxf.get("insert")
        self.texts.append({
            "entity": e, "etype": t, "handle": handle, "layer": layer, "text": text, "heights": heights,
            "wf": wf, "style": style_name, "font": font, "bigfont": bigfont, "rotation": rot,
            "xy": [round(float(ins.x), 2), round(float(ins.y), 2)] if ins is not None else None,
            "cjk": bool(CJK_RE.search(text)), "in_block": in_block,
        })


# ---------------------------------------------------------------- 几何小工具
def _cover(intervals: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted((min(i), max(i)) for i in intervals):
        if out and a <= out[-1][1] + tol:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _covered(intervals, lo, hi, tol) -> bool:
    return any(a <= lo + tol and b >= hi - tol for a, b in _cover(intervals, tol))


def _verticals_at(segs, x, tol):
    return [(s.y1, s.y2) for s in segs if s.vertical and abs(s.x1 - x) <= tol]


def _rectangles(segs: list[Seg], tol: float, min_len: float) -> list[tuple[float, float, float, float]]:
    """由轴向线段拼出的矩形（x0, y0, x1, y1），四条边都要被线段覆盖。"""
    hs = [s for s in segs if s.horizontal and s.length >= min_len]
    vs = [s for s in segs if s.vertical and s.length >= min_len]
    spans = {}
    for s in hs:
        x0, x1 = sorted((s.x1, s.x2))
        spans.setdefault((round(x0, 1), round(x1, 1)), []).append(s.y1)
    rects = set()
    for (x0, x1), ys in spans.items():
        ys = sorted(set(round(y, 3) for y in ys))
        for i, ya in enumerate(ys):
            for yb in ys[i + 1:]:
                if yb - ya < min_len:
                    continue
                if _covered(_verticals_at(vs, x0, tol), ya, yb, tol) and _covered(_verticals_at(vs, x1, tol), ya, yb, tol):
                    rects.add((x0, ya, x1, yb))
    return sorted(rects, key=lambda r: -(r[2] - r[0]) * (r[3] - r[1]))


def _seg_hits_box(s: Seg, box) -> bool:
    """线段是否穿过矩形内部（Liang–Barsky 裁剪）。"""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return False
    dx, dy = s.x2 - s.x1, s.y2 - s.y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, s.x1 - x0), (dx, x1 - s.x1), (-dy, s.y1 - y0), (dy, y1 - s.y1)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _inside(box, outer, tol) -> bool:
    return box[0] >= outer[0] - tol and box[1] >= outer[1] - tol and box[2] <= outer[2] + tol and box[3] <= outer[3] + tol


def _center_in(box, outer) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def _mm(lw: int) -> float:
    return round(lw / 100.0, 2)


def _norm_angle(a: float) -> float:
    a = a % 360.0
    return min(a, 360.0 - a)


def _example(t: dict) -> dict:
    return {"entity": t["etype"], "handle": t["handle"], "layer": t["layer"], "text": t["text"][:30], "xy": t["xy"]}


def _font_ok(font: str, patterns) -> bool:
    f = (font or "").lower()
    return any(str(p).lower() in f for p in patterns)


# ---------------------------------------------------------------- 检查器
class Checker:
    def __init__(self, path: Path, pack: standards.Pack, binding: bool | None):
        self.path, self.pack, self.binding = path, pack, binding
        self.ev = Evidence(TOOL, tool_version=__version__,
                           params={"dxf": str(path), "standard": pack.id, "standard_version": pack.info.get("version"),
                                   "binding": "auto" if binding is None else binding})
        self.ev.add_input(path, role="drawing_dxf")
        self.ran: list[str] = []
        self.skipped: dict[str, str] = {}
        self.sheet = self.sheet_name = self.frame = self.tb = None
        self.thick = self.thin = None
        self.details: dict = {}
        from ezdxf import bbox
        self._bbox_cache = bbox.Cache()

    # 工具
    def on(self, rid: str) -> bool:
        if not self.pack.auto(rid):
            self.skipped.setdefault(rid, "规则包没有此规则或不是 check: auto")
            return False
        if rid not in self.ran:
            self.ran.append(rid)
        return True

    def skip(self, rid: str, why: str) -> None:
        if rid in self.ran:
            self.ran.remove(rid)
        self.skipped[rid] = why

    def issue(self, rid: str, message: str, where: dict | None = None, level: str | None = None, next_step: str | None = None):
        self.ev.issue(level or self.pack.severity(rid), rid, message, self.pack.cite(rid), where or {},
                      next_step if next_step is not None else self.pack.next_step(rid))

    def tol(self, key: str) -> float:
        return self.pack.tol(key)

    # 主流程
    def run(self, dw: Drawing) -> Evidence:
        self.dw = dw
        self.check_units()
        self.lineweight_roles()
        self.find_sheet()
        self.find_title_block()
        self.check_margins()
        self.check_frame_line()
        self.check_centering()
        self.check_title_block()
        self.check_text()
        self.check_dimensions()
        self.check_lineweights()
        self.check_layers()
        self.check_scale()
        self.check_layout()
        self.check_dim_text_lines()
        self.check_balance()
        self.check_hatch()
        self.check_symbols()
        self.finish()
        return self.ev

    # ---- 单位
    def check_units(self):
        if not self.on("drawing.units"):
            return
        v = self.pack.value("drawing.units")
        u = int(self.dw.doc.header.get("$INSUNITS", 0))
        if u == v["insunits_mm"]:
            return
        if u == v["insunits_unitless"]:
            self.issue("drawing.units", "图形单位未声明（$INSUNITS=0），按毫米检查", {"header": "$INSUNITS", "value": u},
                       level="warning")
        else:
            self.issue("drawing.units", f"图形单位不是毫米（$INSUNITS={u}），幅面、字高、线宽结论都不可信",
                       {"header": "$INSUNITS", "value": u})

    # ---- 线型角色（粗/细）
    def layer_entry(self, name: str):
        if "layers.table" not in self.pack:
            return None, None
        table = self.pack.value("layers.table")
        m = re.match(r"^(\d{2})", name)
        if m:
            for row in table:
                if str(row["id"]) == m.group(1):
                    return row, "id"
        key = re.sub(r"[\s_\-]+", "", name)
        cands = []
        for row in table:
            for a in [row["name"]] + list(row.get("aliases") or []):
                cands.append((a, row))
        for a, row in cands:
            if key == a:
                return row, "alias"
        for a, row in sorted(cands, key=lambda c: -len(c[0])):
            if len(a) >= 2 and a in key:
                return row, "alias"
        return None, None

    def lineweight_roles(self):
        by_role = {"thick": Counter(), "thin": Counter()}
        allc = Counter()
        for lw, layer, _ in self.dw.lw_uses:
            allc[lw] += 1
            row, _how = self.layer_entry(layer)
            if row and row.get("weight") in by_role:
                by_role[row["weight"]][lw] += 1
        self.lw_counts = allc
        if by_role["thick"]:
            self.thick = by_role["thick"].most_common(1)[0][0]
        if by_role["thin"]:
            self.thin = by_role["thin"].most_common(1)[0][0]
        distinct = sorted(allc)
        if self.thick is None and distinct:
            self.thick = distinct[-1]
        if self.thin is None and len(distinct) > 1:
            self.thin = distinct[0]
        self.details["lineweights"] = {"used_mm": {f"{_mm(k):g}": n for k, n in sorted(allc.items())},
                                       "thick_mm": _mm(self.thick) if self.thick is not None else None,
                                       "thin_mm": _mm(self.thin) if self.thin is not None else None,
                                       "method": "按图层对应的分层表线型（粗/细）取最常用线宽；对不上时取最大/最小"}

    # ---- 幅面与图框
    def find_sheet(self):
        tol = self.tol("length")
        rects = _rectangles(self.dw.segs, tol, min_len=50)
        self.details["rectangles_found"] = len(rects)
        rid = "sheet.sizes"
        sizes = self.pack.value(rid) if rid in self.pack else {}
        if not rects:
            if self.on(rid):
                self.issue(rid, "没找到图纸边界线和图框（没有由直线围成的大矩形）", {"layout": "Model"})
            return
        self.sheet = rects[0]
        w, h = self.sheet[2] - self.sheet[0], self.sheet[3] - self.sheet[1]
        for name, (b, l) in sizes.items():
            if (abs(w - l) <= tol and abs(h - b) <= tol) or (abs(w - b) <= tol and abs(h - l) <= tol):
                self.sheet_name = name
                break
        self.ev.measure("图纸边界", [round(w, 2), round(h, 2)], "mm", "模型空间里最大的、由直线围成的矩形", "confirmed",
                        {"rect": [round(v, 2) for v in self.sheet]})
        if self.on(rid) and self.sheet_name is None:
            self.issue(rid, f"图纸边界 {w:g}×{h:g} 不是基本幅面（{', '.join(f'{k} {v[1]}×{v[0]}' for k, v in sizes.items())}）",
                       {"rect": [round(v, 2) for v in self.sheet]})
        inner = [r for r in rects[1:] if _inside(r, self.sheet, tol) and (r[2] - r[0]) * (r[3] - r[1]) > 0.5 * w * h]
        if inner:
            self.frame = inner[0]
            fw, fh = self.frame[2] - self.frame[0], self.frame[3] - self.frame[1]
            self.ev.measure("图框", [round(fw, 2), round(fh, 2)], "mm", "图纸边界内最大的矩形", "confirmed",
                            {"rect": [round(v, 2) for v in self.frame]})

    def check_margins(self):
        rid = "sheet.frame.margins"
        if not self.on(rid):
            return
        if self.sheet is None or self.sheet_name is None:
            self.skip(rid, "没有识别出基本幅面，无法套用边距表")
            return
        if self.frame is None:
            self.issue(rid, "图纸边界内没找到图框线", {"rect": [round(v, 2) for v in self.sheet]})
            return
        v = self.pack.value(rid)
        s, f, tol = self.sheet, self.frame, self.tol("length")
        m = {"左": f[0] - s[0], "下": f[1] - s[1], "右": s[2] - f[2], "上": s[3] - f[3]}
        self.ev.measure("图框边距", {k: round(x, 2) for k, x in m.items()}, "mm", "图框线到图纸边界线的距离", "confirmed")
        a = float(v["binding"]["a"])
        c = float(v["binding"]["c"][self.sheet_name])
        e = float(v["no_binding"]["e"][self.sheet_name])
        bind_side = max(m, key=m.get)
        exp_bind = {k: (a if k == bind_side else c) for k in m}
        exp_free = {k: e for k in m}
        if self.binding is None:
            dev_b = sum(abs(m[k] - exp_bind[k]) for k in m)
            dev_f = sum(abs(m[k] - exp_free[k]) for k in m)
            binding = dev_b <= dev_f
        else:
            binding = self.binding
        exp = exp_bind if binding else exp_free
        mode = f"留装订边（a={a:g}，c={c:g}）" if binding else f"不留装订边（e={e:g}）"
        self.details["frame_mode"] = mode
        bad = [f"{k} {m[k]:g}（应为 {exp[k]:g}）" for k in ("左", "上", "右", "下") if abs(m[k] - exp[k]) > tol]
        if bad:
            self.issue(rid, f"{self.sheet_name} {mode}，图框边距不对：" + "；".join(bad),
                       {"frame": [round(x, 2) for x in f], "sheet": [round(x, 2) for x in s],
                        "margins": {k: round(x, 2) for k, x in m.items()}})

    def frame_segs(self):
        f, tol = self.frame, self.tol("length")
        out = []
        for sg in self.dw.segs:
            if sg.horizontal and any(abs(sg.y1 - y) <= tol for y in (f[1], f[3])) and min(sg.x1, sg.x2) <= f[0] + tol \
                    and max(sg.x1, sg.x2) >= f[2] - tol:
                out.append(sg)
            elif sg.vertical and any(abs(sg.x1 - x) <= tol for x in (f[0], f[2])) and min(sg.y1, sg.y2) <= f[1] + tol \
                    and max(sg.y1, sg.y2) >= f[3] - tol:
                out.append(sg)
        return out

    def check_frame_line(self):
        rid = "sheet.frame.line"
        if not self.on(rid):
            return
        if self.frame is None or self.thick is None:
            self.skip(rid, "没有图框或没识别出粗线线宽")
            return
        lws = Counter(sg.lw for sg in self.frame_segs())
        bad = {k: n for k, n in lws.items() if k != self.thick}
        if bad:
            ex = next(sg for sg in self.frame_segs() if sg.lw in bad)
            self.issue(rid, f"图框线线宽 {', '.join(f'{_mm(k):g}' for k in bad)} mm，与粗实线 {_mm(self.thick):g} mm 不同",
                       {"entity": ex.etype, "handle": ex.handle, "layer": ex.layer})

    def check_centering(self):
        rid = "sheet.centering_marks"
        if not self.on(rid):
            return
        if self.sheet is None or self.frame is None:
            self.skip(rid, "没有图纸边界或图框")
            return
        v = self.pack.value(rid)
        s, f = self.sheet, self.frame
        ptol, tol = float(v["position_tol"]), self.tol("length")
        inside, min_w = float(v["inside_frame"]), float(v["min_width"])
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        sides = {  # 名称：(轴, 中线坐标, 纸边坐标, 图框边坐标, 向图框内的方向)
            "下": ("v", mx, s[1], f[1], 1), "上": ("v", mx, s[3], f[3], -1),
            "左": ("h", my, s[0], f[0], 1), "右": ("h", my, s[2], f[2], -1)}
        problems, where = [], {}
        for name, (axis, coord, edge, fe, sign) in sides.items():
            # 只认与纸边或图框边相交、且在纸边中点附近的线段；视图里恰好过中线的中心线不算
            cand = []
            for sg in self.dw.segs:
                if axis == "v" and sg.vertical and abs(sg.x1 - coord) <= ptol:
                    iv = tuple(sorted((sg.y1, sg.y2)))
                elif axis == "h" and sg.horizontal and abs(sg.y1 - coord) <= ptol:
                    iv = tuple(sorted((sg.x1, sg.x2)))
                else:
                    continue
                if any(iv[0] - tol <= c <= iv[1] + tol for c in (edge, fe)):
                    cand.append((sg, iv))
            if not cand:
                problems.append(f"{name}边中点没有对中符号")
                continue
            a, b = _cover([iv for _, iv in cand], tol)[0]
            where[name] = [round(a, 2), round(b, 2)]
            if not (a - tol <= edge <= b + tol):
                problems.append(f"{name}边对中符号没从纸边界开始（实际 {a:g}~{b:g}）")
            reach = ((b if sign > 0 else a) - fe) * sign
            if abs(reach - inside) > tol:
                problems.append(f"{name}边对中符号伸入图框内 {reach:g}（应为 {inside:g}）")
            thin = [sg for sg, _ in cand if _mm(sg.lw) < min_w - 1e-9]
            if thin:
                problems.append(f"{name}边对中符号线宽 {_mm(thin[0].lw):g} < {min_w:g}")
                where[name] = {"handle": thin[0].handle, "layer": thin[0].layer, "span": where[name]}
        if problems:
            self.issue(rid, "；".join(problems), {"sheet_mid": [round(mx, 2), round(my, 2)], **where})

    # ---- 标题栏
    def find_title_block(self):
        if self.frame is None:
            return
        f, tol = self.frame, self.tol("length")
        min_h = self.tol("title_block_min_height")
        cands = []
        for sg in self.dw.segs:
            if not sg.horizontal:
                continue
            xl, xr = sorted((sg.x1, sg.x2))
            y = sg.y1
            if abs(xr - f[2]) > tol or xl <= f[0] + tol or y >= f[3] - tol or y - f[1] < min_h:
                continue
            if _covered(_verticals_at(self.dw.segs, xl, tol), f[1], y, tol):
                cands.append((round(f[2] - xl, 1), round(y - f[1], 1), xl, y))
        if cands:
            cands.sort(key=lambda c: (-c[0], c[1]))
            _, _, xl, y = cands[0]
            self.tb = (xl, f[1], f[2], y)
            self.ev.measure("标题栏", [round(f[2] - xl, 2), round(y - f[1], 2)], "mm",
                            "图框右下角、右边下边与图框重合的最宽矩形（取最矮的一个）", "confirmed",
                            {"rect": [round(v, 2) for v in self.tb]})

    def tb_texts(self):
        return [t for t in self.dw.texts if t["xy"] is not None and self.tb[0] <= t["xy"][0] <= self.tb[2]
                and self.tb[1] <= t["xy"][1] <= self.tb[3]]

    def check_title_block(self):
        pos, size, fields = "title_block.position", "title_block.size", "title_block.fields"
        if self.frame is None:
            for rid in (pos, size, fields):
                if self.on(rid):
                    self.skip(rid, "没有识别出图框")
            return
        if self.tb is None:
            if self.on(pos):
                self.issue(pos, "图框右下角没找到标题栏（右边、下边与图框线重合的矩形）",
                           {"frame_corner": [round(self.frame[2], 2), round(self.frame[1], 2)]})
            for rid in (size, fields):
                if self.on(rid):
                    self.skip(rid, "没找到标题栏")
            return
        self.on(pos)
        tol = self.tol("length")
        w, h = self.tb[2] - self.tb[0], self.tb[3] - self.tb[1]
        if self.on(size):
            v = self.pack.value(size)
            if abs(w - float(v["width"])) > tol or h > float(v["height_max"]) + tol:
                self.issue(size, f"标题栏 {w:g}×{h:g}，应为宽 {float(v['width']):g}、高不大于 {float(v['height_max']):g}",
                           {"rect": [round(x, 2) for x in self.tb]})
        if self.on(fields):
            v = self.pack.value(fields)
            texts = [re.sub(r"\s+", "", t["text"]) for t in self.tb_texts()]
            missing_by_zone = []
            for zone in v.get("zones", []):
                miss = []
                for fld in zone["fields"]:
                    ok = False
                    for alt in fld["any_of"]:
                        if isinstance(alt, list):
                            ok = all(any(k in s for s in texts) for k in alt)
                        else:
                            ok = any(alt in s for s in texts)
                        if ok:
                            break
                    if not ok:
                        miss.append(fld["name"])
                if miss:
                    missing_by_zone.append(f"{zone['zone']}缺 {'、'.join(miss)}")
            nz = v.get("name_zone")
            if nz:
                x0 = self.tb[2] - float(nz["from_right"])
                if not any(x0 - tol <= t["xy"][0] <= self.tb[2] for t in self.tb_texts()):
                    missing_by_zone.append("名称及代号区没有图样名称文字")
            if missing_by_zone:
                self.issue(fields, "标题栏栏目不全：" + "；".join(missing_by_zone),
                           {"rect": [round(x, 2) for x in self.tb], "texts_found": len(texts)})

    # ---- 文字
    def check_text(self):
        texts = self.dw.texts
        tol_h = self.tol("text_height")
        dim_texts = self.dim_text_items()
        all_items = texts + dim_texts
        if self.on("text.heights"):
            series = [float(x) for x in self.pack.value("text.heights")]
            bad = defaultdict(list)
            for t in all_items:
                for h in t["heights"]:
                    if not any(abs(h - s) <= tol_h for s in series):
                        bad[round(h, 3)].append(t)
            for h, ts in sorted(bad.items()):
                near = min(series, key=lambda s: abs(s - h))
                self.issue("text.heights", f"字高 {h:g} 不在系列 {series} 里（{len(ts)} 处，最接近 {near:g}）",
                           {"height": h, "count": len(ts), "examples": [_example(t) for t in ts[:MAX_EXAMPLES]]})
            self.details["text_heights"] = {f"{k:g}": n for k, n in sorted(
                Counter(round(h, 3) for t in all_items for h in t["heights"]).items())}
        cjk = [t for t in texts if t["cjk"]]
        if self.on("text.cjk_min_height"):
            hmin = float(self.pack.value("text.cjk_min_height"))
            bad = defaultdict(list)
            for t in cjk:
                for h in t["heights"]:
                    if h < hmin - tol_h:
                        bad[round(h, 3)].append(t)
            for h, ts in sorted(bad.items()):
                self.issue("text.cjk_min_height", f"汉字字高 {h:g} < {hmin:g}（{len(ts)} 处）",
                           {"height": h, "count": len(ts), "examples": [_example(t) for t in ts[:MAX_EXAMPLES]]})
        if self.on("text.cjk_font"):
            pats = self.pack.value("text.cjk_font")["font_patterns"]
            bad = defaultdict(list)
            for t in cjk:
                font = t["bigfont"] if t["font"].lower().endswith(".shx") and t["bigfont"] else t["font"]
                if not _font_ok(font, pats):
                    bad[(t["style"], font)].append(t)
            for (st, font), ts in bad.items():
                self.issue("text.cjk_font", f"文字样式「{st}」的汉字字体 {font or '（未设）'} 不是长仿宋类（{len(ts)} 处）",
                           {"style": st, "font": font, "count": len(ts), "examples": [_example(t) for t in ts[:MAX_EXAMPLES]]})
        if self.on("text.cjk_width_factor"):
            nominal, wt = float(self.pack.value("text.cjk_width_factor")), self.tol("width_factor")
            bad = defaultdict(list)
            for t in cjk:
                if abs(t["wf"] - nominal) > wt:
                    bad[(t["style"], round(t["wf"], 3))].append(t)
            lab = "title_block.label_text"
            wmin = float(self.pack.value(lab)["width_factor_min"]) if self.on(lab) else None
            for (st, wf), ts in bad.items():
                cell = [t for t in ts if wmin is not None and wmin - 1e-9 <= wf < nominal and self.in_cell_zone(t)]
                rest = [t for t in ts if t not in cell]
                if cell:  # 标题栏、明细栏、表格格子里的栏目名：格宽固定，宽度因子允许降到下限，只提示
                    self.issue(lab, f"格子内文字宽度因子 {wf:g}（≥{wmin:g}，豁免区内允许，样式「{st}」，{len(cell)} 处）",
                               {"style": st, "width_factor": wf, "count": len(cell),
                                "examples": [_example(t) for t in cell[:MAX_EXAMPLES]]})
                if rest:
                    self.issue("text.cjk_width_factor", f"汉字宽度因子 {wf:g}，应约为 {nominal:g}（样式「{st}」，{len(rest)} 处）",
                               {"style": st, "width_factor": wf, "count": len(rest),
                                "examples": [_example(t) for t in rest[:MAX_EXAMPLES]]})
        if self.on("text.latin_font"):
            pats = self.pack.value("text.latin_font")["font_patterns"]
            bad = defaultdict(list)
            for t in all_items:
                if t["cjk"] or not re.search(r"[0-9A-Za-z]", t["text"] or "0"):
                    continue
                if not _font_ok(t["font"], pats):
                    bad[(t["style"], t["font"])].append(t)
            for (st, font), ts in bad.items():
                self.issue("text.latin_font", f"文字样式「{st}」的数字字母字体 {font or '（未设）'} 不是 GB/ISO 工程字体（{len(ts)} 处）",
                           {"style": st, "font": font, "count": len(ts), "examples": [_example(t) for t in ts[:MAX_EXAMPLES]]})
        if self.on("text.heights_by_sheet"):
            if self.sheet_name is None:
                self.skip("text.heights_by_sheet", "没识别出基本幅面")
            else:
                self.check_sheet_heights(dim_texts)

    def check_sheet_heights(self, dim_texts: list[dict]) -> None:
        """GB/T 14665 表3 按图幅的字高，按文字类别分别判断（类别与允许值都在规则包里）。"""
        rid = "text.heights_by_sheet"
        v = self.pack.value(rid)
        tol_h = self.tol("text_height")
        series = sorted(float(x) for x in self.pack.value("text.heights"))
        base_val = {"cjk": float(v["cjk"][self.sheet_name]), "latin": float(v["latin"][self.sheet_name])}
        dim_h = Counter(round(t["heights"][0], 3) for t in dim_texts).most_common(1)
        base_val["dimension"] = dim_h[0][0] if dim_h else base_val["latin"]

        def step(h0: float, k: int) -> float | None:
            i = min(range(len(series)), key=lambda j: abs(series[j] - h0))
            return series[i + k] if 0 <= i + k < len(series) else None

        cats = v["categories"]
        groups = defaultdict(list)  # (类别, 字高, 级别) → 文字
        for t in dim_texts:
            groups[("dimension", round(t["heights"][0], 3), None)].append(t)
        app = self.xapp()
        for t in self.body_texts():
            if (self._kv(t["entity"], app) or {}).get("kind") == "roughness_text":
                continue  # 粗糙度数字字高随符号 h（GB/T 131 表，且线宽 d=h/10 要与本图细线一致），由 surface.symbol 检查
            cat, conf = self.classify_text(t, cats)
            for h in t["heights"]:
                groups[(cat, round(h, 3), conf)].append(t)
        for (cat, h, conf), ts in groups.items():
            c = cats[cat]
            h0 = base_val[c["base"]]
            if c["mode"] == "at_least":
                ok, want = h >= h0 - tol_h, f"不小于 {h0:g}"
            else:
                allowed = [x for x in (step(h0, k) for k in c["steps"]) if x is not None]
                ok = any(abs(h - a) <= tol_h for a in allowed)
                want = "或".join(f"{a:g}" for a in allowed)
            if ok:
                continue
            level = c.get("severity") or self.pack.severity(rid)
            if conf == "weak" and level == "error":
                level = "warning"  # 识别靠位置猜测，不够可靠时降为 warning
            self.issue(rid, f"{self.sheet_name} 图上{c['name']}字高 {h:g}，应为 {want}（{len(ts)} 处；{c['basis_text']}）",
                       {"category": cat, "height": h, "expected": want, "count": len(ts),
                        "examples": [_example(t) for t in ts[:MAX_EXAMPLES]]}, level=level,
                       next_step=c.get("next_step"))

    def classify_text(self, t: dict, cats: dict) -> tuple[str, str | None]:
        """正文文字分类：序号 / 视图名与剖切字母 / 正文汉字 / 正文字母数字。返回 (类别, 识别可靠度)。"""
        s = t["text"].strip()
        if t["cjk"]:
            return "body_cjk", None
        if "item_number" in cats and re.fullmatch(cats["item_number"]["pattern"], s):
            conf = self.item_number_evidence(t)
            if conf:
                return "item_number", conf
        if "view_label" in cats and re.fullmatch(cats["view_label"]["pattern"], s):
            return "view_label", "weak"
        return "body_latin", None

    def item_number_evidence(self, t: dict) -> str | None:
        """序号旁的指引特征：被细实线圆圈住、或写在水平基准线上且连着斜指引线 → strong；只靠近斜线端点 → weak。"""
        box = self.text_box(t)
        if box is None:
            return None
        h = max(t["heights"] or [3.5])
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        for c in self.dw.circles:
            if math.hypot(c[0] - cx, c[1] - cy) <= h * 0.6 and h * 0.5 <= c[2] <= h * 2.5:
                return "strong"
        reach = 1.5 * h

        def near(x, y):
            return box[0] - reach <= x <= box[2] + reach and box[1] - reach <= y <= box[3] + reach

        oblique = [sg for sg in self.dw.segs if not sg.horizontal and not sg.vertical and sg.length > h]
        base = [sg for sg in self.dw.segs if sg.horizontal and abs(sg.y1 - box[1]) <= h * 0.6
                and min(sg.x1, sg.x2) <= cx <= max(sg.x1, sg.x2) and sg.length <= 6 * h]
        for b in base:
            ends = ((b.x1, b.y1), (b.x2, b.y2))
            if any(math.hypot(o.x1 - ex, o.y1 - ey) <= 0.5 or math.hypot(o.x2 - ex, o.y2 - ey) <= 0.5
                   for o in oblique for ex, ey in ends):
                return "strong"
        if any(near(o.x1, o.y1) or near(o.x2, o.y2) for o in oblique):
            return "weak"
        return None

    # ---- 格子区（标题栏、明细栏、表格）与正文
    def text_box(self, t: dict):
        if "box" not in t:
            from ezdxf import bbox
            # DXF 声明的 ISO 字体（isocpeur）本机没装时，出图渲染用替代字体（osifont），量字宽也要用同一种，
            # 否则 ezdxf 的回退字体偏宽，会把标题栏里的长名称误报成出框（2026-12-12 实测）
            st = t["entity"].doc.styles.get(t["entity"].dxf.get("style", "Standard")) if t["entity"].doc else None
            sub = self._font_sub(st.dxf.get("font", "") if st is not None else "")
            old = st.dxf.font if sub else None
            if sub:
                st.dxf.font = sub
            try:
                ext = bbox.extents([t["entity"]], cache=self._bbox_cache)
            finally:
                if sub:
                    st.dxf.font = old
            if ext.has_data:
                x0, y0, x1, y1 = ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y
                # 缺少中文字体（如 Linux）时 ezdxf 回退字体的缺字框偏窄，按字高与宽度因子补足保守宽度
                if t.get("cjk") and t["etype"] in ("TEXT", "ATTRIB", "ATTDEF") and abs(_norm_angle(t.get("rotation", 0.0))) < 1.0:
                    h = max(t["heights"] or [0.0])
                    wf = float(t.get("wf") or 1.0)
                    s = t["text"].strip()
                    est_w = sum((h * wf * 0.92 if CJK_RE.match(ch) else h * wf * 0.52) for ch in s)
                    if est_w > (x1 - x0) * 1.05:
                        cx = (x0 + x1) / 2
                        halign = int(t["entity"].dxf.get("halign", 0) or 0)
                        if halign == 0:
                            x1 = x0 + est_w
                        elif halign == 2:
                            x0 = x1 - est_w
                        else:
                            x0, x1 = cx - est_w / 2, cx + est_w / 2
                t["box"] = (x0, y0, x1, y1)
            else:
                t["box"] = None
        return t["box"]

    def _font_sub(self, font: str) -> str | None:
        """约定的 ISO 拉丁字体没装时，返回出图渲染实际用的替代字体；装了或不是约定字体时返回 None。"""
        from ezdxf.fonts import fonts
        from .drawing import CONVENTION, _register_user_fonts
        if not font or font.lower() not in {f.lower() for f in CONVENTION["fonts"]["latin"]}:
            return None
        _register_user_fonts()
        if fonts.font_manager.has_font(font):
            return None
        return next((alt for alt in CONVENTION["latin_render_chain"] if fonts.font_manager.has_font(alt)), None)

    def in_cell_zone(self, t: dict) -> bool:
        """文字在标题栏内，或被四条格线紧紧围住（明细栏、孔表等表格的单元格）。"""
        box = self.text_box(t)
        if box is None:
            return False
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if self.tb is not None and self.tb[0] <= cx <= self.tb[2] and self.tb[1] <= cy <= self.tb[3]:
            return True
        mh, mw = self.tol("table_cell_max_height"), self.tol("table_cell_max_width")
        up = down = left = right = None
        for sg in self.dw.segs:
            if sg.horizontal and min(sg.x1, sg.x2) <= cx <= max(sg.x1, sg.x2):
                d = sg.y1 - cy
                if 0 < d <= mh and (up is None or d < up):
                    up = d
                elif -mh <= d < 0 and (down is None or -d < down):
                    down = -d
            elif sg.vertical and min(sg.y1, sg.y2) <= cy <= max(sg.y1, sg.y2):
                d = sg.x1 - cx
                if 0 < d <= mw and (right is None or d < right):
                    right = d
                elif -mw <= d < 0 and (left is None or -d < left):
                    left = -d
        return None not in (up, down, left, right) and up + down <= mh

    def body_texts(self) -> list[dict]:
        """图框内、标题栏/明细栏/表格以外的正文文字（技术要求、视图名、注释）。"""
        out = []
        for t in self.dw.texts:
            if not t["text"].strip() or not (t["cjk"] or re.search(r"[0-9A-Za-z]", t["text"])):
                continue
            box = self.text_box(t)
            if box is None or self.frame is None or not _center_in(box, self.frame) or self.in_cell_zone(t):
                continue
            out.append(t)
        return out

    def dim_text_items(self) -> list[dict]:
        out = []
        for d in self.dw.dims:
            ov = d.override()
            scale = float(ov.get("dimscale", 1.0) or 1.0)
            h = float(ov.get("dimtxt", 2.5) or 0) * scale
            st = ov.get("dimtxsty", "Standard") or "Standard"
            style = self.dw.doc.styles.get(st) if self.dw.doc.styles.has_entry(st) else None
            font = (style.dxf.get("font", "") if style is not None else "") or ""
            txt = d.dxf.get("text", "") or ""
            if txt in ("", "<>"):
                m = d.get_measurement()
                txt = f"{m:g}" if isinstance(m, (int, float)) else "<>"
            ins = d.dxf.get("text_midpoint")
            out.append({"entity": d, "etype": "DIMENSION", "handle": d.dxf.get("handle", ""), "layer": d.dxf.get("layer", "0"),
                        "text": txt, "heights": [h], "wf": 1.0, "style": st, "font": font, "bigfont": "",
                        "rotation": 0.0, "xy": [round(ins.x, 2), round(ins.y, 2)] if ins is not None else None,
                        "cjk": bool(CJK_RE.search(txt)), "in_block": False})
        return out

    # ---- 尺寸
    def check_dimensions(self):
        tol_a = self.tol("angle")
        if self.on("dimension.angle_text"):
            want = self.pack.value("dimension.angle_text")
            target = float(want["text_rotation"])
            vars_ = want.get("dim_vars") or {}
            for d in self.dw.dims:
                if d.dimtype & 0x0F not in (2, 5):
                    continue
                ov = d.override()
                got_vars = {k: ov.get(k) for k in vars_}
                bad_vars = {k: v for k, v in got_vars.items() if v != vars_[k]}
                rots = []
                blk_name = d.dxf.get("geometry")
                if blk_name and blk_name in self.dw.doc.blocks:
                    for t in self.dw.doc.blocks.get(blk_name).query("TEXT MTEXT"):
                        r = float(t.get_rotation()) if t.dxftype() == "MTEXT" else float(t.dxf.get("rotation", 0))
                        rots.append(r)
                bad_rot = [r for r in rots if _norm_angle(r - target) > tol_a]
                if bad_vars or bad_rot:
                    parts = []
                    if bad_rot:
                        parts.append(f"数字旋转 {bad_rot[0]:.1f}°")
                    if bad_vars:
                        parts.append("、".join(f"{k}={v}（应为 {vars_[k]}）" for k, v in bad_vars.items()))
                    tp = d.dxf.get("text_midpoint")
                    self.issue("dimension.angle_text", "角度标注数字没有水平书写：" + "；".join(parts),
                               {"entity": "DIMENSION", "handle": d.dxf.get("handle"), "layer": d.dxf.get("layer"),
                                "text": d.dxf.get("text"), "xy": [round(tp.x, 2), round(tp.y, 2)] if tp is not None else None})
            for t in self.dw.texts:  # 已分解的角度数字
                if ("°" in t["text"] or "%%d" in t["text"].lower()) and _norm_angle(t["rotation"] - target) > tol_a:
                    self.issue("dimension.angle_text", f"含 ° 的文字旋转 {t['rotation']:.1f}°，角度数字应水平书写",
                               _example(t))
        if self.on("dimension.arrow"):
            if self.thick is None or not self.dw.dims:
                self.skip("dimension.arrow", "没识别出粗线线宽或图上没有尺寸标注")
            else:
                k = float(self.pack.value("dimension.arrow")["min_length_factor"])
                need = k * _mm(self.thick)
                bad = defaultdict(list)
                for d in self.dw.dims:
                    ov = d.override()
                    asz = float(ov.get("dimasz", 0) or 0) * float(ov.get("dimscale", 1.0) or 1.0)
                    if asz < need - self.tol("text_height"):
                        bad[round(asz, 3)].append(d)
                for asz, ds in bad.items():
                    self.issue("dimension.arrow", f"箭头长 {asz:g} < {k:g}×粗线宽 {_mm(self.thick):g} = {need:g}（{len(ds)} 处）",
                               {"dimasz": asz, "count": len(ds), "handles": [x.dxf.get("handle") for x in ds[:MAX_EXAMPLES]]})

    # ---- 线宽
    def check_lineweights(self):
        used = sorted(self.lw_counts)
        if self.on("lines.weights.series"):
            series = [float(x) for x in self.pack.value("lines.weights.series")]
            for lw in used:
                if not any(abs(_mm(lw) - s) < 1e-6 for s in series):
                    ex = next(u for u in self.dw.lw_uses if u[0] == lw)
                    self.issue("lines.weights.series", f"线宽 {_mm(lw):g} mm 不在系列 {series} 里（{self.lw_counts[lw]} 个实体）",
                               {"lineweight": _mm(lw), "count": self.lw_counts[lw], "layer": ex[1], "handle": ex[2]})
        if self.on("lines.weights.count"):
            n = int(self.pack.value("lines.weights.count"))
            if len(used) > n:
                layers = defaultdict(set)
                for lw, layer, _ in self.dw.lw_uses:
                    layers[_mm(lw)].add(layer)
                self.issue("lines.weights.count", f"图上用了 {len(used)} 种线宽 {[_mm(x) for x in used]}，应只用粗细 {n} 种",
                           {"by_lineweight": {f"{k:g}": sorted(v) for k, v in layers.items()}})
        if self.on("lines.weights.ratio"):
            if self.thick is None or self.thin is None or self.thin == 0:
                self.skip("lines.weights.ratio", "没识别出粗、细两种线宽")
            else:
                want = float(self.pack.value("lines.weights.ratio"))
                ratio = self.thick / self.thin
                self.ev.measure("粗细线宽比", round(ratio, 3), "", f"粗 {_mm(self.thick):g} / 细 {_mm(self.thin):g}", "derived")
                if abs(ratio - want) > want * self.tol("lineweight_ratio"):
                    self.issue("lines.weights.ratio", f"粗线 {_mm(self.thick):g} / 细线 {_mm(self.thin):g} = {ratio:.2f}，应为 {want:g}:1",
                               {"thick_mm": _mm(self.thick), "thin_mm": _mm(self.thin)})

    # ---- 图层
    def check_layers(self):
        rids = ("layers.known", "layers.id", "layers.color", "layers.linetype")
        if "layers.table" not in self.pack:
            for rid in rids:
                if self.on(rid):
                    self.skip(rid, "规则包没有 layers.table")
            return
        active = {rid: self.on(rid) for rid in rids}
        exempt = set(self.pack.rule("layers.table").get("exempt") or [])
        no_id, report = [], []
        for name, n in sorted(self.dw.layers_used.items()):
            if name in exempt or not self.dw.doc.layers.has_entry(name):
                continue
            lay = self.dw.doc.layers.get(name)
            row, how = self.layer_entry(name)
            color, lt = abs(int(lay.dxf.color)), str(lay.dxf.linetype).upper()
            report.append({"layer": name, "entities": n, "color": color, "linetype": lt,
                           "lineweight": _mm(lay.dxf.lineweight) if lay.dxf.lineweight >= 0 else None,
                           "matched": f"{row['id']} {row['name']}" if row else None, "by": how})
            if row is None:
                if active["layers.known"]:
                    self.issue("layers.known", f"图层「{name}」对不上分层表（{n} 个实体）",
                               {"layer": name, "color": color, "linetype": lt})
                continue
            if how == "alias" and active["layers.id"]:
                no_id.append(f"{name}→{row['id']}")
            if active["layers.color"] and row.get("aci") is not None and color != int(row["aci"]):
                self.issue("layers.color", f"图层「{name}」颜色 {color}，按 {row['id']} {row['name']} 应为 {row['color']}（{row['aci']}）",
                           {"layer": name, "color": color, "expected": row["aci"]})
            lts = [str(x).upper() for x in (row.get("linetypes") or [])]
            if active["layers.linetype"] and lts and lt not in lts:
                self.issue("layers.linetype", f"图层「{name}」线型 {lt}，按 {row['id']} {row['name']} 应为 {'/'.join(lts)}",
                           {"layer": name, "linetype": lt, "expected": lts})
        if no_id:
            self.issue("layers.id", f"层名没带分层标识号：{'、'.join(no_id)}", {"layers": no_id})
        self.details["layers"] = report

    # ---- 比例
    def check_scale(self):
        rid = "scale.series"
        if not self.on(rid):
            return
        v = self.pack.value(rid)
        labels = self.pack.rule(rid).get("labels") or []
        found = []  # (a, b, 来源文字条目, 是否标题栏)
        if self.tb is not None and labels:
            tbt = self.tb_texts()
            for t in tbt:
                if not any(lb in t["text"] for lb in labels):
                    continue
                pairs = RATIO_RE.findall(t["text"])
                if not pairs:  # 比例值在相邻格：右边同一行，或正下方一格（GB/T 10609.1 图A.1 标签在上、值在下）
                    h = max(t["heights"] or [3.5])
                    dx, dy = self.tol("scale_value_dx"), self.tol("scale_value_dy")
                    near = []
                    for o in tbt:
                        if o is t:
                            continue
                        ddx, ddy = o["xy"][0] - t["xy"][0], t["xy"][1] - o["xy"][1]
                        if abs(ddy) <= h and 0 < ddx:                # 右边同一行（取最近的）
                            near.append((ddx, o))
                        elif 0 < ddy <= dy and -h <= ddx <= dx:      # 正下方
                            near.append((math.hypot(ddx, ddy), o))
                    for _, o in sorted(near, key=lambda x: x[0]):
                        pairs = RATIO_RE.findall(o["text"])
                        if pairs:
                            t = o
                            break
                if not pairs:
                    self.issue(rid, "标题栏比例栏没有比例值", _example(t))
                for a, b in pairs:
                    found.append((a, b, t, True))
        tb_ids = {id(f[2]) for f in found}
        for t in self.dw.texts:
            if id(t) in tb_ids or len(t["text"]) > 20 or (self.tb is not None and t in self.tb_texts()):
                continue
            for a, b in RATIO_RE.findall(t["text"]):
                found.append((a, b, t, False))
        self.details["scales"] = [f"{a}:{b}" for a, b, _, _ in found]
        for a, b, t, _in_tb in found:
            ok, second = self.scale_ok(float(a), float(b), v)
            if not ok:
                self.issue(rid, f"比例 {a}:{b} 不在 GB/T 14690 系列里", _example(t))
            elif second:
                self.issue(rid, f"比例 {a}:{b} 属第二系列，允许但不优先", _example(t), level="info",
                           next_step="能用第一系列（1:2、1:5、2:1、5:1 等）时优先用第一系列")

    @staticmethod
    def scale_ok(a: float, b: float, v: dict) -> tuple[bool, bool]:
        if a <= 0 or b <= 0:
            return False, False
        if abs(a - b) < 1e-9:
            return True, False
        if abs(b - 1) < 1e-9:
            n, grp = a, v["enlarge"]
        elif abs(a - 1) < 1e-9:
            n, grp = b, v["reduce"]
        else:
            return False, False
        k = math.floor(math.log10(n) + 1e-9)
        m = n / 10 ** k
        if any(abs(m - float(x)) < 1e-6 for x in grp["first"]):
            return True, False
        if any(abs(m - float(x)) < 1e-6 or abs(n - float(x)) < 1e-6 for x in grp.get("second", [])):
            return True, True
        return False, False

    # ---- 版面
    def check_layout(self):
        r_in, r_line = "layout.text_inside_frame", "layout.text_clear_of_lines"
        want_in, want_line = self.on(r_in), self.on(r_line)
        if not (want_in or want_line):
            return
        if self.frame is None:
            for rid in (r_in, r_line):
                if rid in self.ran:
                    self.skip(rid, "没有识别出图框")
            return
        if want_line and self.tb is None:
            self.skip(r_line, "没找到标题栏")
            want_line = False
        tol, clear = self.tol("length"), self.tol("text_line_clearance")
        zmax = int(self.tol("zone_label_max_chars"))
        outside, on_line = [], []
        tb_segs = []
        if want_line:
            tb_box = (self.tb[0] - tol, self.tb[1] - tol, self.tb[2] + tol, self.tb[3] + tol)
            tb_segs = [sg for sg in self.dw.segs if _inside((min(sg.x1, sg.x2), min(sg.y1, sg.y2), max(sg.x1, sg.x2),
                                                            max(sg.y1, sg.y2)), tb_box, 0)]
        for t in self.dw.texts:
            if not t["text"].strip():
                continue
            box = self.text_box(t)
            if box is None:
                continue
            if want_in and not _inside(box, self.frame, tol):
                s = t["text"].strip()
                zone_label = len(s) <= zmax and s.isalnum() and (self.sheet is None or _inside(box, self.sheet, tol))
                if not zone_label:
                    outside.append(t)
            if want_line and _center_in(box, self.tb):
                inner = (box[0] + clear, box[1] + clear, box[2] - clear, box[3] - clear)
                hit = next((sg for sg in tb_segs if _seg_hits_box(sg, inner)), None)
                if hit is not None:
                    on_line.append((t, hit))
        if outside:
            self.issue(r_in, f"{len(outside)} 处文字超出图框", {"count": len(outside),
                                                           "examples": [_example(t) for t in outside[:MAX_EXAMPLES]]})
        if on_line:
            self.issue(r_line, f"标题栏里 {len(on_line)} 处文字压在格线上",
                       {"count": len(on_line), "examples": [{**_example(t), "line_handle": sg.handle}
                                                            for t, sg in on_line[:MAX_EXAMPLES]]})

    def _dim_parts(self):
        """每个 DIMENSION 块里的数字（文字项）和线段（世界坐标；尺寸块按原点插入）。"""
        if hasattr(self, "_dim_cache"):
            return self._dim_cache
        out = []
        doc = self.dw.doc
        for d in self.dw.dims:
            name = d.dxf.get("geometry")
            blk = doc.blocks.get(name) if name else None
            if blk is None:
                continue
            texts, segs = [], []
            h = d.dxf.get("handle", "")
            for e in blk:
                et = e.dxftype()
                if et in ("MTEXT", "TEXT"):
                    if et == "MTEXT":
                        txt, hh, rot = e.plain_text(), float(e.dxf.get("char_height", 0) or 0), float(e.get_rotation())
                    else:
                        txt, hh, rot = e.dxf.get("text", ""), float(e.dxf.get("height", 0) or 0), float(e.dxf.get("rotation", 0) or 0)
                    ins = e.dxf.get("insert")
                    texts.append({"entity": e, "etype": "DIMENSION", "handle": h, "layer": d.dxf.get("layer", "0"),
                                  "text": txt, "heights": [hh] if hh > 0 else [], "wf": 1.0, "rotation": rot,
                                  "style": e.dxf.get("style", "Standard"), "font": "", "bigfont": "",
                                  "xy": [round(ins.x, 2), round(ins.y, 2)] if ins is not None else None,
                                  "cjk": bool(CJK_RE.search(txt)), "in_block": True})
                elif et == "LINE":
                    s, en = e.dxf.start, e.dxf.end
                    segs.append(Seg(s.x, s.y, en.x, en.y, 0, e.dxf.get("layer", "0"), h, et))
            out.append((h, texts, segs))
        self._dim_cache = out
        return out

    # ---- 尺寸数字不被图线穿过
    def check_dim_text_lines(self):
        rid = "dimension.text_clear_of_lines"
        if not self.on(rid):
            return
        parts = self._dim_parts()
        if not parts:
            self.skip(rid, "图上没有尺寸（DIMENSION）")
            return
        clear = self.tol("text_line_clearance")
        hits = []
        for h, texts, _own in parts:
            others = [sg for oh, _t, segs in parts if oh != h for sg in segs]
            for t in texts:
                if not t["text"].strip():
                    continue
                box = self.text_box(t)
                if box is None:
                    continue
                inner = (box[0] + clear, box[1] + clear, box[2] - clear, box[3] - clear)
                what = next((f"{sg.etype}（图层 {sg.layer}）" for sg in self.dw.segs if _seg_hits_box(sg, inner)), None)
                if what is None:
                    what = next((f"另一条尺寸的线（尺寸句柄 {sg.handle}）" for sg in others if _seg_hits_box(sg, inner)), None)
                if what is None:
                    for cx, cy, r in self.dw.circles:
                        near = math.hypot(max(inner[0] - cx, 0, cx - inner[2]), max(inner[1] - cy, 0, cy - inner[3]))
                        far = max(math.hypot(x - cx, y - cy) for x in (inner[0], inner[2]) for y in (inner[1], inner[3]))
                        if near < r < far:
                            what = f"圆（圆心 {cx:.1f},{cy:.1f} 半径 {r:.1f}）"
                            break
                if what is not None:
                    hits.append({**_example({**t, "layer": t["layer"]}), "crossed_by": what})
        if hits:
            self.issue(rid, f"{len(hits)} 处尺寸数字被图线穿过：" + "；".join(f"「{x['text']}」被{x['crossed_by']}穿过" for x in hits[:3]),
                       {"count": len(hits), "examples": hits[:MAX_EXAMPLES]})

    # ---- 版面均衡
    def check_balance(self):
        rid = "layout.balance"
        if not self.on(rid):
            return
        if self.frame is None:
            self.skip(rid, "没有识别出图框")
            return
        fx0, fy0, fx1, fy1 = self.frame
        tol = self.tol("length") * 2
        tb = self.tb

        def keep_pt(x, y):
            if not (fx0 + tol < x < fx1 - tol and fy0 + tol < y < fy1 - tol):
                return False
            return not (tb is not None and tb[0] - tol <= x <= tb[2] + tol and tb[1] - tol <= y <= tb[3] + tol)

        xs, ys = [], []
        for sg in self.dw.segs:   # 图框线、对中符号、分区线有端点落在图框线上或框外，标题栏内的线都不算
            if keep_pt(sg.x1, sg.y1) and keep_pt(sg.x2, sg.y2):
                xs += [sg.x1, sg.x2]
                ys += [sg.y1, sg.y2]
        for cx, cy, r in self.dw.circles:
            if keep_pt(cx, cy):
                xs += [cx - r, cx + r]
                ys += [cy - r, cy + r]
        for _h, texts, segs in self._dim_parts():
            for sg in segs:
                xs += [sg.x1, sg.x2]
                ys += [sg.y1, sg.y2]
        for t in self.dw.texts:
            box = self.text_box(t) if t["text"].strip() else None
            if box and keep_pt((box[0] + box[2]) / 2, (box[1] + box[3]) / 2):
                xs += [box[0], box[2]]
                ys += [box[1], box[3]]
        if not xs:
            self.skip(rid, "图框内没有内容")
            return
        cx0, cx1, cy0, cy1 = min(xs), max(xs), min(ys), max(ys)
        bottom_ref = tb[3] if tb is not None and cy0 >= tb[3] - tol else fy0  # 内容都在标题栏上方时，下方留白量到标题栏顶
        m = {"上": fy1 - cy1, "下": cy0 - bottom_ref, "左": cx0 - fx0, "右": fx1 - cx1}
        ratio, min_diff = self.tol("layout_balance_ratio"), self.tol("layout_balance_min_diff")
        self.details["layout_margins"] = {k: round(v, 1) for k, v in m.items()}
        for a, b in (("上", "下"), ("左", "右")):
            big, small = max(m[a], m[b]), min(m[a], m[b])
            if big - small > min_diff and big > ratio * max(small, 1.0):
                side = a if m[a] > m[b] else b
                self.issue(rid, f"版面不均衡：{a}方留白 {m[a]:.0f}mm、{b}方留白 {m[b]:.0f}mm，{side}方空得多",
                           {"content_box": [round(v, 1) for v in (cx0, cy0, cx1, cy1)], "margins": self.details["layout_margins"]})

    # ---- 剖面符号与材料类别
    def hatch_category(self, e, layer: str, v: dict) -> tuple[str | None, str]:
        app, key = v.get("xdata_appid"), v.get("xdata_key")
        if app and key and e.has_xdata(app):
            for code, val in e.get_xdata(app):
                if code == 1000 and isinstance(val, str) and "=" in val:
                    k, _, cat = val.partition("=")
                    if k.strip() == key and cat.strip() in v["categories"]:
                        return cat.strip(), f"XDATA {app} {val}"
        kws = [(kw, cat) for cat, lst in (v.get("layer_keywords") or {}).items() for kw in lst]
        for kw, cat in sorted(kws, key=lambda x: -len(x[0])):
            if kw in layer:
                return cat, f"图层名含「{kw}」"
        return None, ""

    def check_hatch(self):
        rid = "hatch.material"
        if not self.on(rid):
            return
        if not self.dw.hatches:
            self.skip(rid, "图上没有剖面线（HATCH）")
            return
        v = self.pack.value(rid)
        atol = self.tol("angle")
        tagged = untagged = 0
        for e, layer, handle in self.dw.hatches:
            cat, how = self.hatch_category(e, layer, v)
            if cat is None:
                untagged += 1
                continue
            tagged += 1
            sym_rule = v["categories"][cat]
            sym = self.pack.value(sym_rule)
            pats = {str(k).upper(): float(a) for k, a in (sym.get("dxf_patterns") or {}).items()}
            name = str(e.dxf.get("pattern_name", "")).upper()
            if e.dxf.get("solid_fill", 0) or name == "SOLID":
                continue  # 涂黑（窄剖面区域）不按图案判断
            where = {"entity": "HATCH", "handle": handle, "layer": layer, "pattern": name, "category": cat, "by": how}
            if name not in pats:
                self.issue(rid, f"剖面线图案 {name} 与材料类别「{cat}」不符，应为 {'/'.join(pats)}（{self.pack.cite(sym_rule)}）",
                           where)
                continue
            ang = (pats[name] + float(e.dxf.get("pattern_angle", 0) or 0)) % 180
            ok = [float(a) % 180 for a in sym.get("line_angles") or []]
            if ok and not any(_norm_angle(ang - a) <= atol for a in ok):
                self.issue(rid, f"剖面线倾角 {ang:g}°，「{cat}」剖面符号应为 {'/'.join(f'{a:g}°' for a in ok)}"
                                f"（主要轮廓倾斜时可按轮廓 45°，请人工确认）", {**where, "line_angle": ang})
        self.details["hatches"] = {"total": len(self.dw.hatches), "tagged": tagged, "untagged": untagged}
        if untagged:
            self.skipped[rid + "（部分）"] = f"{untagged} 处剖面线没标材料类别（XDATA 或图层名），未查图案"

    # ---- 公差、几何公差、基准、表面结构（只查带 CADKIT XDATA 的，即 cadkit.drawing 画的）
    def xapp(self) -> str:
        return str(self.pack.value("hatch.material").get("xdata_appid", "CADKIT")) if "hatch.material" in self.pack else "CADKIT"

    @staticmethod
    def _kv(e, app):
        if not e.has_xdata(app):
            return None
        out = {}
        for code, val in e.get_xdata(app):
            if code == 1000 and isinstance(val, str) and "=" in val:
                k, _, v = val.partition("=")
                out[k.strip()] = v.strip()
        return out or None

    def h_ref(self):
        """尺寸数字字高（按幅面，规则包 text.heights_by_sheet.latin）；识别不出幅面返回 None。"""
        if "text.heights_by_sheet" not in self.pack or self.sheet_name is None:
            return None
        try:
            return float(self.pack.value("text.heights_by_sheet")["latin"][self.sheet_name])
        except (KeyError, TypeError):
            return None

    def _texts_in(self, box, pad=0.01):
        x0, y0, x1, y1 = box
        return [t for t in self.dw.texts if t["xy"] and x0 - pad <= t["xy"][0] <= x1 + pad and y0 - pad <= t["xy"][1] <= y1 + pad]

    @staticmethod
    def _pbox(e):
        pts = [(p[0], p[1]) for p in e.get_points("xy")] if e.dxftype() == "LWPOLYLINE" else []
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def _where(self, e, **kw):
        return {"entity": e.dxftype(), "handle": e.dxf.get("handle", ""), "layer": e.dxf.get("layer", ""), **kw}

    def check_symbols(self):
        app = self.xapp()
        tagged = [(e, kv) for e in self.dw.msp if (kv := self._kv(e, app))]
        by = defaultdict(list)
        for e, kv in tagged:
            by[kv.get("kind")].append((e, kv))
        h = self.h_ref()
        tol_h = self.tol("text_height")
        none_why = f"图上没有带 {app} XDATA 的此类标注（不是 cadkit.drawing 画的不查）"
        if any(self.pack.auto(r) for r in ("gdt.frame", "gdt.datum", "surface.symbol", "tolerance.notation", "tolerance.fit_codes")):
            self.skipped["公差类标注（无 XDATA 的）"] = f"没有 {app} XDATA 的框格、基准、粗糙度符号、公差无法识别，未查"
        # 几何公差框格
        if self.on("gdt.frame"):
            if not by["gdt"]:
                self.skip("gdt.frame", none_why)
            elif h is None:
                self.skip("gdt.frame", "没识别出幅面，无法定尺寸数字字高")
            else:
                v = self.pack.value("gdt.frame")
                lo, hi = min(v["datum_cells"]), max(v["datum_cells"])
                for e, kv in by["gdt"]:
                    box = self._pbox(e)
                    hh = box[3] - box[1]
                    want = h * float(v["height_factor"])
                    if abs(hh - want) > tol_h:
                        self.issue("gdt.frame", f"几何公差框格格高 {hh:g}，应为尺寸数字高 {h:g} 的 {v['height_factor']} 倍 = {want:g}",
                                   self._where(e, xy=[round(box[0], 2), round(box[1], 2)], height=round(hh, 3)))
                    wt = h * float(v["text_height_factor"])
                    for t in self._texts_in(box):
                        for ht in t["heights"]:
                            if abs(ht - wt) > tol_h:
                                self.issue("gdt.frame", f"框格内字符「{t['text']}」字高 {ht:g}，应与尺寸数字等高 {wt:g}", _example(t))
                    n = sum(1 for _, k2 in by["gdt_div"] if k2.get("id") == kv.get("id")) + 1
                    dc = n - 2
                    if dc < 0 or (dc > 0 and not lo <= dc <= hi):
                        self.issue("gdt.frame", f"框格分成 {n} 格，应为两格或三格（基准 {lo}~{hi} 格）", self._where(e))
                    if self.thin is not None and abs(self.dw.eff_lw(e, e.dxf.get("layer", "0"), None) - self.thin) > 1:
                        self.issue("gdt.frame", "框格应画细实线", self._where(e))
        # 基准符号
        if self.on("gdt.datum"):
            if not by["datum"]:
                self.skip("gdt.datum", none_why)
            elif h is None:
                self.skip("gdt.datum", "没识别出幅面，无法定尺寸数字字高")
            else:
                v = self.pack.value("gdt.datum")
                for e, kv in by["datum"]:
                    box = self._pbox(e)
                    hh, ww = box[3] - box[1], box[2] - box[0]
                    want = h * float(v["box_height_factor"])
                    if abs(hh - want) > tol_h or abs(ww - hh) > tol_h:
                        self.issue("gdt.datum", f"基准方格 {ww:g}×{hh:g}，应为与框格等高的方格 {want:g}",
                                   self._where(e, xy=[round(box[0], 2), round(box[1], 2)]))
                    ts = self._texts_in(box)
                    if not any(re.fullmatch(r"[A-Z]", t["text"].strip()) for t in ts):
                        self.issue("gdt.datum", "基准方格里没有单个大写字母", self._where(e))
                    for t in ts:
                        if any(abs(ht - h) > tol_h for ht in t["heights"]):
                            self.issue("gdt.datum", f"基准字母字高 {t['heights'][0]:g}，应与尺寸数字等高 {h:g}", _example(t))
                    tri = [k2 for _, k2 in by["datum_tri"] if k2.get("id") == kv.get("id")]
                    if not tri:
                        self.issue("gdt.datum", "基准方格没有配套的基准三角形", self._where(e))
                    elif tri[0].get("fill") not in v["triangle"]:
                        self.issue("gdt.datum", f"基准三角形只能是 {'/'.join(v['triangle'])}，实际 {tri[0].get('fill')}", self._where(e))
        # 表面结构符号
        if self.on("surface.symbol"):
            if not by["roughness"]:
                self.skip("surface.symbol", none_why)
            else:
                t = self.pack.value("surface.symbol")
                s60 = math.sin(math.radians(60))
                groups = defaultdict(dict)
                for e, kv in by["roughness"]:
                    groups[kv.get("id")][kv.get("role")] = e
                texts = {kv.get("id"): e for e, kv in by["roughness_text"]}
                for rid, parts in groups.items():
                    te = texts.get(rid)
                    if te is None or "short" not in parts or "long" not in parts:
                        self.issue("surface.symbol", "粗糙度符号缺短腿、长腿或数值文字，无法核对比例", self._where(next(iter(parts.values()))))
                        continue
                    ht = float(te.dxf.height)
                    i = min(range(len(t["h"])), key=lambda k: abs(float(t["h"][k]) - ht))
                    if abs(float(t["h"][i]) - ht) > tol_h:
                        self.issue("surface.symbol", f"粗糙度数字字高 {ht:g} 不在表里 {t['h']}", self._where(te))
                        continue
                    def leg(e):
                        return math.hypot(e.dxf.end.x - e.dxf.start.x, e.dxf.end.y - e.dxf.start.y)
                    H1, H2 = leg(parts["short"]) * s60, leg(parts["long"]) * s60
                    w = self._where(parts["long"], h=ht, H1=round(H1, 3), H2=round(H2, 3))
                    if abs(H1 - float(t["H1"][i])) > tol_h:
                        self.issue("surface.symbol", f"符号 H1={H1:g}，h={ht:g} 时应为 {t['H1'][i]:g}", w)
                    if H2 < float(t["H2_min"][i]) - tol_h:
                        self.issue("surface.symbol", f"符号 H2={H2:g}，h={ht:g} 时不应小于 {t['H2_min'][i]:g}", w)
                    lw = _mm(self.dw.eff_lw(parts["long"], parts["long"].dxf.get("layer", "0"), None))
                    if abs(lw - float(t["d"][i])) > 0.01:
                        self.issue("surface.symbol", f"符号线宽 {lw:g}，h={ht:g} 时应为 {t['d'][i]:g}", w)
        # 尺寸公差注法、公差带代号
        tdims = [(d, self._kv(d, app)) for d in self.dw.dims]
        tol_dims = [(d, kv) for d, kv in tdims if (kv or {}).get("kind") == "tolerance" or self._dv(d, "dimtol", 0)]
        if self.on("tolerance.notation"):
            if not tol_dims:
                self.skip("tolerance.notation", "图上没有带偏差的尺寸")
            elif h is None:
                self.skip("tolerance.notation", "没识别出幅面，无法定尺寸数字字高")
            else:
                v = self.pack.value("tolerance.notation")
                series = sorted(float(x) for x in self.pack.value("text.heights"))
                for d, kv in tol_dims:
                    if not self._dv(d, "dimtol", 0):
                        continue
                    txt = self._dv(d, "dimtxt", 2.5) * self._dv(d, "dimscale", 1.0)
                    got = txt * self._dv(d, "dimtfac", 1.0)
                    sym = abs(self._dv(d, "dimtp", 0) - self._dv(d, "dimtm", 0)) < 1e-9
                    if sym and v.get("symmetric_same_height") and abs(got - txt) > tol_h:
                        self.issue("tolerance.notation", f"对称偏差数字字高 {got:g}，应与尺寸数字同高 {txt:g}", self._where(d))
                    elif not sym:
                        i = min(range(len(series)), key=lambda k: abs(series[k] - txt))
                        want = series[max(0, min(len(series) - 1, i + int(v["deviation_size_step"])))]
                        if abs(got - want) > tol_h:
                            self.issue("tolerance.notation", f"偏差数字字高 {got:g}，应比尺寸数字 {txt:g} 小一号 = {want:g}", self._where(d))
        if self.on("tolerance.fit_codes"):
            fits = [(d, kv) for d, kv in tdims if (kv or {}).get("form") == "fit"]
            if not fits:
                self.skip("tolerance.fit_codes", "图上没有公差带 / 配合代号")
            for d, kv in fits:
                code = (d.dxf.get("text", "") or "").split("<>")[-1]
                for k, part in enumerate(code.split("/")):
                    m = re.fullmatch(r"([A-Za-z]{1,2})(\d{1,2})", part)
                    ok = bool(m) and 1 <= int(m.group(2)) <= 18
                    if ok and "/" in code:  # 配合代号：孔（大写）在前、轴（小写）在后
                        ok = m.group(1).isupper() == (k == 0)
                    if not ok:
                        self.issue("tolerance.fit_codes", f"公差带代号「{part}」不合规（字母 + 公差等级 1~18；配合代号孔大写在前、轴小写在后）",
                                   self._where(d, text=code))

    def _dv(self, d, name, default):
        """标注变量：先看实体上的覆盖，再看标注样式，都没有用默认值。"""
        v = d.override().get(name, None)
        return default if v is None else v

    # ---- 收尾
    def finish(self):
        ev, pack = self.ev, self.pack
        issues = ev.d["issues"]
        n_err = sum(i["level"] == "error" for i in issues)
        n_warn = sum(i["level"] == "warning" for i in issues)
        codes = Counter(i["code"] for i in issues if i["level"] == "error")
        sheet = self.sheet_name or "未识别幅面"
        ev.d["summary"] = (f"{sheet} 图纸按 {pack.id} 检查：error {n_err} 条、warning {n_warn} 条"
                           + (f"；问题集中在 {'、'.join(c for c, _ in codes.most_common(6))}" if codes else "；未发现必须修改的问题"))
        manual = [{"id": r["id"], "title": r["title"], "rule": pack.cite(r["id"]), "check": r["check"],
                   "verified": r["verified"]} for r in pack.rules.values() if r["check"] in ("manual", "planned")]
        unverified_auto = [r for r in self.ran if not pack.rule(r)["verified"]]
        self.details.update({
            "standard": {"id": pack.id, "version": pack.info.get("version"), "path": str(pack.path)},
            "sheet": {"name": self.sheet_name, "rect": [round(v, 2) for v in self.sheet] if self.sheet else None},
            "frame": [round(v, 2) for v in self.frame] if self.frame else None,
            "title_block": [round(v, 2) for v in self.tb] if self.tb else None,
            "auto_checked": self.ran, "auto_skipped": self.skipped, "manual_checklist": manual,
            "unverified_rules_used": unverified_auto, "entity_counts": dict(Counter(e.dxftype() for e in self.dw.msp)),
        })
        ev.d["details"] = self.details
        skipped_txt = "；".join(f"{k}（{v}）" for k, v in self.skipped.items()) or "无"
        ev.d["coverage"] = (
            f"只查模型空间（{len(self.dw.msp)} 个实体，块已展开；图纸空间布局未查）。"
            f"自动检查 {len(self.ran)} 项：{'、'.join(self.ran)}。"
            f"跳过：{skipped_txt}。"
            f"需人工审图 {sum(m['check'] == 'manual' for m in manual)} 项、计划实现 {sum(m['check'] == 'planned' for m in manual)} 项"
            f"（清单见 details.manual_checklist：视图与剖视标注、剖面线、图线用途、明细栏格式、标题栏格子尺寸、公差与表面结构等）。"
            f"未查：MTEXT 内联字体（\\f）、实体级颜色覆盖、圆弧/样条组成的图框、文字内容是否正确。"
            + (f"以下自动规则的数值尚未核实（verified: false），结论供参考：{'、'.join(unverified_auto)}。" if unverified_auto else "")
            + ("；".join(self.dw.skipped) if self.dw.skipped else ""))


# ---------------------------------------------------------------- 对外接口
def _open(path: Path):
    try:
        import ezdxf
    except ImportError as e:
        raise DependencyError("缺 ezdxf", "运行 python scripts/setup_env.py 装好环境") from e
    if not path.is_file():
        raise InputError(f"找不到图纸文件：{path}", "检查路径；中文路径请整体加引号")
    if path.suffix.lower() == ".dwg":
        raise UnsupportedError("暂不支持 DWG", "在 CAD 软件里另存为 DXF（R2013 以上）后再检查")
    try:
        return ezdxf.readfile(str(path))
    except (IOError, ezdxf.DXFStructureError, ezdxf.DXFVersionError, UnicodeDecodeError) as e:
        raise InputError(f"DXF 打不开：{e}", "确认文件是完整的 DXF（不是 DWG 改了后缀），在 CAD 里重新另存为 DXF") from e


def check(dxf_path: str | Path, standard: str | Path = "gb-drawing", options: dict | None = None) -> Evidence:
    """检查一张 DXF 工程图。options: {"binding": True/False/None(自动判断)}。出错抛 InputError/UnsupportedError/DependencyError。"""
    opts = options or {}
    path = Path(dxf_path)
    pack = standards.load(standard)
    doc = _open(path)
    msp = doc.modelspace()
    if len(msp) == 0:
        busy = [lay.name for lay in doc.layouts if lay.name != "Model" and len(lay) > 0]
        if busy:
            raise UnsupportedError(f"模型空间是空的，内容在图纸空间布局 {busy}", "把图纸内容放到模型空间（1:1 图纸坐标）再检查")
        raise InputError("DXF 是空图（模型空间和图纸空间都没有实体）", "确认导出的是有内容的工程图")
    dw = Drawing(doc)
    return Checker(path, pack, opts.get("binding")).run(dw)


def _print_summary(d: dict) -> None:
    print(d["summary"])
    by = Counter((i["level"], i["code"]) for i in d["issues"])
    for (lv, code), n in sorted(by.items(), key=lambda x: ({"error": 0, "warning": 1, "info": 2}[x[0][0]], x[0][1])):
        first = next(i for i in d["issues"] if i["code"] == code and i["level"] == lv)
        print(f"  [{lv}] {code} ×{n}：{first['message'][:90]}（{first['rule']}）")


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="drawing_check", description="按制图规则包检查 DXF 工程图，输出证据 JSON")
    ap.add_argument("dxf", help="要检查的 DXF 文件")
    ap.add_argument("--json", help="证据 JSON 输出路径")
    ap.add_argument("--standard", default="gb-drawing", help="规则包名（standards/<名>.yaml）或 yaml 路径，默认 gb-drawing")
    ap.add_argument("--binding", action=argparse.BooleanOptionalAction, default=None,
                    help="图框留装订边（--binding）或不留（--no-binding）；不写则自动判断")
    a = ap.parse_args(argv)
    try:
        ev = check(a.dxf, a.standard, {"binding": a.binding})
    except CadkitError as e:
        ev = Evidence(TOOL, tool_version=__version__, params={"dxf": a.dxf, "standard": a.standard})
        ev.fail(e.category, e.message, e.next_step)
        ev.d["summary"] = f"出错（{CATEGORY_ZH[e.category]}）：{e.message}"
        ev.d["coverage"] = "未完成检查"
        if a.json:
            ev.write(a.json)
        print(f"错误（{CATEGORY_ZH[e.category]}）：{e.message}\n下一步：{e.next_step}", file=sys.stderr)
        return EXIT_CODES[e.category]
    d = ev.to_dict()
    if a.json:
        p = ev.write(a.json)
        print(f"证据：{p}")
    _print_summary(d)
    return EXIT_CODES[d["status"]]


if __name__ == "__main__":
    sys.exit(main())
