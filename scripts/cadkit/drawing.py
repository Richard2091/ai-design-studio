"""cadkit.drawing：工程图零件库（Agent 画工程图的"笔"）。画哪些视图、标哪些尺寸、怎么排版由 Agent 决定。

所有制图参数从规则包读（默认 standards/gb-drawing.yaml）：图幅、图框边距、对中符号、分区、字高系列、汉字最小字高、
汉字宽度因子、字体、线宽组、图层（分层标识号、颜色、线型）、标题栏与明细栏格式、比例系列、箭头、尺寸界线、角度数字方向、
剖面线角度、剖切符号长度、线素长度。代码里不写标准数值；换 ISO 规则包（同一套规则 id）不用改代码。
标准没规定、软件又需要的值（尺寸界线起点间隙、剖面线间距、字体文件名候选等）放在 CONVENTION 里，标明是工程约定。

典型写法（完整例子见 assets/examples/step_drawing_example.py）：
    from cadkit.drawing import Drawing
    from cadkit.io import load_step
    part = load_step("零件.stp", flip=True)
    dw = Drawing("零件名", out_dir, standard="gb-drawing", model="零件.stp", 图号="X-01", 材料="按需求")
    pg = dw.page()
    F = pg.view(part, "front", (120, 180), 10)                               # 视图：方向 + 图上原点 + 比例
    F.dim((-8, 0, 10), (8, 0, 10), offset=12, text="%%c<>", expect=16, src="测量_summary.json M007")
    A = pg.section(part, (0, 0, 0), (1, 0, 0), (260, 180), 10, label="A–A")   # 剖视：剖切面 + 观察方向
    dw.save()   # 反读尺寸、查文字重叠、合规检查、出 PDF/DXF/PNG/网页预览和 出图证据.json；返回必须改的问题清单

装配图：pg.section([上壳, 下壳], ...) 不同零件剖面线方向/间距自动区分（同一零件各视图一致）；V.balloon() 零件序号；
pg.bom(rows) 明细栏画在标题栏上方、自下而上填写。
坐标约定：零件坐标毫米、Z 向上；图纸坐标毫米、图幅左下角为原点。视图方向用名字（front 主视、top 俯视、left 左视
（从左往右看，按第一角画法画在主视右边）、right、bottom、back、iso 轴测）或 (观察方向, 上方向)。
每条尺寸、引出说明、表格、技术要求里的数字都可以带 src="来源"（如 "measure.section M012"、"产品.json: wall"），
写进出图证据；带数字却没给来源的，save() 报 warning。
"""
from __future__ import annotations

import math
import re
import sys
import time
from pathlib import Path

import ezdxf
from ezdxf import units
from ezdxf.enums import TextEntityAlignment as TA

from . import __version__, standards
from .errors import InputError
from .evidence import Evidence
from .symbols import ALIASES as GDT_ALIASES, GLYPHS as GDT_GLYPHS

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

TOOL = "drawing.save"
# 工程约定（标准没规定、软件需要的值；不是标准数值）
CONVENTION = {
    "dimgap": 0.8,            # 尺寸数字与尺寸线的间隙
    "decimals": 2,            # 小数位规则（全图统一）：数值保留到 0.01，末尾的 0 不写（尺寸 dimzin=8；文字用 num()）
    "angle_decimals": 2,
    "hatch_spacing": 2.5,     # 剖面线图上间距（mm）；第 3 个起的零件间距乘 0.6 区分
    "center_ext": 3.0,        # 中心线超出轮廓的长度（GB 写 2~5，取中间值；centerline 自动按轮廓截齐）
    "label_gap": 4.0,         # 视图名离视图上沿的距离
    "cell_pad": 0.6,          # 表格文字离格线的间隙（正常排版）
    "cell_pad_min": 0.3,      # 格子太窄、压窄汉字时允许的最小间隙
    "cjk_min_width_factor": 0.6,  # 格子太窄时汉字宽度因子最多压到这里（会报 warning）
    "zone_length": 50.0,      # 分区长度取最接近这个值的偶数分区
    "balloon_dot": 0.5,       # 序号指引线末端圆点半径
    "smooth_angle": 0.002,    # 两面夹角小于此值（弧度）的棱边算光滑过渡（过渡线，细实线）
    "min_run": 0.2,           # 图上短于此长度的线段不画（退化面、零长边会投影成孤立黑点）
    "vis_eps": 0.01,          # 可见性复核：从边上的点朝观察者发射线，起点让开的距离（mm；回转面轮廓线处射线与曲面相切，太小会误判被挡）
    "wave_amp": 0.6,          # 波浪线振幅（图上 mm）
    "wave_len": 8.0,          # 波浪线波长（图上 mm）
    "square_gap": 0.15,       # □ 符号与数字的间隙（字高的倍数）
    "default_material": "unknown",  # 剖面材料类别：metal / nonmetal / unknown（未定时画通用剖面线，XDATA 写 unknown）
    "arrow_block": "CADKIT_ARROW",
    "fonts": {                # 字体文件候选（按顺序找本机有的；都没有就写第一个，DXF 在 CAD 里按名字找）
        "cjk": ["simfang.ttf", "FangSong.ttf", "STFANGSO.TTF", "gbcbig.shx"],
        "latin": ["isocpeur.ttf", "isocp.ttf", "isocteur.ttf", "gbenor.shx"],
    },
    "fallback_fonts": {"cjk": "msyh.ttc", "latin": "arial.ttf"},
    # 渲染 PNG / PDF 时字体备选顺序（DXF 样式里仍写标准字体名）
    "latin_render_chain": ["isocpeur.ttf", "osifont-lgpl3fe.ttf", "arial.ttf"],
    "cjk_render_chain": [
        "simfang.ttf", "FangSong.ttf", "STFANGSO.TTF",
        "NotoSerifCJK-Regular.ttc", "NotoSansCJK-Regular.ttc", "DroidSansFallbackFull.ttf", "msyh.ttc",
    ],
    "user_font_dir": "~/.ai-design-studio/fonts",
    # 符号（标准没给数值的部分，工程约定；有数值的从规则包读）
    "datum_tri_factor": 1.4,   # 基准三角形边长 = 此值 × 字高 h（GB/T 4458 系列课件未给定值）
    "datum_line_factor": 1.0,  # 基准三角形顶点到方格的连线长 = 此值 × h
    "gdt_pad_factor": 0.5,     # 公差值格里文字两侧留白 = 此值 × h
    "gdt_glyph_factor": 0.5,   # 特征符号半宽 = 此值 × h（符号约 h 见方，放在 2h 的格里）
    "rough_text_gap": 0.4,     # 粗糙度数值离横线的间隙（图上 mm）
    "rough_pad_factor": 0.5,   # 粗糙度横线两端留白 = 此值 × h
    "rough_circle_factor": 0.5,  # 不去除材料的圆直径 = 此值 × H1
    "rough_default_gap": 2.0,  # "其余"符号离标题栏 / 明细栏上沿的间距 = 此值 × h
    "tol_gap_extra": 0.5,      # 带偏差的尺寸：叠写的下偏差会往下探，数字与尺寸线的间隙加大 = 此值 × 偏差字高（实测 ezdxf 渲染）
    "fit_pattern": r"^[A-Za-z]{1,2}\d{1,2}(/[A-Za-z]{1,2}\d{1,2})?$",
}
# 图层用途 → 在规则包 layers.table 里按名称/别名找对应的行（行的 id、颜色、线型、粗细都来自规则包）
ROLE_ALIASES = {"thick": ["粗实线"], "thin": ["细实线"], "hidden": ["细虚线"], "center": ["细点画线"],
                "phantom": ["细双点画线"], "dim": ["尺寸线"], "leader": ["引出线"], "hatch": ["剖面线", "剖面符号"],
                "text": ["文本细实线", "文本"], "pending": None}
PENDING_LAYER_NAME = "待确认事项"
# 旧零件库（drawing_kit）的层名 → 用途，旧脚本照常能跑
LEGACY = {"粗实线": "thick", "细实线": "thin", "虚线": "hidden", "中心线": "center", "剖面线": "hatch", "尺寸": "dim",
          "文字": "text", "提示": "pending", "图框": "thick", "剖切符号": "thick", "引出线": "leader"}
VIEWS = {"front": ((0, -1, 0), (0, 0, 1)), "back": ((0, 1, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0)),
         "bottom": ((0, 0, -1), (0, -1, 0)), "left": ((-1, 0, 0), (0, 0, 1)), "right": ((1, 0, 0), (0, 0, 1)),
         "iso": ((1, -1, 0.8), (0, 0, 1))}
CJK_RE = re.compile("[⺀-鿿豈-﫿　-〿＀-￯]")  # 与 drawing_check 一致
CJK_EXTRA = "“”‘’…"  # 这些标点交给仿宋排（□ 留在数字字体里，和尺寸数字里的 □ 一致）
DIGIT_RE = re.compile(r"\d")


# ---------------------------------------------------------------- 规则包 → 出图参数
class Spec:
    """从规则包读出图参数。任何一个规则缺失都抛 InputError（说清缺哪个 id）。"""

    def __init__(self, standard="gb-drawing", sheet="A3", binding=True):
        pk = standards.load(standard)
        self.pack, self.sheet, self.binding = pk, sheet, binding
        sizes = pk.value("sheet.sizes")
        if sheet not in sizes:
            raise InputError(f"规则包 {pk.id} 没有幅面 {sheet}", f"可用幅面：{'、'.join(sizes)}")
        b, l_ = (float(x) for x in sizes[sheet])
        self.paper = (l_, b)  # 横放
        mg = pk.value("sheet.frame.margins")
        if binding:
            a, c = float(mg["binding"]["a"]), float(mg["binding"]["c"][sheet])
            self.frame = (a, c, l_ - c, b - c)
        else:
            e = float(mg["no_binding"]["e"][sheet])
            self.frame = (e, e, l_ - e, b - e)
        cm = pk.value("sheet.centering_marks")
        self.center_inside, self.center_min_w = float(cm["inside_frame"]), float(cm["min_width"])
        self.zone_range = [float(x) for x in pk.value("sheet.zones")["zone_length"]]
        # 线宽：优先组里第一个满足"2:1、在系列里、粗线不小于对中符号最小线宽"的组
        series = [float(x) for x in pk.value("lines.weights.series")]
        ratio = float(pk.value("lines.weights.ratio"))
        groups = pk.value("lines.groups")
        def _pairs(v):  # 只取"[[粗, 细], ...]"形式的组；先 preferred，再按包里实际有的其他组键（不写死标准名）
            return [tuple(map(float, g)) for g in v if isinstance(g, (list, tuple)) and len(g) == 2]
        cands = _pairs(groups.get("preferred", []))
        for k, v in groups.items():
            if k != "preferred" and isinstance(v, (list, tuple)):
                cands += _pairs(v)
        ok = [g for g in cands if g[0] in series and g[1] in series and abs(g[0] / g[1] - ratio) <= ratio * pk.tol("lineweight_ratio")
              and g[0] >= self.center_min_w - 1e-9]
        if not ok:
            raise InputError(f"规则包 {pk.id} 的 lines.groups 里没有满足粗细比 {ratio}、且粗线 ≥ {self.center_min_w} 的线宽组",
                             "检查 lines.groups / lines.weights.series / sheet.centering_marks")
        self.thick, self.thin = ok[0]
        el = pk.value("lines.element_lengths")
        self.elem = {k: float(v) * self.thick for k, v in el.items()}  # 线素长度 = 系数 × 粗线宽 d
        # 字
        self.h_series = sorted(float(x) for x in pk.value("text.heights"))
        self.h_cjk_min = float(pk.value("text.cjk_min_height"))
        hb = pk.value("text.heights_by_sheet")
        self.h_dim = float(hb["latin"][sheet])
        self.h_cjk = float(hb["cjk"][sheet])
        self.h_label = self.step(self.h_dim, +1)      # 视图名、剖切字母：比尺寸数字大一号
        self.h_body = self.h_cjk                      # 格子外的正文汉字（技术要求、注释、引出说明）不小于表3 汉字值
        self.h_title = self.step(self.h_body, +1)     # "技术要求"等标题比正文大一号
        self.h_small = self.step(self.h_dim, -1)      # 分区编号、表格里的纯数字
        self.cjk_wf = float(pk.value("text.cjk_width_factor"))
        sp = pk.value("text.spacing")
        self.line_gap_cjk = float(sp["cjk"]["line"])
        self.cjk_patterns = pk.value("text.cjk_font")["font_patterns"]
        self.latin_patterns = pk.value("text.latin_font")["font_patterns"]
        # 尺寸
        ar = pk.value("dimension.arrow")
        self.arrow = float(ar["min_length_factor"]) * self.thick
        self.arrow_halfw = float(ar.get("width_factor", 1)) * self.thick / 2  # 箭头宽 = d（粗线宽）
        self.ext_beyond = float(pk.value("dimension.extension_line")["beyond"])
        self.ext_start_gap = float(pk.value("dimension.extension_line").get("start_gap", 0.0))  # 界线起点离轮廓的间隙
        at = pk.value("dimension.angle_text")
        self.angle_rot = float(at["text_rotation"])
        self.angle_vars = dict(at.get("dim_vars") or {})
        sl = pk.value("sections.labels")
        self.cut_len = float(min(sl["cut_mark_length"]))
        hm = pk.value("hatch.metal")
        self.hatch_angle = float(hm["angle"])
        # 剖面符号：材料类别 → (DXF 图案名, 图案自带角度)；unknown（材料未定）用通用剖面线（与金属同为 45° 细实线）
        def pat(rule):
            d = pk.value(rule).get("dxf_patterns") or {}
            k = next(iter(d))
            return str(k), float(d[k])
        self.hatch_patterns = {"metal": pat("hatch.metal"), "nonmetal": pat("hatch.nonmetal")}
        self.hatch_patterns["unknown"] = self.hatch_patterns["metal"]
        hmat = pk.value("hatch.material")
        self.xdata_app, self.xdata_key = str(hmat["xdata_appid"]), str(hmat["xdata_key"])
        lab = pk.value("title_block.label_text") if "title_block.label_text" in pk else {}
        self.cell_wf_min = float(lab.get("width_factor_min", CONVENTION["cjk_min_width_factor"]))
        # 标题栏、明细栏
        tb = pk.value("title_block.size")
        self.tb_w, self.tb_h, self.tb_row = float(tb["width"]), float(tb["height"]), float(tb["row_height"])
        self.tb_rows = int(tb["rows"])
        self.tb_layout = pk.value("title_block.zone_layout")
        self.tb_fields = pk.value("title_block.fields")
        self.bom = pk.value("bom.layout")
        # 比例
        sc = pk.value("scale.series")
        self.scales_first, self.scales_second = self._scales(sc)
        # 图层
        self.layer_rows = {}
        table = pk.value("layers.table")
        for role, aliases in ROLE_ALIASES.items():
            row = None
            if aliases is None:
                row = next((r for r in table if r.get("weight") is None), None)
            else:
                for a in aliases:
                    row = next((r for r in table if r["name"] == a or a in (r.get("aliases") or [])), None)
                    if row:
                        break
            if row is None:
                raise InputError(f"规则包 {pk.id} 的 layers.table 里找不到「{role}」用途的图层（按名称/别名 {aliases} 找）",
                                 "在 layers.table 里补上该行或别名")
            self.layer_rows[role] = row

    def step(self, h, k):
        s = self.h_series
        i = min(range(len(s)), key=lambda j: abs(s[j] - h))
        return s[max(0, min(len(s) - 1, i + k))]

    def snap(self, h, cjk=False):
        """字高取系列值（最近的，一样近取大的）；含汉字时不小于汉字最小字高。"""
        h = float(h)
        best = min(self.h_series, key=lambda s: (abs(s - h), -s))
        if cjk:
            best = max(best, min(s for s in self.h_series if s >= self.h_cjk_min - 1e-9))
        return best

    @staticmethod
    def _scales(v):
        first, second = [], []
        for k in range(0, 3):
            for n in v["enlarge"]["first"]:
                first.append(float(n) * 10 ** k)
            for n in v["enlarge"].get("second", []):
                second.append(float(n) * 10 ** k)
            for n in v["reduce"]["first"]:
                first.append(1 / (float(n) * 10 ** k))
            for n in v["reduce"].get("second", []):
                second.append(1 / (float(n) * 10 ** k))
        first = sorted(set(round(x, 9) for x in first), reverse=True)
        second = sorted(set(round(x, 9) for x in second if round(x, 9) not in first), reverse=True)
        return first, second

    def layer_name(self, role):
        row = self.layer_rows[role]
        name = PENDING_LAYER_NAME if role == "pending" else str(row["name"]).split("、")[0]
        return f"{row['id']} {name}"


def scale_text(s: float) -> str:
    return f"{s:g}:1" if s >= 1 else f"1:{1 / s:g}"


def pick_scale(size_mm: float, room_mm: float, standard="gb-drawing", second=False) -> float:
    """在规则包的比例系列（默认只用第一系列）里挑最大的、能把 size_mm 放进 room_mm 的比例。"""
    sp = Spec(standard)
    cands = sorted(sp.scales_first + (sp.scales_second if second else []), reverse=True)
    for s in cands:
        if s <= 50 and size_mm * s <= room_mm:
            return s
    return cands[-1]


# ---------------------------------------------------------------- 几何小工具
_FONTS_SCANNED = []


def _register_user_fonts():
    """把 ~/.ai-design-studio/fonts（setup_env.py 下载 osifont 的位置）加进 ezdxf 字体库，只扫一次。"""
    if _FONTS_SCANNED:
        return
    _FONTS_SCANNED.append(True)
    from ezdxf.fonts import fonts
    d = Path(CONVENTION["user_font_dir"]).expanduser()
    if d.is_dir():
        fonts.font_manager.scan_folder(d)


def _render_fonts(doc):
    """只改内存里的文档：DXF 样式字体本机没有时，换成渲染备选链里第一个有的（文件里的字体名不动）。"""
    from ezdxf.fonts import fonts
    _register_user_fonts()
    latin_names = {f.lower() for f in CONVENTION["fonts"]["latin"]}
    cjk_names = {f.lower() for f in CONVENTION["fonts"]["cjk"]}
    for st in doc.styles:
        f = st.dxf.get("font", "") or ""
        if f.lower() in latin_names and not fonts.font_manager.has_font(f):
            for alt in CONVENTION["latin_render_chain"]:
                if fonts.font_manager.has_font(alt):
                    st.dxf.font = alt
                    break
        elif f.lower() in cjk_names and not fonts.font_manager.has_font(f):
            for alt in CONVENTION["cjk_render_chain"]:
                if fonts.font_manager.has_font(alt):
                    st.dxf.font = alt
                    break


def _unit(v):
    ln = math.sqrt(sum(c * c for c in v))
    return tuple(c / ln for c in v)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _basis(eye, up):
    e = _unit(eye)
    u = _unit(tuple(x - _dot(up, e) * c for x, c in zip(up, e)))
    return e, _cross(u, e), u  # 视线（朝观察者）、图上 x、图上 y


def _resolve(direction):
    return VIEWS[direction] if isinstance(direction, str) else direction


def _edge_pts(e, n=40):
    t = e.geom_type.name if hasattr(e.geom_type, "name") else str(e.geom_type)
    if t == "LINE":
        return [e.position_at(0), e.position_at(1)]
    k = max(6, min(n, int(e.length * 6) + 6))
    return [e.position_at(i / k) for i in range(k + 1)]


def _compound(shapes):
    from build123d import Compound
    shapes = list(shapes)
    return shapes[0] if len(shapes) == 1 else Compound(children=shapes)


def _hlr(shape, eye, up, hidden=False):
    """隐藏线消除投影。返回 (可见边, 隐藏边)，边已经是视图二维坐标（x = up×eye，y = up）。光滑过渡线（圆角切线）不画。"""
    from OCP.BRepLib import BRepLib
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    from OCP.TopAbs import TopAbs_ShapeEnum
    from OCP.TopExp import TopExp_Explorer
    from build123d import Edge
    from build123d.topology.shape_core import downcast
    e = _unit(eye)
    algo = HLRBRep_Algo()
    algo.Add(shape.wrapped)
    ax = gp_Ax2()
    ax.SetAxis(gp_Ax1(gp_Pnt(*[c * 1000 for c in e]), gp_Dir(*e)))
    ax.SetYDirection(gp_Dir(*_basis(eye, up)[2]))
    algo.Projector(HLRAlgo_Projector(ax))
    algo.Update()
    algo.Hide()
    h = HLRBRep_HLRToShape(algo)
    groups = [(h.VCompound(), 0), (h.OutLineVCompound(), 0)]
    if hidden:
        groups += [(h.HCompound(), 1), (h.OutLineHCompound(), 1)]
    vis, hid = [], []
    for comp, k in groups:
        if comp.IsNull():
            continue
        ex = TopExp_Explorer(comp, TopAbs_ShapeEnum.TopAbs_EDGE)
        while ex.More():
            ed = downcast(ex.Current())
            BRepLib.BuildCurves3d_s(ed, 1e-5)
            (vis if k == 0 else hid).append(Edge(ed))
            ex.Next()
    return vis, hid


def _project(shape, eye, up, scale, hidden=False, edge_filter=None):
    """可见性可靠的投影：用 OCC 隐藏线算法拿到三维的棱边、轮廓线、光滑过渡线（已在可见性变化处切开），
    再对每段边沿视线朝观察者发射线复核——射线碰到实体就是被挡住了（2026-12-12 实测 HLR 把某斜孔零件的孔身轮廓误判为可见）。
    返回 {"visible": [三维点列], "smooth": [...], "hidden": [...]}；零长边、退化面产生的点不输出。"""
    from OCP.BRepLib import BRepLib
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Lin, gp_Pnt
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    from OCP.HLRBRep import HLRBRep_TypeOfResultingEdge as RT
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.TopAbs import TopAbs_ShapeEnum
    from OCP.TopExp import TopExp_Explorer
    from build123d import Edge
    from build123d.topology.shape_core import downcast
    e = _unit(eye)
    BRepLib.EncodeRegularity_s(shape.wrapped, CONVENTION["smooth_angle"])  # 相切连接的棱边标成光滑，按过渡线画
    algo = HLRBRep_Algo()
    algo.Add(shape.wrapped)
    ax = gp_Ax2()
    ax.SetAxis(gp_Ax1(gp_Pnt(*[c * 1000 for c in e]), gp_Dir(*e)))
    ax.SetYDirection(gp_Dir(*_basis(eye, up)[2]))
    algo.Projector(HLRAlgo_Projector(ax))
    algo.Update()
    algo.Hide()
    h = HLRBRep_HLRToShape(algo)
    it = IntCurvesFace_ShapeIntersector()
    it.Load(shape.wrapped, 1e-7)
    eps = CONVENTION["vis_eps"]

    def blocked(q):
        it.Perform(gp_Lin(gp_Pnt(q.X, q.Y, q.Z), gp_Dir(*e)), eps, 1e6)
        return it.NbPnt() > 0

    out = {"visible": [], "smooth": [], "hidden": []}
    for typ, kind in ((RT.HLRBRep_Sharp, "edge"), (RT.HLRBRep_OutLine, "edge"), (RT.HLRBRep_Rg1Line, "smooth")):
        for vis_flag in (True, False):
            comp = h.CompoundOfEdges(typ, vis_flag, True)
            if comp.IsNull():
                continue
            ex = TopExp_Explorer(comp, TopAbs_ShapeEnum.TopAbs_EDGE)
            while ex.More():
                ed = downcast(ex.Current())
                ex.Next()
                BRepLib.BuildCurves3d_s(ed, 1e-5)
                E = Edge(ed)
                L = E.length
                if L * scale < CONVENTION["min_run"]:
                    continue  # 零长边、退化面（会画成孤立黑点）
                if edge_filter is not None and not edge_filter(E):
                    continue
                is_line = (E.geom_type.name if hasattr(E.geom_type, "name") else str(E.geom_type)) == "LINE"
                probe = [blocked(E.position_at(t)) for t in (0.25, 0.5, 0.75)]
                if all(p == probe[0] for p in probe):  # 三个探点一致：整段同一可见性
                    n = 1 if is_line else max(2, min(80, int(L * scale / 0.5) + 2))
                    ts = [i / n for i in range(n + 1)]
                    runs = [(probe[0], ts)]
                else:  # 不一致：细分逐段复核，按可见性切开
                    n = max(8, min(200, int(L * scale / 0.3) + 2))
                    flags = [blocked(E.position_at((i + 0.5) / n)) for i in range(n)]
                    for i in range(1, n - 1):  # 孤立的一点翻转（射线擦边）按邻居算
                        if flags[i - 1] == flags[i + 1] != flags[i]:
                            flags[i] = flags[i - 1]
                    runs, k = [], 0
                    while k < n:
                        j = k
                        while j + 1 < n and flags[j + 1] == flags[k]:
                            j += 1
                        runs.append((flags[k], [i / n for i in range(k, j + 2)]))
                        k = j + 1
                for hid, ts in runs:
                    pts = [E.position_at(t) for t in ts]
                    pts = [(q.X, q.Y, q.Z) for q in pts]
                    if hid:
                        if hidden and kind == "edge":
                            out["hidden"].append(pts)
                    else:
                        out["smooth" if kind == "smooth" else "visible"].append(pts)
    return out


def _poly_area(pts):
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))


def _inside_loops(x, y, loops):
    """点在由若干闭合环组成的区域里（奇偶规则，内环是洞）。"""
    return sum(_pt_in_poly(x, y, lp) for lp in loops) % 2 == 1


def _clip_polyline_poly(pts, loops, keep_inside=True):
    """折线按区域（若干闭合环，奇偶规则）裁剪：逐段求与边界的交点，按中点在里/外取舍。返回若干段折线。"""
    edges = [(lp[i], lp[(i + 1) % len(lp)]) for lp in loops for i in range(len(lp))]
    runs, cur = [], []
    for p, q in zip(pts, pts[1:]):
        dx, dy = q[0] - p[0], q[1] - p[1]
        ts = [0.0, 1.0]
        for a, b in edges:
            ex, ey = b[0] - a[0], b[1] - a[1]
            den = dx * ey - dy * ex
            if abs(den) < 1e-15:
                continue
            t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / den
            u = ((a[0] - p[0]) * dy - (a[1] - p[1]) * dx) / den
            if 0 < t < 1 and 0 <= u <= 1:
                ts.append(t)
        ts.sort()
        for ta, tb in zip(ts, ts[1:]):
            if tb - ta < 1e-12:
                continue
            tm = (ta + tb) / 2
            ok = _inside_loops(p[0] + dx * tm, p[1] + dy * tm, loops) == keep_inside
            a_pt, b_pt = (p[0] + dx * ta, p[1] + dy * ta), (p[0] + dx * tb, p[1] + dy * tb)
            if ok:
                if not cur or math.dist(cur[-1], a_pt) > 1e-9:
                    if cur:
                        runs.append(cur)
                    cur = [a_pt]
                cur.append(b_pt)
            elif cur:
                runs.append(cur)
                cur = []
    if cur:
        runs.append(cur)
    return [r for r in runs if len(r) >= 2]


def _wave_poly(cx, cy, r):
    """局部放大图的波浪边界：半径在 r-2a ~ r 之间起伏的闭合曲线（a、波长按约定，图上毫米）。"""
    a = min(CONVENTION["wave_amp"], r * 0.05)
    n = max(6, round(2 * math.pi * r / CONVENTION["wave_len"]))
    k = max(120, n * 16)
    return [(cx + (r - a + a * math.sin(n * 2 * math.pi * i / k)) * math.cos(2 * math.pi * i / k),
             cy + (r - a + a * math.sin(n * 2 * math.pi * i / k)) * math.sin(2 * math.pi * i / k)) for i in range(k)]


def _intersect_loops(face_loops, clip):
    """剖面区域（一个面的外环 + 内环）与裁剪区（闭合多边形）求交，返回交出的各个面的环列表。用 OCC 平面布尔运算，凹多边形也对。"""
    from build123d import Face, Vector, Wire

    def wire(lp):
        return Wire.make_polygon([Vector(x, y, 0) for x, y in lp], close=True)
    loops = sorted(face_loops, key=lambda lp: -abs(_poly_area(lp)))
    try:
        fa = Face(wire(loops[0]), [wire(lp) for lp in loops[1:]])
        res = fa & Face(wire(clip))
    except (ValueError, RuntimeError):  # 退化的环（面积为 0、自交）做不了布尔运算：这一块不填
        return []
    out = []
    for f in res.faces():
        lps = []
        for w in [f.outer_wire()] + list(f.inner_wires()):
            pts = [(ed.position_at(0).X, ed.position_at(0).Y) for ed in w.order_edges()]
            if len(pts) >= 3:
                lps.append(pts)
        if lps:
            out.append(lps)
    return out


def num(v, dec=None) -> str:
    """数值按全图统一的小数位规则写成文字：保留 CONVENTION['decimals'] 位，末尾的 0 不写（与尺寸 dimzin=8 一致）。"""
    return _fmt(float(v), CONVENTION["decimals"] if dec is None else dec)


def cut_keep(shape, origin, eye):
    """沿过 origin、法线为 eye 的平面剖开，去掉靠观察者一侧（eye 一侧），保留后面的部分。"""
    from build123d import Box, Plane, Pos
    big = 4000
    pl = Plane(origin=origin, z_dir=tuple(-c for c in _unit(eye)))
    return shape & (pl.location * (Pos(0, 0, big / 2) * Box(big, big, big)))


def _clip_polyline_circle(pts, clip):
    """折线裁到圆内（逐段求与圆的交点，精确）：返回圆内的若干段折线。"""
    cx, cy, r = clip
    runs, cur = [], []
    for p, q in zip(pts, pts[1:]):
        dx, dy = q[0] - p[0], q[1] - p[1]
        fx, fy = p[0] - cx, p[1] - cy
        a = dx * dx + dy * dy
        if a < 1e-18:
            continue
        b = 2 * (fx * dx + fy * dy)
        c = fx * fx + fy * fy - r * r
        disc = b * b - 4 * a * c
        if disc <= 0:
            t0, t1 = 1.0, 0.0
        else:
            sq = math.sqrt(disc)
            t0, t1 = max(0.0, (-b - sq) / (2 * a)), min(1.0, (-b + sq) / (2 * a))
        if t0 >= t1:  # 这一段整段在圆外
            if cur:
                runs.append(cur)
                cur = []
            continue
        a_pt = (p[0] + dx * t0, p[1] + dy * t0)
        b_pt = (p[0] + dx * t1, p[1] + dy * t1)
        if not cur or math.dist(cur[-1], a_pt) > 1e-9:
            if cur:
                runs.append(cur)
            cur = [a_pt]
        cur.append(b_pt)
        if t1 < 1.0:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return [r_ for r_ in runs if len(r_) >= 2]


def _clip_circle(poly, clip, n=96):
    """多边形裁到圆内（Sutherland–Hodgman，圆用正 n 边形近似；被裁多边形可以是凹的）。"""
    cx, cy, r = clip
    win = [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    out = list(poly)
    for k in range(n):
        a, b = win[k], win[(k + 1) % n]

        def inside(p, a=a, b=b):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0

        def inter(p, q, a=a, b=b):
            x1, y1, x2, y2 = p[0], p[1], q[0], q[1]
            x3, y3, x4, y4 = a[0], a[1], b[0], b[1]
            den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den if den else 0
            return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
        src, out = out, []
        for i, p in enumerate(src):
            q = src[i - 1]
            if inside(p):
                if not inside(q):
                    out.append(inter(q, p))
                out.append(p)
            elif inside(q):
                out.append(inter(q, p))
        if not out:
            break
    return out


def _arrow(tip, frm, size, halfw=None):
    L = math.hypot(tip[0] - frm[0], tip[1] - frm[1]) or 1
    ux, uy = (tip[0] - frm[0]) / L, (tip[1] - frm[1]) / L
    bx, by = tip[0] - ux * size, tip[1] - uy * size
    w = size / 12 if halfw is None else halfw  # 半宽：箭头宽 = d（粗线宽），与尺寸箭头块一致
    return [tip, (bx - uy * w, by + ux * w), (bx + uy * w, by - ux * w), (bx + uy * w, by - ux * w)]


def _fmt(v, dec=2):
    return f"{v:.{dec}f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- 视图
class View:
    def __init__(self, page, eye, up, origin, scale, name=""):
        self.pg, self.s, self.o, self.name = page, scale, origin, name
        self.eye, self.xd, self.yd = _basis(eye, up)
        self.up = up
        self.box = None  # 图上范围 [x0, y0, x1, y1]
        self.label = None
        self.label_at = None
        self.no_label = False
        self.scale_txt = ""
        self.segs2d = []  # 本视图画出的轮廓线段（中心线按它自动截齐）

    @property
    def sp(self) -> Spec:
        return self.pg.dw.spec

    def P(self, p):
        """三维点 → 图纸坐标。"""
        return (self.o[0] + _dot(p, self.xd) * self.s, self.o[1] + _dot(p, self.yd) * self.s)

    def _grow(self, pts):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        b = [min(xs), min(ys), max(xs), max(ys)]
        self.box = b if self.box is None else [min(self.box[0], b[0]), min(self.box[1], b[1]), max(self.box[2], b[2]), max(self.box[3], b[3])]

    def _draw_runs(self, runs3d, role, clip=None):
        """画三维点列（投影到本视图）。clip：闭合多边形（局部放大的波浪边界），只画区域内的部分。
        图上短于 CONVENTION['min_run'] 的段不画（避免孤立黑点）。"""
        m, lay = self.pg.msp, self.pg.L(role)
        for r3 in runs3d:
            pts = [self.P(q) for q in r3]
            runs = _clip_polyline_poly(pts, [clip]) if clip else [pts]
            for run in runs:
                if len(run) < 2 or sum(math.dist(a, b) for a, b in zip(run, run[1:])) < CONVENTION["min_run"]:
                    continue
                if len(run) > 2:
                    m.add_lwpolyline(run, dxfattribs={"layer": lay})
                else:
                    m.add_line(run[0], run[1], dxfattribs={"layer": lay})
                self.segs2d += list(zip(run, run[1:]))
                self._grow(run)

    def _draw_projection(self, proj, layer="thick", clip=None):
        self._draw_runs(proj["visible"], layer, clip)
        self._draw_runs(proj["smooth"], "thin", clip)    # 过渡线：细实线（GB/T 4457.4 表1）
        self._draw_runs(proj["hidden"], "hidden", clip)

    def _section_loops(self, shape, origin, eye):
        """剖切面上的面（剖面区域）→ 每个面的环（图纸坐标），外环在前。"""
        e = _unit(eye)
        faces = []
        for f in shape.faces():
            if f.area < 1e-9:
                continue  # 退化面
            c = f.center()
            nrm = f.normal_at(c)
            if abs(_dot((c.X - origin[0], c.Y - origin[1], c.Z - origin[2]), e)) > 1e-4 or abs(abs(_dot((nrm.X, nrm.Y, nrm.Z), e)) - 1) > 1e-4:
                continue
            loops = []
            for w in f.wires():
                pts = []
                for ed in w.order_edges() if hasattr(w, "order_edges") else w.edges():
                    if ed.length < 1e-9:
                        continue
                    pp = [self.P((q.X, q.Y, q.Z)) for q in _edge_pts(ed, 60)]
                    if pts and math.dist(pts[-1], pp[-1]) < math.dist(pts[-1], pp[0]):
                        pp.reverse()
                    pts += pp
                if len(pts) >= 3 and abs(_poly_area(pts)) > 1e-6:
                    loops.append(pts)
            if loops:
                faces.append(sorted(loops, key=lambda lp: -abs(_poly_area(lp))))
        return faces

    def _hatch(self, face_loops, style, material):
        """一个剖面区域填剖面符号：图案按材料类别取规则包（金属/未定 45° 细实线，非金属交叉网格），
        HATCH 写 XDATA（应用名、material=类别）供合规检查核对。"""
        sp = self.sp
        h = self.pg.msp.add_hatch(color=256, dxfattribs={"layer": self.pg.L("hatch")})
        for lp in face_loops:
            h.paths.add_polyline_path(lp, is_closed=True)
            self.pg.hatch_polys.append(lp)
        ang, spacing = style
        name, base = sp.hatch_patterns.get(material, sp.hatch_patterns["unknown"])
        h.set_pattern_fill(name, color=256, angle=ang - base, scale=spacing / 3.175)  # ANSI31/37 原始间距 3.175
        h.set_xdata(sp.xdata_app, [(1000, f"{sp.xdata_key}={material}")])
        return h

    def _hatch_faces(self, shape, origin, eye, style, clip=None, material=None):
        """剖面（落在剖切面上的面）填剖面线；style=(角度, 图上间距)；clip=闭合多边形时只填区域内（OCC 平面布尔求交）。"""
        material = material or self.pg.dw.default_material
        faces = self._section_loops(shape, origin, eye)
        n = 0
        for fl in faces:
            parts = _intersect_loops(fl, clip) if clip else [fl]
            for p in parts:
                self._hatch(p, style, material)
                n += 1
        self.section_faces = getattr(self, "section_faces", []) + faces
        return n

    # ----- 标注 -----
    def _ov(self, extra=None):
        # 标注量的是图纸长度，乘 dimlfac 换回实物尺寸；比例不是 1:1 时不设会全部标错（2026-12-11 实测）
        return {**self.pg.dimvars(), "dimlfac": 1 / self.s, **(extra or {})}

    def dim(self, p1, p2, offset=8.0, direction="auto", text="<>", expect=None, tol=0.005, src=None, name=None, text_at=None):
        """线性尺寸。p1、p2 是三维点；direction：h 水平 / v 竖直 / aligned 沿两点连线 / auto 按两点在图上的主方向。
        offset：尺寸线离 p1–p2 连线的图上距离（正数：水平尺寸往上、竖直尺寸往右、对齐尺寸往左手边）。
        expect：你认为它应该是多少（测量仪量到的值或设计参数）；src：这个期望值从哪来（写进出图证据）。
        text_at=(dx, dy)：尺寸数字挪到尺寸线中点 + (dx, dy)（图上毫米）处、水平书写并画引线——薄壁、小尺寸数字放不下时用。
        tol：数字 = 反查 expect 的容差（旧用法）；其他写法 = 尺寸公差注法（GB/T 4458.5）：("+0.02", "-0.01") 上下偏差叠写（小一号字）、
        ("±", 0.05) 对称偏差、"H7" / "H7/g6" 公差带与配合代号。需求没给公差就不要传。"""
        text, tov, tform, ntol = self.pg.tol_split(tol, text)
        extra = {"dimtoh": 1, "dimtih": 1} if text_at else {}
        extra.update(tov)
        tol = ntol
        a, b = self.P(p1), self.P(p2)
        dx, dy = b[0] - a[0], b[1] - a[1]
        if direction == "auto":
            direction = "h" if abs(dx) >= abs(dy) else "v"
        m = self.pg.msp
        lay = {"layer": self.pg.L("dim")}
        if direction == "aligned":
            L = math.hypot(dx, dy)
            nx, ny = -dy / L, dx / L
            real = L / self.s
            d = m.add_aligned_dim(p1=a, p2=b, distance=offset, text=text, dimstyle="EZDXF", override=self._ov(extra), dxfattribs=lay)
            mid = ((a[0] + b[0]) / 2 + nx * offset, (a[1] + b[1]) / 2 + ny * offset)
            self._grow([a, b, (a[0] + nx * offset, a[1] + ny * offset)])
        else:
            ang = 0 if direction == "h" else 90
            real = abs(dx if direction == "h" else dy) / self.s
            if direction == "h":
                base = ((a[0] + b[0]) / 2, max(a[1], b[1]) + offset if offset >= 0 else min(a[1], b[1]) + offset)
            else:
                base = (max(a[0], b[0]) + offset if offset >= 0 else min(a[0], b[0]) + offset, (a[1] + b[1]) / 2)
            d = m.add_linear_dim(base=base, p1=a, p2=b, angle=ang, text=text, dimstyle="EZDXF", override=self._ov(extra), dxfattribs=lay)
            mid = ((a[0] + b[0]) / 2, base[1]) if direction == "h" else (base[0], (a[1] + b[1]) / 2)
            th = self.sp.h_dim + CONVENTION["dimgap"] + 0.5  # 尺寸数字在尺寸线上方（竖直尺寸在左方），视图范围要包住它
            self._grow([a, b, base, (base[0], base[1] + th) if direction == "h" else (base[0] - th, base[1])])
        if text_at:
            loc = (mid[0] + text_at[0], mid[1] + text_at[1])
            d.set_location(loc, leader=True)
            self._grow([loc])
        d.render()
        self.pg.fix_square(d)
        self.pg.record_dim(d, text, real, expect, tol, self.name, "线性" if direction != "aligned" else "对齐", src, name, tform=tform)
        return real

    def angle(self, vertex, p1, p2, radius=10.0, text="<>", expect=None, tol=0.05, src=None, name=None, text_at=None):
        """角度尺寸：顶点和两条边上的点都给三维点；radius 是尺寸弧在图上的半径。数字按规则包写成水平。
        注意：只有两条边都平行于视图平面时，图上量到的才是真实角度（斜孔要用真角剖视）。
        text_at=(dx, dy)：角度小、数字挤在尺寸界线上时，把数字挪到尺寸弧中点 + (dx, dy) 处并画引线（GB/T 4458.4 允许引出标注）。"""
        c, a, b = self.P(vertex), self.P(p1), self.P(p2)
        a1 = math.atan2(a[1] - c[1], a[0] - c[0])
        a2 = math.atan2(b[1] - c[1], b[0] - c[0])
        real = abs(math.degrees((a2 - a1 + math.pi) % (2 * math.pi) - math.pi))
        if math.sin(a2 - a1) < 0:  # ezdxf 从 p1 逆时针量到 p2：顺序反了会标成 360° 减去该角（2026-12-11 实测 345°）
            a, b, a1, a2 = b, a, a2, a1
        mid = a1 + ((a2 - a1) % (2 * math.pi)) / 2
        base = (c[0] + radius * math.cos(mid), c[1] + radius * math.sin(mid))
        d = self.pg.msp.add_angular_dim_3p(base=base, center=c, p1=a, p2=b, text=text, dimstyle="EZDXF",
                                           override=self._ov(self.sp.angle_vars), dxfattribs={"layer": self.pg.L("dim")})
        if text_at:
            loc = (base[0] + text_at[0], base[1] + text_at[1])
            d.set_location(loc, leader=True)
            self._grow([loc])
        d.render()
        self.pg.level_angle_text(d, mid, shift=not text_at)
        self._grow([c, base])
        self.pg.record_dim(d, text, real, expect, tol, self.name, "角度", src, name, angle=True)
        return real

    def radius(self, center, r, angle_deg=45, text="<>", expect=None, dia=False, src=None, name=None, tol=0.005, text_at=None):
        """半径 / 直径（dia=True）。center 三维点，r 实物半径；圆所在平面要平行于视图。
        text_at=(dx, dy)：数字放到圆上标注点 + (dx, dy) 处并画引线（小圆弧、数字会落进剖面区时用）。"""
        text, tov, tform, tol = self.pg.tol_split(tol, text)
        c = self.P(center)
        if "<>" in text:  # ezdxf 会自动加 R / Ø 前缀，文字里再写一遍会显示成 RR10、ØØ8
            text = re.sub(r"^(%%[cC]|Ø|⌀)", "", text) if dia else re.sub(r"^R", "", text)
        kw = dict(center=c, radius=r * self.s, angle=angle_deg, text=text, dimstyle="EZ_RADIUS", override=self._ov(tov),
                  dxfattribs={"layer": self.pg.L("dim")})
        if text_at:
            kw["override"] = self._ov({"dimtoh": 1, "dimtih": 1, **tov})
        d = (self.pg.msp.add_diameter_dim if dia else self.pg.msp.add_radius_dim)(**kw)
        if text_at:
            on = (c[0] + r * self.s * math.cos(math.radians(angle_deg)), c[1] + r * self.s * math.sin(math.radians(angle_deg)))
            loc = (on[0] + text_at[0], on[1] + text_at[1])
            d.set_location(loc, leader=True)
            self._grow([loc])
        d.render()
        self.pg.record_dim(d, text, 2 * r if dia else r, expect, tol, self.name, "直径" if dia else "半径", src, name, tform=tform)

    def gdt(self, p, 特征, 公差值, 基准=(), 直径符号=False, dx=18.0, dy=12.0, src="用户需求", basis="assumed", name=None):
        """几何公差框格（GB/T 1182）：从三维点 p 画指引线（带箭头）到框格。特征：直线度、平面度、圆度、圆柱度、平行度、垂直度、倾斜度、
        位置度、同轴度、对称度、圆跳动、全跳动；公差值数字或字符串；基准：("A",) 至多三个；直径符号=True 在公差值前加 Ø。
        框格位置 = p + (dx, dy)（图上 mm；dx<0 时框格在指引线左边）。格高、字高来自规则包 gdt.frame。需求没给不要画。"""
        pg, sp = self.pg, self.sp
        fr = sp.pack.value("gdt.frame")
        name_ = GDT_ALIASES.get(特征, 特征)
        if name_ not in GDT_GLYPHS:
            raise InputError(f"不认识的几何特征「{特征}」", f"可用：{'、'.join(GDT_GLYPHS)}")
        datums = [str(x) for x in 基准]
        if len(datums) > max(fr["datum_cells"]):
            raise InputError(f"基准最多 {max(fr['datum_cells'])} 个，给了 {len(datums)}", "减少基准")
        h = sp.h_dim * float(fr["text_height_factor"])
        hc = sp.h_dim * float(fr["height_factor"])
        val = ("Ø" if 直径符号 else "") + (num(公差值) if isinstance(公差值, (int, float)) else str(公差值))
        pad = CONVENTION["gdt_pad_factor"] * h
        widths = [hc, pg.text_width(val, h) + 2 * pad] + [hc] * len(datums)
        Wf = sum(widths)
        a = self.P(p) if len(p) == 3 else p
        k = (a[0] + dx, a[1] + dy)
        x0, y0 = (k[0] if dx >= 0 else k[0] - Wf), k[1] - hc / 2
        m, thin = pg.msp, pg.L("thin")
        gid = pg.next_id()
        fe = m.add_lwpolyline([(x0, y0), (x0 + Wf, y0), (x0 + Wf, y0 + hc), (x0, y0 + hc)], close=True, dxfattribs={"layer": thin})
        pg.tag(fe, kind="gdt", id=gid)
        xs = [x0]
        for w in widths:
            xs.append(xs[-1] + w)
        for xx in xs[1:-1]:
            pg.tag(m.add_line((xx, y0), (xx, y0 + hc), dxfattribs={"layer": thin}), kind="gdt_div", id=gid)
        gl = GDT_GLYPHS[name_]
        gk, cx, cy = CONVENTION["gdt_glyph_factor"] * h, x0 + hc / 2, y0 + hc / 2
        for pl in gl["lines"]:
            m.add_lwpolyline([(cx + u * gk, cy + v * gk) for u, v in pl], dxfattribs={"layer": thin})
        for u, v, r in gl["circles"]:
            m.add_circle((cx + u * gk, cy + v * gk), r * gk, dxfattribs={"layer": thin})
        cells = [val] + datums
        for i, t in enumerate(cells, 1):
            pg.text(t, (xs[i] + xs[i + 1]) / 2, y0 + hc / 2, h, TA.MIDDLE_CENTER)
        edge = (x0, k[1]) if dx >= 0 else (x0 + Wf, k[1])
        lead = pg.L("leader")
        m.add_line(a, edge, dxfattribs={"layer": lead})
        m.add_solid(_arrow(a, edge, sp.arrow, sp.arrow_halfw), dxfattribs={"layer": lead})
        self._grow([a, (x0, y0), (x0 + Wf, y0 + hc)])
        pg.record_sym("几何公差", self.name, f"{name_} {val} {' '.join(datums)}".strip(), src, basis, name)

    def datum(self, p, 字母, 方向角=270, 实心=True, src="用户需求", basis="assumed", name=None):
        """基准符号：三角形底边贴在要素上（点 p），顶点方向 = 方向角（0 右、90 上、180 左、270 下，默认画在要素下方），
        细实线连到基准方格，方格与几何公差框格等高、字母大写水平书写。实心=True 涂黑三角，False 空白三角。"""
        pg, sp = self.pg, self.sp
        rule = sp.pack.value("gdt.datum")
        if int(方向角) % 90 or not str(字母).isalpha():
            raise InputError("基准符号方向角只能是 0/90/180/270，字母只能是字母", "改参数")
        h = sp.h_dim
        box = h * float(rule["box_height_factor"])
        side = CONVENTION["datum_tri_factor"] * h
        th = side * math.sin(math.radians(60))
        line = CONVENTION["datum_line_factor"] * h
        a = self.P(p) if len(p) == 3 else p
        ux, uy = round(math.cos(math.radians(方向角))), round(math.sin(math.radians(方向角)))
        vx, vy = -uy, ux
        apex = (a[0] + ux * th, a[1] + uy * th)
        b1, b2 = (a[0] + vx * side / 2, a[1] + vy * side / 2), (a[0] - vx * side / 2, a[1] - vy * side / 2)
        thin, m = pg.L("thin"), pg.msp
        gid = pg.next_id()
        if 实心:
            tri = m.add_solid([apex, b1, b2, b2], dxfattribs={"layer": thin})
        else:
            tri = m.add_lwpolyline([apex, b1, b2], close=True, dxfattribs={"layer": thin})
        pg.tag(tri, kind="datum_tri", id=gid, fill="filled" if 实心 else "blank")
        end = (apex[0] + ux * line, apex[1] + uy * line)
        m.add_line(apex, end, dxfattribs={"layer": thin})
        c = (end[0] + ux * box / 2, end[1] + uy * box / 2)
        be = m.add_lwpolyline([(c[0] - box / 2, c[1] - box / 2), (c[0] + box / 2, c[1] - box / 2), (c[0] + box / 2, c[1] + box / 2),
                               (c[0] - box / 2, c[1] + box / 2)], close=True, dxfattribs={"layer": thin})
        pg.tag(be, kind="datum", id=gid)
        pg.text(str(字母).upper(), c[0], c[1], h, TA.MIDDLE_CENTER)
        self._grow([a, (c[0] - box / 2, c[1] - box / 2), (c[0] + box / 2, c[1] + box / 2)])
        pg.record_sym("基准符号", self.name, str(字母).upper(), src, basis, name)

    def roughness(self, p, 数值="Ra 3.2", 去除材料=True, 方向角=0.0, src="用户需求", basis="assumed", name=None):
        """表面结构符号（GB/T 131）：尖点落在三维点 p（要素轮廓线上），H1、H2、线宽按规则包 surface.symbol。
        去除材料 True / False（不去除，V 内加圆）/ None（基本符号）；方向角 -90~90°（符号上侧朝向材料外；其他朝向请用引出线）。需求没给不要画。"""
        if not -90 <= float(方向角) <= 90:
            raise InputError("粗糙度符号方向角要在 -90~90°，数值才能从下方或右方读到", "改方向角，或把符号标在引出线上")
        a = self.P(p) if len(p) == 3 else p
        w, far = self.pg.rough_symbol(a[0], a[1], 数值, 去除材料, float(方向角), self.name, src, basis)
        self._grow([a, far])
        if name:
            self.pg.sym_rec[-1]["name"] = name

    def leader(self, p, text, dx=12.0, dy=8.0, h=None, layer=None, src=None):
        """引出标注：从三维点 p 拉一条折线到文字（倒角、壁厚说明、孔数×孔径等）。文字里的数字请给 src。"""
        a = self.P(p) if len(p) == 3 else p
        k = (a[0] + dx, a[1] + dy)
        pend = layer in ("提示", "pending")
        h = self.pg.body_h(text, h)  # 格子外的说明文字：含汉字时不小于规则包正文汉字字高
        w = self.pg.text_width(text, h)
        end = (k[0] + (w if dx >= 0 else -w), k[1])
        m, lay = self.pg.msp, {"layer": self.pg.L("leader")}
        m.add_line(a, k, dxfattribs=lay)
        m.add_line(k, end, dxfattribs=lay)
        m.add_solid(_arrow(a, k, self.sp.arrow, self.sp.arrow_halfw), dxfattribs=lay)
        self.pg.text(text, min(k[0], end[0]), k[1] + 0.8, h, layer="pending" if pend else "text")
        self._grow([a, k, end, (end[0], k[1] + h + 1)])
        self.pg.record_note("引出", self.name, text, src)

    def balloon(self, p, number, dx=12.0, dy=10.0, src="明细栏序号"):
        """零件序号（装配图）：指引线从零件可见轮廓内的点 p（末端画小圆点）引到水平线，序号写在水平线上方，比尺寸数字大一号。"""
        a = self.P(p) if len(p) == 3 else p
        k = (a[0] + dx, a[1] + dy)
        s = str(number)
        h = self.sp.h_label
        w = self.pg.text_width(s, h) + 2
        end = (k[0] + (w if dx >= 0 else -w), k[1])
        m, lay = self.pg.msp, self.pg.L("leader")
        m.add_line(a, k, dxfattribs={"layer": lay})
        m.add_line(k, end, dxfattribs={"layer": lay})
        r = CONVENTION["balloon_dot"]
        hh = m.add_hatch(color=256, dxfattribs={"layer": lay})
        hh.paths.add_polyline_path([(a[0] + r * math.cos(t * math.pi / 8), a[1] + r * math.sin(t * math.pi / 8)) for t in range(16)],
                                   is_closed=True)
        hh.set_solid_fill(color=256)
        self.pg.text(s, (k[0] + end[0]) / 2, k[1] + 0.8, h, TA.BOTTOM_CENTER)
        self._grow([a, k, end])
        self.pg.record_note("序号", self.name, s, src)

    def centerline(self, p1, p2, ext=None, auto=True):
        """中心线（细点画线）。auto=True：沿 p1→p2 所在直线找本视图轮廓的最外交点，两端各超出轮廓 ext（默认取约定值，
        在 GB 2~5 范围内）；找不到交点时按 p1、p2 再各伸出 ext。"""
        ext = CONVENTION["center_ext"] if ext is None else ext
        a, b = self.P(p1), self.P(p2)
        L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        t0, t1 = 0.0, L
        if auto and self.segs2d:
            ts = []
            reach = 0.5 * L + 15
            for c_, d_ in self.segs2d:
                ex, ey = d_[0] - c_[0], d_[1] - c_[1]
                den = ux * ey - uy * ex
                if abs(den) < 1e-12:
                    continue
                t = ((c_[0] - a[0]) * ey - (c_[1] - a[1]) * ex) / den
                w = ((c_[0] - a[0]) * uy - (c_[1] - a[1]) * ux) / den
                if 0 <= w <= 1 and -reach <= t <= L + reach:
                    ts.append(t)
            if ts:
                t0, t1 = min(ts), max(ts)
        p = (a[0] + ux * (t0 - ext), a[1] + uy * (t0 - ext))
        q = (a[0] + ux * (t1 + ext), a[1] + uy * (t1 + ext))
        self.pg.msp.add_line(p, q, dxfattribs={"layer": self.pg.L("center")})
        self._grow([p, q])  # 视图名放在中心线外端之上，免得被中心线穿过

    def cross(self, p, size_model, ext=None):
        """圆心十字中心线：size_model 是圆的实物半径，线再超出轮廓 ext（图上毫米）。"""
        ext = CONVENTION["center_ext"] if ext is None else ext
        a = self.P(p)
        r = size_model * self.s + ext
        m, lay = self.pg.msp, {"layer": self.pg.L("center")}
        m.add_line((a[0] - r, a[1]), (a[0] + r, a[1]), dxfattribs=lay)
        m.add_line((a[0], a[1] - r), (a[0], a[1] + r), dxfattribs=lay)
        self._grow([(a[0] - r, a[1] - r), (a[0] + r, a[1] + r)])

    def cut_mark(self, p1, p2, letter, toward):
        """剖切符号：p1→p2 是剖切线两端（三维点），toward 是观察方向（三维向量，箭头指向被看的一侧）。
        粗短画长度取规则包下限，字母比尺寸数字大一号、水平书写。"""
        a, b = self.P(p1), self.P(p2)
        t2 = (_dot(toward, self.xd), _dot(toward, self.yd))
        L = math.hypot(*t2) or 1
        t2 = (t2[0] / L, t2[1] / L)
        m = self.pg.msp
        L2 = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
        u = ((b[0] - a[0]) / L2, (b[1] - a[1]) / L2)
        sp = self.sp
        hl = sp.h_label
        for q, sgn in ((a, -1), (b, 1)):
            s0 = (q[0] + u[0] * sgn * 1, q[1] + u[1] * sgn * 1)
            s1 = (q[0] + u[0] * sgn * (1 + sp.cut_len), q[1] + u[1] * sgn * (1 + sp.cut_len))
            m.add_line(s0, s1, dxfattribs={"layer": self.pg.L("thick")})
            tip = (s1[0] + t2[0] * (sp.arrow + 2), s1[1] + t2[1] * (sp.arrow + 2))
            m.add_line(s1, tip, dxfattribs={"layer": self.pg.L("thin")})
            m.add_solid(_arrow(tip, s1, sp.arrow, sp.arrow_halfw), dxfattribs={"layer": self.pg.L("thin")})
            # 字母放在剖切符号外端、远离箭头一侧
            cx = s1[0] + u[0] * sgn * (hl * 0.6 + 1) - t2[0] * (hl * 0.6)
            cy = s1[1] + u[1] * sgn * (hl * 0.6 + 1) - t2[1] * (hl * 0.6)
            self.pg.text(letter, cx, cy, hl, TA.MIDDLE_CENTER)
            self._grow([s1, tip])
        m.add_line(a, b, dxfattribs={"layer": self.pg.L("center")})

    def detail_mark(self, p, r_model, label):
        """在本视图上圈出局部放大的位置（细实线圆 + 罗马数字）。"""
        c = self.P(p)
        r = r_model * self.s
        self.pg.msp.add_circle(c, r, dxfattribs={"layer": self.pg.L("thin")})
        self.pg.text(label, c[0] + r * 0.75 + 1, c[1] + r * 0.75 + 1, self.sp.h_label)


# ---------------------------------------------------------------- 页面
class Page:
    def __init__(self, dw, idx, subtitle):
        self.dw, self.idx, self.subtitle = dw, idx, subtitle
        sp = dw.spec
        doc = ezdxf.new("R2018", setup=True)
        doc.units = units.MM
        doc.header["$INSUNITS"] = units.MM
        doc.header["$MEASUREMENT"] = 1
        doc.header["$LTSCALE"] = 1.0
        doc.header["$LWDISPLAY"] = 1
        e = sp.elem  # 线素长度（规则包 lines.element_lengths × 粗线宽）
        for name, pat in (("CENTER", [e["long_dash"] + 2 * e["gap"], e["long_dash"], -e["gap"], 0.0, -e["gap"]]),
                          ("DASHED", [e["dash"] + e["gap"], e["dash"], -e["gap"]]),
                          ("PHANTOM", [e["long_dash"] + 4 * e["gap"], e["long_dash"], -e["gap"], 0.0, -e["gap"], 0.0, -e["gap"]])):
            if doc.linetypes.has_entry(name):
                doc.linetypes.remove(name)
            doc.linetypes.add(name, pattern=pat, description=f"{name}（线素按规则包 lines.element_lengths）")
        self.st_cjk, self.st_num = "长仿宋", "工程字"
        doc.styles.add(self.st_cjk, font=dw.font_cjk).dxf.width = sp.cjk_wf
        doc.styles.add(self.st_num, font=dw.font_latin)
        for ds in ("EZDXF", "EZ_RADIUS"):
            doc.dimstyles.get(ds).dxf.dimtxsty = self.st_num
        # 尺寸终端：GB/T 4458.4 实心箭头，长 = 规则包 min_length_factor × d，宽 = d（块按长度 1 画，插入时按 dimasz 缩放）
        hw = sp.arrow_halfw / sp.arrow
        blk = doc.blocks.new(CONVENTION["arrow_block"])
        blk.add_solid([(0, 0), (-1, -hw), (-1, hw), (-1, hw)], dxfattribs={"color": 0, "lineweight": -2})
        if not doc.appids.has_entry(sp.xdata_app):
            doc.appids.new(sp.xdata_app)
        self.layers = {}
        for role, row in sp.layer_rows.items():
            name = sp.layer_name(role)
            lw = sp.thick if row.get("weight") == "thick" else sp.thin
            color = row.get("aci")
            if role == "pending":
                color = 1  # 用户选用层：红字表示"待设计确认"（工程约定）
            lt = (row.get("linetypes") or ["CONTINUOUS"])[0]
            if not doc.layers.has_entry(name):
                doc.layers.add(name, color=int(color) if color is not None else 7, lineweight=int(round(lw * 100)), linetype=lt)
            self.layers[role] = name
        self.doc, self.msp = doc, doc.modelspace()
        self.checks = []  # 尺寸记录（与 DIMENSION 一一对应）
        self.notes_rec = []  # 引出、序号、表格、技术要求里的文字记录
        self.views: list[View] = []
        self.scales: list[str] = []
        self.hatch_polys = []
        self.fit_warnings = []
        self.has_bom = 0.0
        self.sym_rec = []       # 公差、几何公差、粗糙度标注记录（进出图证据）
        self._sid = 0
        self.rough_default = None

    # ----- 工具 -----
    def L(self, role):
        role = LEGACY.get(role, role)
        if role not in self.layers:
            raise InputError(f"没有「{role}」这个图层用途", f"可用：{'、'.join(self.layers)}；旧层名：{'、'.join(LEGACY)}")
        return self.layers[role]

    def dimvars(self):
        sp = self.dw.spec
        return {"dimtxt": sp.h_dim, "dimasz": sp.arrow, "dimexo": sp.ext_start_gap, "dimexe": sp.ext_beyond,
                "dimgap": CONVENTION["dimgap"], "dimdec": CONVENTION["decimals"], "dimzin": 8,
                "dimadec": CONVENTION["angle_decimals"], "dimtad": 1, "dimtih": 0, "dimtoh": 0, "dimtxsty": self.st_num,
                "dimclrd": 256, "dimclre": 256, "dimclrt": 256,
                "dimblk": CONVENTION["arrow_block"], "dimblk1": CONVENTION["arrow_block"], "dimblk2": CONVENTION["arrow_block"],
                "dimsah": 0, "dimtsz": 0}

    # ----- 公差 / 几何公差 / 表面结构（数值全部来自规则包） -----
    def tag(self, e, **kv):
        """给实体写 XDATA（应用名同 hatch.material 的 xdata_appid，默认 CADKIT），合规检查靠它识别 kind=gdt|datum|roughness|tolerance。"""
        e.set_xdata(self.dw.spec.xdata_app, [(1000, f"{k}={v}") for k, v in kv.items()])

    def next_id(self):
        self._sid += 1
        return self._sid

    def record_sym(self, kind, view, text, src, basis, name=None):
        self.sym_rec.append({"kind": kind, "view": view, "text": text, "src": src or "用户需求", "basis": basis, "name": name})

    def tol_split(self, tol, text):
        """分析 dim/radius 的 tol 参数。返回 (文字, 标注变量覆盖, 公差形式, 反查容差)。数字 = 旧的反查容差。"""
        if tol is None or isinstance(tol, (int, float)):
            return text, {}, None, (0.005 if tol is None else tol)
        sp = self.dw.spec
        if "<>" not in text:
            raise InputError("带公差的尺寸，text 里要有 <> 占位（如 \"%%c<>\"）", "把 text 写成 \"<>\" 或 \"%%c<>\"")
        if isinstance(tol, str):
            if not re.match(CONVENTION["fit_pattern"], tol):
                raise InputError(f"公差带 / 配合代号「{tol}」格式不对", "写成 H7 或 H7/g6：基本偏差字母 + 公差等级数字")
            return text + tol, {}, "fit", 0.005
        if isinstance(tol, (tuple, list)) and len(tol) == 2:
            if tol[0] == "±":
                return text + "%%p" + num(abs(float(tol[1]))), {}, "symmetric", 0.005
            up, lo = float(tol[0]), float(tol[1])
            dec = max(len(str(t).split(".")[1]) if "." in str(t) else 0 for t in tol)
            rule = sp.pack.value("tolerance.notation")
            h = sp.h_dim
            small = sp.step(h, int(rule["deviation_size_step"]))
            return text, {"dimtol": 1, "dimtp": up, "dimtm": -lo, "dimtfac": small / h, "dimtdec": dec, "dimtolj": 0, "dimtzin": 0,
                                         "dimgap": CONVENTION["dimgap"] + CONVENTION["tol_gap_extra"] * small}, "deviation", 0.005
        raise InputError(f"tol={tol!r} 看不懂", "用 (\"+0.02\", \"-0.01\")、(\"±\", 0.05)、\"H7\" 或 \"H7/g6\"")

    def rough_dims(self, value):
        """粗糙度符号尺寸：h 取最接近尺寸数字字高的表格行，H1、H2、d 按规则包 surface.symbol 查表。"""
        sp = self.dw.spec
        t = sp.pack.value("surface.symbol")
        # 符号线宽 d=h/10 要等于本图细线宽（图上只能有粗细两种线宽，lines.weights.count），所以取 d 最接近细线的行；并列时取字高最接近尺寸数字的
        i = min(range(len(t["h"])), key=lambda k: (abs(float(t["d"][k]) - sp.thin), abs(float(t["h"][k]) - sp.h_dim)))
        h, d, H1, H2 = (float(t[k][i]) for k in ("h", "d", "H1", "H2_min"))
        tw = self.text_width(value, h)
        pad = CONVENTION["rough_pad_factor"] * h
        line = tw + 2 * pad
        ox = H2 / math.tan(math.radians(60))
        return {"h": h, "d": d, "H1": H1, "H2": H2, "tw": tw, "pad": pad, "line": line, "ox": ox, "width": ox + line}

    def rough_symbol(self, ax, ay, value, removal=True, angle=0.0, view="", src=None, basis="assumed"):
        """在 (ax, ay)（符号尖点）画粗糙度符号：短腿 H1、长腿 H2，长腿顶端接横线，数值写在横线上。
        removal：True 去除材料（闭合三角）、False 不去除材料（V 内加圆）、None 基本符号。返回右端到尖点的距离。"""
        sp = self.dw.spec
        g = self.rough_dims(value)
        h, d, H1, H2 = g["h"], g["d"], g["H1"], g["H2"]
        t60 = math.tan(math.radians(60))
        ca, sa = math.cos(math.radians(angle)), math.sin(math.radians(angle))

        def W(x, y):
            return (ax + x * ca - y * sa, ay + x * sa + y * ca)
        rid = self.next_id()
        lay, lw = self.L("thin"), int(round(d * 100))
        m = self.msp

        def ln(a, b, role):
            e = m.add_line(W(*a), W(*b), dxfattribs={"layer": lay, "lineweight": lw})
            self.tag(e, kind="roughness", id=rid, role=role)
            return e
        ln((0, 0), (-H1 / t60, H1), "short")
        ln((0, 0), (g["ox"], H2), "long")
        ln((g["ox"], H2), (g["ox"] + g["line"], H2), "bar")
        if removal is True:
            ln((-H1 / t60, H1), (H1 / t60, H1), "close")
        elif removal is False:
            r = CONVENTION["rough_circle_factor"] * H1 / 2
            c = m.add_circle(W(0, 2 * r), r, dxfattribs={"layer": lay, "lineweight": lw})
            self.tag(c, kind="roughness", id=rid, role="circle")
        tx, ty = g["ox"] + g["pad"], H2 + CONVENTION["rough_text_gap"] + d / 2
        te = self.msp.add_text(value, height=h, dxfattribs={"layer": self.L("text"), "style": self.st_num, "rotation": angle})
        te.set_placement(W(tx, ty))
        self.tag(te, kind="roughness_text", id=rid)
        self.record_sym("表面结构", view, value + {True: "（去除材料）", False: "（不去除材料）", None: ""}[removal], src, basis)
        return g["width"], W(g["ox"] + g["line"], H2 + h + 1)

    def roughness_default(self, value, 其余=(), 去除材料=True, src=None, basis="assumed"):
        """标题栏附近的"其余"统一标注：其余 √Ra 3.2 (√Ra 1.6)……（括号里是图上另外用到的粗糙度，GB/T 131）。frame() 时才画，避开明细栏。"""
        self.rough_default = {"value": value, "others": list(其余), "removal": 去除材料, "src": src, "basis": basis}

    def draw_rough_default(self):
        rd = self.rough_default
        if not rd:
            return
        sp = self.dw.spec
        hb = self.body_h("其余")
        items = [("text", "其余", hb), ("sym", rd["value"], 0)]
        for v in rd["others"]:
            items += [("text", "(", sp.h_dim), ("sym", v, 0), ("text", ")", sp.h_dim)]
        gap = self.rough_dims(rd["value"])["h"]
        widths = [self.text_width(t, h) if k == "text" else self.rough_dims(t)["width"] for k, t, h in items]
        total = sum(widths) + gap * (len(items) - 1)
        x = sp.frame[2] - 2 - total
        y = sp.frame[1] + sp.tb_h + self.has_bom + CONVENTION["rough_default_gap"] * gap
        for (k, t, h), w in zip(items, widths):
            if k == "text":
                self.text(t, x, y, h)
            else:
                self.rough_symbol(x + 0.0, y, t, rd["removal"], 0.0, "其余", rd["src"], rd["basis"])
            x += w + gap

    def level_angle_text(self, d, mid_angle, shift=True):
        """角度数字水平书写：ezdxf 1.4.5 渲染角度标注时不理会 dimtih，这里把尺寸块里的数字实际转成规则包要求的方向，
        并沿角平分线往外挪半个字高，免得水平后压到尺寸弧。"""
        sp = self.dw.spec
        blk = self.doc.blocks.get(d.dimension.dxf.geometry)
        for t in blk.query("MTEXT"):
            t.dxf.discard("text_direction")
            t.dxf.rotation = sp.angle_rot
            if shift:
                ins = t.dxf.insert
                t.dxf.insert = (ins.x + math.cos(mid_angle) * sp.h_dim * 0.5, ins.y + math.sin(mid_angle) * sp.h_dim * 0.5, 0)

    def fix_square(self, d):
        """尺寸数字里的 □：改成和数字同高的细实线方框画在尺寸块里（字体缺字形时 □ 会被替代字体画得又小又灰）。"""
        blk = self.doc.blocks.get(d.dimension.dxf.geometry)
        for t in list(blk.query("MTEXT")):
            if "□" not in t.text:
                continue
            h = float(t.dxf.char_height)
            rest = t.plain_text().replace("□", "")
            w_rest = self.text_width(rest, h, wf_num=1.0)
            side, gap = h, CONVENTION["square_gap"] * h
            W = side + gap + w_rest
            rot = math.radians(t.get_rotation())
            ux, uy, vx, vy = math.cos(rot), math.sin(rot), -math.sin(rot), math.cos(rot)
            att = int(t.dxf.attachment_point)
            fx = {1: 0, 4: 0, 7: 0, 2: 0.5, 5: 0.5, 8: 0.5, 3: 1, 6: 1, 9: 1}[att]
            fy = {1: -h, 2: -h, 3: -h, 4: -h / 2, 5: -h / 2, 6: -h / 2, 7: 0, 8: 0, 9: 0}[att]
            ins = t.dxf.insert
            lx, ly = ins.x - ux * fx * W, ins.y - uy * fx * W
            t.text = t.text.replace("□", "")
            t.dxf.attachment_point = {1: 1, 2: 1, 3: 1, 4: 4, 5: 4, 6: 4, 7: 7, 8: 7, 9: 7}[att]
            t.dxf.insert = (lx + ux * (side + gap), ly + uy * (side + gap), 0)
            bx, by = lx + vx * fy, ly + vy * fy
            pts = [(bx, by), (bx + ux * side, by + uy * side), (bx + ux * side + vx * h, by + uy * side + vy * h), (bx + vx * h, by + vy * h)]
            blk.add_lwpolyline(pts, close=True, dxfattribs={"color": 0, "lineweight": -2})

    def record_dim(self, d, text, real, expect, tol, view, kind, src, name, angle=False, tform=None):
        self.checks.append({"handle": d.dimension.dxf.handle, "text": text, "real": real, "expect": expect, "tol": tol,
                            "view": view, "kind": kind, "src": src, "name": name, "angle": angle, "tform": tform})
        if tform:
            self.tag(d.dimension, kind="tolerance", form=tform)
            self.record_sym("尺寸公差", view, f"{text}（{tform}）", None, "assumed", name)

    def record_note(self, kind, view, text, src):
        self.notes_rec.append({"kind": kind, "view": view, "text": text, "src": src})

    @staticmethod
    def _runs(s):
        """按汉字 / 非汉字拆段：[(文字, 是否汉字), ...]。"""
        runs = []
        for ch in s:
            cn = bool(CJK_RE.match(ch)) or ch in CJK_EXTRA
            if runs and runs[-1][1] == cn:
                runs[-1][0] += ch
            else:
                runs.append([ch, cn])
        return [(t, cn) for t, cn in runs]

    def body_h(self, s, h=None):
        """格子外的说明文字字高：含汉字时不小于规则包正文汉字字高（A3 为 5），纯数字字母不小于尺寸数字字高。"""
        sp = self.dw.spec
        cjk = bool(CJK_RE.search(s))
        base = sp.h_body if cjk else sp.h_dim
        return max(sp.snap(base if h is None else h, cjk), base)

    def text_h(self, s, h=None):
        """字高：没给就用尺寸数字字高；给了就取系列值；含汉字时不小于汉字最小字高。"""
        cjk = bool(CJK_RE.search(s))
        return self.dw.spec.snap(self.dw.spec.h_dim if h is None else h, cjk)

    def _font(self, cn, h, wf=None):
        from ezdxf.fonts import fonts
        if cn:
            return fonts.make_font(self.dw.font_cjk, cap_height=h, width_factor=self.dw.spec.cjk_wf if wf is None else wf)
        return fonts.make_font(self.dw.font_latin_real, cap_height=h, width_factor=1.0 if wf is None else wf)

    def text_width(self, s, h, wf_cjk=None, wf_num=None):
        s = _sym(s)
        sq = s.count("□") * h * (1 + 2 * CONVENTION["square_gap"])
        return sq + sum(self._font(cn, h, wf_cjk if cn else wf_num).text_width(t) for t, cn in self._runs(s.replace("□", "")))

    def text(self, s, x, y, h=None, align=TA.LEFT, layer="text", wf_cjk=None, wf_num=None):
        """写文字。汉字用长仿宋、数字字母用 ISO 工程字体，自动拆段排版；align 支持 LEFT / BOTTOM_CENTER / MIDDLE_CENTER / MIDDLE_LEFT。
        字高取规则包系列值，含汉字时不小于汉字最小字高。"""
        s = _sym(s)
        h = self.text_h(s, h)
        w = self.text_width(s, h, wf_cjk, wf_num)
        if align in (TA.BOTTOM_CENTER, TA.MIDDLE_CENTER):
            x -= w / 2
        if align in (TA.MIDDLE_CENTER, TA.MIDDLE_LEFT):
            y -= h / 2
        lay = self.L(layer)
        g = CONVENTION["square_gap"] * h
        for k, part in enumerate(s.split("□")):
            if k:  # □ 画成与字高相同的方框（细实线，和文字同层）
                self.msp.add_lwpolyline([(x + g, y), (x + g + h, y), (x + g + h, y + h), (x + g, y + h)], close=True,
                                        dxfattribs={"layer": lay})
                x += h + 2 * g
            for t, cn in self._runs(part):
                wf = (wf_cjk if wf_cjk is not None else self.dw.spec.cjk_wf) if cn else (wf_num if wf_num is not None else 1.0)
                self.msp.add_text(t, height=h, dxfattribs={"layer": lay, "style": self.st_cjk if cn else self.st_num, "width": wf}).set_placement((x, y))
                x += self._font(cn, h, wf).text_width(t)
        return h, w

    def fit(self, s, width, h_pref=None, what=""):
        """格子里的文字：先用首选字高，放不下依次缩小字高（汉字不小于最小字高）、压窄宽度因子（汉字不低于约定下限）。
        返回 (字高, 汉字宽度因子, 数字宽度因子)；实在放不下记一条 warning。"""
        sp = self.dw.spec
        s = _sym(s)
        avail = width - 2 * CONVENTION["cell_pad"]
        cjk = bool(CJK_RE.search(s))
        h0 = self.text_h(s, h_pref)
        hs = [h for h in sorted(sp.h_series, reverse=True) if h <= h0 + 1e-9 and (not cjk or h >= sp.h_cjk_min - 1e-9)]
        for h in hs:
            for wfn in (1.0, 0.85, 0.7):
                if self.text_width(s, h, None, wfn) <= avail:
                    return h, None, wfn
        h = hs[-1]
        avail2 = width - 2 * CONVENTION["cell_pad_min"]
        tol = sp.pack.tol("width_factor")
        w0 = self.text_width(s, h, sp.cjk_wf, 0.7)
        latin = self.text_width(s, h, 1e-9, 0.7)  # 非汉字部分宽度
        need = sp.cjk_wf * (avail2 - latin) / max(w0 - latin, 1e-9)  # 汉字宽度因子按比例压到刚好放下
        wfc = math.ceil(need * 1000) / 1000
        if wfc >= sp.cell_wf_min - 1e-9:
            if wfc < sp.cjk_wf - tol:
                self.fit_warnings.append(f"「{s}」{what}格宽 {width:g} 放不下 {h:g} 字高的长仿宋，汉字宽度因子压到 {wfc:g}"
                                         f"（规则包 title_block.label_text 允许 ≥{sp.cell_wf_min:g}）")
            return h, min(wfc, sp.cjk_wf), 0.7
        self.fit_warnings.append(f"「{s}」{what}格宽 {width:g} 放不下（宽度因子要压到 {wfc:g}，低于下限 {sp.cell_wf_min:g}）")
        return h, sp.cell_wf_min, 0.7

    def fits(self, s, width, h=None):
        """不压窄字体时能否放进格子。"""
        s = _sym(str(s))
        return self.text_width(s, self.text_h(s, h)) <= width - 2 * CONVENTION["cell_pad"]

    def cell_text(self, s, x0, y0, x1, y1, h_pref=None, align="center", layer="text", what=""):
        if s is None or str(s) == "":
            return
        s = str(s)
        h, wfc, wfn = self.fit(s, x1 - x0, h_pref, what)
        y = (y0 + y1) / 2
        if align == "center":
            self.text(s, (x0 + x1) / 2, y, h, TA.MIDDLE_CENTER, layer, wfc, wfn)
        elif wfc is not None:  # 压窄过的文字居中放，两边间隙一样
            self.text(s, (x0 + x1) / 2, y, h, TA.MIDDLE_CENTER, layer, wfc, wfn)
        else:
            self.text(s, x0 + CONVENTION["cell_pad"] + 0.4, y, h, TA.MIDDLE_LEFT, layer, wfc, wfn)

    # ----- 视图 -----
    def view(self, shape, direction, origin, scale, label=None, hidden=False, layer="thick", show_scale=True, label_at=None,
             edge_filter=None):
        """基本视图 / 轴测图。shape 可以是一个零件或零件列表（装配）。按投影关系配置的主、俯、左视图按国标不标名称（label=None）；
        轴测图 show_scale=False，且不画虚线（GB/T 4458.3）。可见性经射线复核，看不见的不会画成实线；hidden=True 才画虚线。
        光滑过渡处画细实线过渡线。edge_filter(edge)->bool 收到的是三维边（模型坐标），可去掉不想画的细小可见线。"""
        eye, up = _resolve(direction)
        axo = direction == "iso"
        v = View(self, eye, up, origin, scale, label or str(direction))
        src = _compound(shape) if isinstance(shape, (list, tuple)) else shape
        v._draw_projection(_project(src, eye, up, scale, hidden and not axo, edge_filter), layer)
        self._label(v, label, scale if show_scale else None)
        v.label_at = label_at
        return v

    def section(self, shape, plane_origin, eye, origin, scale, up=(0, 0, 1), label="A–A", label_at=None, names=None,
                uncut=None, materials=None):
        """剖视图：剖切面过 plane_origin、法线为 eye（eye 指向观察者，被去掉的那一半在观察者这边）。
        shape 给列表时是装配剖视：每个零件单独剖开、单独填剖面线，相邻零件方向/间距不同；names 给零件名，
        同名零件在所有剖视、局部放大里剖面线一致。uncut：按国标纵剖不剖的零件（标准件、实心件、外购件），整体按外形画。
        materials：每个零件的材料类别 metal / nonmetal / unknown（默认 Drawing 的 default_material）。"""
        shapes = list(shape) if isinstance(shape, (list, tuple)) else [shape]
        names = list(names) if names else [None] * len(shapes)
        mats = list(materials) if materials else [None] * len(shapes)
        kept = [cut_keep(s, plane_origin, eye) for s in shapes]
        v = View(self, eye, up, origin, scale, label)
        v._draw_projection(_project(_compound(kept + list(uncut or [])), eye, up, scale), "thick")
        v.hatched = 0
        for s, k, nm, mt in zip(shapes, kept, names, mats):
            v.hatched += v._hatch_faces(k, plane_origin, eye, self.dw.hatch_style(nm if nm else id(s)), material=mt)
        self._label(v, label, scale)
        v.kept = kept[0] if len(kept) == 1 else kept
        v.label_at = label_at
        return v

    def detail(self, shape, center, r_model, direction, origin, scale, label="I", section_at=None, label_at=None, name=None,
               material=None):
        """局部放大图：把 center 附近半径 r_model 的一圈放大画在图上 origin 处，边界是波浪线（GB/T 4458.1）。
        section_at 给一个三维点时，放大的是过该点、垂直于观察方向的剖视（剖面线与该零件一致）；
        这时波浪线只画在断开的实体上（剖面区内），空腔处不画。
        做法：整体投影后在二维里裁剪。不用三维布尔求交——放大圈圆柱过对称轴时 OCC 求交会返回空（2026-12-11 实测）。"""
        eye, up = _resolve(direction)
        src = cut_keep(shape, section_at, eye) if section_at is not None else shape
        v = View(self, eye, up, (0, 0), scale, label)
        v.o = (origin[0] - _dot(center, v.xd) * scale, origin[1] - _dot(center, v.yd) * scale)  # 放大中心落在 origin
        R = r_model * scale
        wave = _wave_poly(origin[0], origin[1], R)
        v._draw_projection(_project(src, eye, up, scale), "thick", clip=wave)
        if section_at is not None:
            v._hatch_faces(src, section_at, eye, self.dw.hatch_style(name if name else id(shape)), clip=wave, material=material)
            material_loops = [lp for fl in v.section_faces for lp in fl]
            for run in _clip_polyline_poly(wave + [wave[0]], material_loops, keep_inside=True):
                self.msp.add_lwpolyline(run, dxfattribs={"layer": self.L("thin")})  # 波浪线：只在断开的实体上
        else:
            self.msp.add_lwpolyline(wave, close=True, dxfattribs={"layer": self.L("thin")})
        v._grow([(origin[0] - R, origin[1] - R), (origin[0] + R, origin[1] + R)])
        self._label(v, label, scale)
        v.label_at = label_at
        return v

    def _label(self, v, label, scale):
        v.label = label
        v.scale_txt = scale_text(scale) if scale else ""
        self.views.append(v)
        if scale and scale_text(scale) not in self.scales:
            self.scales.append(scale_text(scale))

    def put_labels(self):
        """视图名放在每个视图正上方（save 时统一放，这样视图边界已知）。"""
        main = self.scales[0] if self.scales else ""
        for v in self.views:
            if not v.label or v.box is None or v.no_label:
                continue
            # GB/T 4458.1：和标题栏主比例相同的视图不注比例；局部放大图、不同比例的视图要注
            t = v.label if not v.scale_txt or v.scale_txt == main else f"{v.label}  {v.scale_txt}"
            pos = v.label_at or ((v.box[0] + v.box[2]) / 2, v.box[3] + CONVENTION["label_gap"])
            self.text(t, pos[0], pos[1], self.dw.spec.h_label, TA.BOTTOM_CENTER)

    # ----- 表格、技术要求 -----
    def table(self, x, y, headers, rows, widths=None, h=None, row_h=None, title=None, src=None, title_h=None):
        """表格，(x, y) 是左上角。字高取系列值（汉字不小于最小字高）；格子放不下时自动加宽该列。src：表里数字的来源。"""
        sp = self.dw.spec
        m = self.msp
        h_num = self.dw.spec.snap(h if h is not None else sp.h_small)
        allrows = [list(map(str, headers))] + [list(map(str, r)) for r in rows]
        ncol = max(len(r) for r in allrows)
        widths = list(widths or [0] * ncol)
        hs = [[self.text_h(c, h_num) for c in r] for r in allrows]
        for j in range(ncol):
            need = max(self.text_width(r[j], hs[i][j]) + 2 * CONVENTION["cell_pad"] + 1 for i, r in enumerate(allrows) if j < len(r))
            widths[j] = max(widths[j], need)
        hmax = max(max(r) for r in hs)
        row_h = max(row_h or 0, 2 * hmax)
        if title:
            self.text(title, x, y + 2, self.body_h(title, title_h))
        xs = [x]
        for w in widths:
            xs.append(xs[-1] + w)
        n = len(allrows)
        for i in range(n + 1):
            m.add_line((x, y - i * row_h), (xs[-1], y - i * row_h), dxfattribs={"layer": self.L("thin" if 0 < i < n else "thick")})
        for j, xx in enumerate(xs):
            m.add_line((xx, y), (xx, y - n * row_h), dxfattribs={"layer": self.L("thick" if j in (0, len(xs) - 1) else "thin")})
        for i, r in enumerate(allrows):
            for j, val in enumerate(r):
                self.text(val, (xs[j] + xs[j + 1]) / 2, y - i * row_h - row_h / 2, hs[i][j], TA.MIDDLE_CENTER)
        self.record_note("表格", title or "表格", {"headers": allrows[0], "rows": allrows[1:]}, src)
        return (x, y - n * row_h, xs[-1], y)

    def notes(self, x, y, lines, title="技术要求", h=None, gap=None, red=(), src=None):
        """技术要求。一条写不下时把后半句作为下一个元素、以 "+" 开头，算同一条的续行；red 里的条号用红字（需要对方确认的事项）。
        src：str 或 {条号: 来源}，说明条文里数字的来源。"""
        sp = self.dw.spec
        hb = max(sp.snap(h if h is not None else sp.h_body, True), sp.h_body)  # 正文汉字不小于规则包表3 值
        gap = max(gap or 0, hb + sp.line_gap_cjk)
        self.text(title, x, y, sp.h_title)
        k = 0
        for row, s in enumerate(lines, 1):
            cont = s.startswith("+")
            if not cont:
                k += 1
            body = s[1:].strip() if cont else f"{k}. {s}"
            indent = self.text_width(f"{k}. ", hb) if cont else 0.0  # 续行和条文首字对齐
            self.text(body, x + 2 + indent, y - 4 - row * gap, hb, layer="pending" if k in red else "text")
            the_src = src.get(k) if isinstance(src, dict) else src
            # 条号本身不算"图上的数字"：只看条文内容
            self.record_note("技术要求" if title == "技术要求" else title, f"第 {k} 条", s[1:].strip() if cont else s, the_src)
        return y - 4 - len(lines) * gap

    # ----- 明细栏 -----
    def bom(self, rows, fmt="format_1", src=None):
        """明细栏（装配图）：画在标题栏正上方、由下而上填写；列宽、表头高、行高按规则包 bom.layout。
        rows：[{序号, 代号, 名称, 数量, 材料, 质量单件, 质量总计, 备注}, ...]（键名按规则包列名；"质量单件/质量总计"可省）。"""
        sp = self.dw.spec
        lay = sp.bom[fmt]
        cols = [(list(c.keys())[0], float(list(c.values())[0])) for c in lay["columns"]]
        W, hh, rh = float(lay["width"]), float(lay["header_height"]), float(lay["row_height"])
        if abs(sum(w for _, w in cols) - W) > 1e-6:
            raise InputError(f"规则包 bom.layout.{fmt} 列宽之和 {sum(w for _, w in cols):g} ≠ 总宽 {W:g}", "改规则包")
        fx1, fy0 = sp.frame[2], sp.frame[1]
        x0, y0 = fx1 - W, fy0 + sp.tb_h
        m = self.msp
        thick, thin = self.L("thick"), self.L("thin")
        xs = [x0]
        for _, w in cols:
            xs.append(xs[-1] + w)
        top = y0 + hh + rh * len(rows)
        # 竖线粗实线、横线细实线（明细栏常用画法）
        for j, xx in enumerate(xs):
            name = cols[j][0] if j < len(cols) else ""
            sub = name.startswith("质量") and name != "质量单件" and j < len(cols)
            m.add_line((xx, y0), (xx, top), dxfattribs={"layer": thin if sub else thick})
        for i in range(len(rows) + 1):
            yy = y0 + hh + i * rh
            m.add_line((x0, yy), (fx1, yy), dxfattribs={"layer": thin})
        m.add_line((x0, top), (fx1, top), dxfattribs={"layer": thin})
        # 表头："质量"跨"单件""总计"两列，分上下两行
        qi = [j for j, (n, _) in enumerate(cols) if n.startswith("质量")]
        for j, (n, _) in enumerate(cols):
            if j in qi:
                continue
            self.cell_text(n, xs[j], y0, xs[j + 1], y0 + hh, what="明细栏表头")
        if qi:
            a, b = xs[qi[0]], xs[qi[-1] + 1]
            m.add_line((a, y0 + hh / 2), (b, y0 + hh / 2), dxfattribs={"layer": thin})
            self.cell_text("质量", a, y0 + hh / 2, b, y0 + hh, what="明细栏表头")
            for j in qi:
                self.cell_text(cols[j][0].replace("质量", ""), xs[j], y0, xs[j + 1], y0 + hh / 2, what="明细栏表头")
        for i, r in enumerate(sorted(rows, key=lambda r: int(r.get("序号", 0)))):  # 序号 1 紧挨表头，往上排
            ya = y0 + hh + i * rh
            for j, (n, _) in enumerate(cols):
                val = r.get(n, "")
                self.cell_text("" if val is None else str(val), xs[j], ya, xs[j + 1], ya + rh,
                               align="left" if n in ("名称", "代号", "备注", "材料") else "center", what="明细栏")
        self.has_bom = top - y0
        self.record_note("明细栏", "明细栏", {"columns": [n for n, _ in cols], "rows": rows}, src)
        return (x0, y0, fx1, top)

    # ----- 图框、分区、标题栏 -----
    def frame(self):
        sp = self.dw.spec
        m = self.msp
        W, H = sp.paper
        x0, y0, x1, y1 = sp.frame
        thick, thin = self.L("thick"), self.L("thin")
        m.add_lwpolyline([(0, 0), (W, 0), (W, H), (0, H)], close=True, dxfattribs={"layer": thin})
        m.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": thick})
        # 对中符号：四边中点，从纸边画到图框内 inside_frame
        ci = sp.center_inside
        m.add_line((W / 2, 0), (W / 2, y0 + ci), dxfattribs={"layer": thick})
        m.add_line((W / 2, H), (W / 2, y1 - ci), dxfattribs={"layer": thick})
        m.add_line((0, H / 2), (x0 + ci, H / 2), dxfattribs={"layer": thick})
        m.add_line((W, H / 2), (x1 - ci, H / 2), dxfattribs={"layer": thick})
        # 分区：偶数个，每区长度在规则包范围内、最接近约定值；横向数字自左向右、竖向大写字母自上而下
        nx, ny = self._zones(x1 - x0), self._zones(y1 - y0)
        hz = sp.h_small
        for i in range(nx):
            xa = x0 + (x1 - x0) * i / nx
            if i and abs(xa - W / 2) > 1e-6:  # 和对中符号重合的分区线不画（对中符号已在那里）
                m.add_line((xa, y1), (xa, H), dxfattribs={"layer": thin})
                m.add_line((xa, y0), (xa, 0), dxfattribs={"layer": thin})
            xc = xa + (x1 - x0) / nx / 2
            self.text(str(i + 1), xc, (y1 + H) / 2, hz, TA.MIDDLE_CENTER)
            self.text(str(i + 1), xc, y0 / 2, hz, TA.MIDDLE_CENTER)
        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        for i in range(ny):
            ya = y1 - (y1 - y0) * i / ny
            if i and abs(ya - H / 2) > 1e-6:
                m.add_line((x1, ya), (W, ya), dxfattribs={"layer": thin})
                m.add_line((x0, ya), (0, ya), dxfattribs={"layer": thin})
            yc = ya - (y1 - y0) / ny / 2
            self.text(letters[i], (x1 + W) / 2, yc, hz, TA.MIDDLE_CENTER)
            self.text(letters[i], x0 / 2, yc, hz, TA.MIDDLE_CENTER)
        self.title_block()
        self.draw_rough_default()

    def _zones(self, length):
        lo, hi = self.dw.spec.zone_range
        cands = [n for n in range(2, 40, 2) if lo <= length / n <= hi]
        return min(cands, key=lambda n: abs(length / n - CONVENTION["zone_length"])) if cands else 2

    def title_block(self):
        """标题栏：按规则包 title_block.zone_layout.style 分派（gb 或 iso7200）。没人签的栏留空。"""
        sp, d = self.dw.spec, self.dw
        lay = sp.tb_layout
        if lay.get("style") == "iso7200":
            self._title_block_iso7200()
            return
        m = self.msp
        thick, thin = self.L("thick"), self.L("thin")
        x1, y0 = sp.frame[2], sp.frame[1]
        tx, ty, tw, th, rh = x1 - sp.tb_w, y0, sp.tb_w, sp.tb_h, sp.tb_row
        top = ty + th
        m.add_lwpolyline([(tx, ty), (x1, ty), (x1, top), (tx, top)], close=True, dxfattribs={"layer": thick})
        chg, sgn, oth, nam = lay["change_zone"], lay["sign_zone"], lay["other_zone"], lay["name_zone"]
        cw, sw, ow = float(chg["width"]), float(sgn["width"]), float(oth["width"])
        xl = tx  # 左区（更改区在上、签字区在下）
        xo = tx + max(cw, sw)  # 其他区
        xn = xo + ow  # 名称及代号区
        m.add_line((xo, ty), (xo, top), dxfattribs={"layer": thin})
        m.add_line((xn, ty), (xn, top), dxfattribs={"layer": thin})
        n_rows = sp.tb_rows
        half = n_rows // 2
        for i in range(1, n_rows):
            yy = top - i * rh
            m.add_line((xl, yy), (xo, yy), dxfattribs={"layer": thin})

        def cols_x(widths):
            xs = [xl]
            for w in widths:
                xs.append(xs[-1] + float(w))
            return xs
        cx, sx = cols_x(chg["columns"]), cols_x(sgn["columns"])
        for xx in cx[1:-1]:
            m.add_line((xx, top - half * rh), (xx, top), dxfattribs={"layer": thin})
        # 更改区：上面 half-1 行留给更改记录，最下一行是表头
        hy = top - half * rh
        for j, lab in enumerate(chg["headers"]):
            self.cell_text(lab, cx[j], hy, cx[j + 1], hy + rh, sp.h_dim, what="标题栏")
        # 更改记录：自下而上填（表头在最下一行，第 1 条紧挨表头）
        recs = list(d.changes)
        if len(recs) > half - 1:
            raise InputError(f"更改栏只有 {half - 1} 行，给了 {len(recs)} 条", "合并或减少更改记录")
        for i, rec in enumerate(recs):
            ya = hy + (i + 1) * rh
            for j, lab in enumerate(chg["headers"]):
                self.cell_text(str(rec.get(lab, "") or ""), cx[j], ya, cx[j + 1], ya + rh, sp.h_dim, what="标题栏")
        # 签字区：第 1 行 设计|签名|年月日|标准化|签名|年月日；之后 空行、审核、工艺|批准
        meta = d.meta
        today = meta.get("日期", time.strftime("%Y.%m.%d"))
        rows_sign = [["设计", meta.get("设计签名", meta.get("设计", "")), today if meta.get("设计", "") else "",
                      "标准化", meta.get("标准化", ""), ""],
                     ["", "", "", "", "", ""],
                     ["审核", meta.get("审核", ""), "", "", "", ""],
                     ["工艺", meta.get("工艺", ""), "", "批准", meta.get("批准", ""), ""]]
        label_cols = {j for j, t in enumerate(sgn["first_row"]) if t not in ("签名", "年月日")}  # 栏目名格不并格
        for i, r in enumerate(rows_sign[: n_rows - half]):
            ya = hy - (i + 1) * rh
            cells, j = [], 0
            while j < len(r):
                xa_, xb_, val, k = sx[j], sx[j + 1], r[j], j + 1
                # 填的不是签名（如"待设计确认"）、本格放不下且右边格空着：并到右边一格，不压格线
                while val and j not in label_cols and k < len(r) and not r[k] and not self.fits(val, xb_ - xa_, sp.h_dim):
                    xb_ = sx[k + 1]
                    k += 1
                cells.append((xa_, xb_, val))
                j = k
            for idx, (xa_, xb_, val) in enumerate(cells):
                if idx:
                    m.add_line((xa_, ya), (xa_, ya + rh), dxfattribs={"layer": thin})
                self.cell_text(val, xa_, ya, xb_, ya + rh, sp.h_dim, what="标题栏")
        # 其他区：上半材料标记；下半 阶段标记(4 格)|重量|比例 表头、数值、共 张 第 张
        ocols = [float(c) for c in oth["columns"]]
        rhs = [float(r) for r in oth["row_heights_right"]]
        y_mat = ty + sum(rhs)
        m.add_line((xo, y_mat), (xn, y_mat), dxfattribs={"layer": thin})
        self.cell_text("材料", xo, top - rh, xo + ow / 3, top, sp.h_dim, what="标题栏")
        self.cell_text(meta.get("材料", ""), xo, y_mat, xn, top - rh, sp.h_dim, what="标题栏")
        ya = y_mat - rhs[0]
        yb = ya - rhs[1]
        m.add_line((xo, ya), (xn, ya), dxfattribs={"layer": thin})
        m.add_line((xo, yb), (xn, yb), dxfattribs={"layer": thin})
        oxs = [xo]
        for w in ocols:
            oxs.append(oxs[-1] + w)
        for xx in oxs[1:-1]:
            m.add_line((xx, yb), (xx, y_mat), dxfattribs={"layer": thin})
        stage = float(oth["stage_cell"])
        k = 1
        while oxs[0] + k * stage < oxs[1] - 1e-6:
            m.add_line((oxs[0] + k * stage, yb), (oxs[0] + k * stage, ya), dxfattribs={"layer": thin})
            k += 1
        for j, lab in enumerate(["阶段标记", "重量"]):
            self.cell_text(lab, oxs[j], ya, oxs[j + 1], y_mat, sp.h_dim, what="标题栏")
        self.cell_text(meta.get("阶段标记", ""), oxs[0], yb, oxs[0] + stage, ya, sp.h_dim, what="标题栏")
        self.cell_text(meta.get("质量", meta.get("重量", "")), oxs[1], yb, oxs[2], ya, sp.h_dim, what="标题栏")
        # 比例：标签在上格、比例值在下格（GB/T 10609.1 格式）。写成一个两行 MTEXT，让"比例"和它的值是同一个文字对象，
        # 合规检查按"标签所在文字或其右侧文字"找比例值时能找到（见汇报里对检查器的说明）
        main_scale = self.scales[0] if self.scales else meta.get("比例", "")
        self.cell_text("比例", oxs[2], ya, oxs[3], y_mat, sp.h_dim, what="标题栏")      # 标签在上格
        self.cell_text(main_scale, oxs[2], yb, oxs[3], ya, sp.h_dim, what="标题栏")    # 比例值在下格（GB/T 10609.1）
        m.add_line(((xo + xn) / 2, ty), ((xo + xn) / 2, yb), dxfattribs={"layer": thin})
        self.cell_text(f"共 {len(d.pages)} 张", xo, ty, (xo + xn) / 2, yb, sp.h_dim, what="标题栏")
        self.cell_text(f"第 {self.idx} 张", (xo + xn) / 2, ty, xn, yb, sp.h_dim, what="标题栏")
        # 名称及代号区：单位名称 / 图样名称 / 图样代号 + 投影符号
        hgt = nam["heights"]
        yu = top - float(hgt["unit_name"])
        yd = yu - float(hgt["drawing_name"])
        m.add_line((xn, yu), (x1, yu), dxfattribs={"layer": thin})
        m.add_line((xn, yd), (x1, yd), dxfattribs={"layer": thin})
        self.cell_text(meta.get("单位", ""), xn, yu, x1, top, sp.h_cjk, what="标题栏")
        self.cell_text(d.name, xn, yd, x1, yu, sp.h_cjk, what="标题栏")
        code_y = yd - sp.tb_row
        self.cell_text(f"图号 {meta.get('图号', '')}", xn, code_y, x1, yd, sp.h_dim, what="标题栏")
        self.projection_symbol((xn + x1) / 2, (ty + code_y) / 2, sp.h_dim)

    def _title_block_iso7200(self):
        """ISO 7200 标题栏版式：按规则包 title_block.zone_layout 排成三列四行（宽 180×高 36）；更改记录排在标题栏上方。"""
        sp, d = self.dw.spec, self.dw
        m = self.msp
        thick, thin = self.L("thick"), self.L("thin")
        x1, y0 = sp.frame[2], sp.frame[1]
        tx, ty, tw, th, rh = x1 - sp.tb_w, y0, sp.tb_w, sp.tb_h, sp.tb_row
        top = ty + th
        lay = sp.tb_layout
        cols = [float(c) for c in lay["columns"]]
        c0, c1, c2 = tx, tx + cols[0], tx + cols[0] + cols[1]
        lw = float(lay.get("label_width", 18))
        rw = float(lay.get("rev_width", 24))

        # 外框粗实线，内部格线细实线
        m.add_lwpolyline([(tx, ty), (x1, ty), (x1, top), (tx, top)], close=True, dxfattribs={"layer": thick})
        m.add_line((c1, ty), (c1, top), dxfattribs={"layer": thin})
        m.add_line((c2, ty), (c2, top), dxfattribs={"layer": thin})

        # 左列（编制 / 批准 / 材料 / 比例）：4 行，每行左侧栏目名、右侧值
        meta = d.meta
        today = meta.get("日期", time.strftime("%Y.%m.%d"))
        main_scale = self.scales[0] if self.scales else meta.get("比例", "")
        left_rows = [
            ("编制", meta.get("设计", "")),
            ("批准", meta.get("批准", meta.get("审核", ""))),
            ("材料", meta.get("材料", "")),
            ("比例", main_scale),
        ]
        for i in range(1, 4):
            yy = top - i * rh
            m.add_line((c0, yy), (c1, yy), dxfattribs={"layer": thin})
        m.add_line((c0 + lw, ty), (c0 + lw, top), dxfattribs={"layer": thin})
        for i, (lab, val) in enumerate(left_rows):
            yb = top - (i + 1) * rh
            ya = top - i * rh
            self.cell_text(lab, c0, yb, c0 + lw, ya, sp.h_dim, what="标题栏")
            self.cell_text(val, c0 + lw, yb, c1, ya, sp.h_dim, what="标题栏")

        # 中列（法定所有者 / 图样标题[占2行] / 版本 + 签发日期）
        y_r1 = top - rh
        y_r3 = ty + rh
        m.add_line((c1, y_r1), (c2, y_r1), dxfattribs={"layer": thin})
        m.add_line((c1, y_r3), (c2, y_r3), dxfattribs={"layer": thin})
        owner = meta.get("单位", meta.get("所有者", ""))
        self.cell_text(f"所有者：{owner}" if owner else "所有者", c1, y_r1, c2, top, sp.h_dim, what="标题栏")
        self.cell_text(d.name, c1, y_r3, c2, y_r1, sp.h_cjk, what="标题栏")
        rev = meta.get("版本", "") or (str(d.changes[-1].get("标记", "")) if d.changes else "-")
        m.add_line((c1 + rw, ty), (c1 + rw, y_r3), dxfattribs={"layer": thin})
        self.cell_text(f"版本 {rev}", c1, ty, c1 + rw, y_r3, sp.h_dim, what="标题栏")
        self.cell_text(f"日期 {today}", c1 + rw, ty, c2, y_r3, sp.h_dim, what="标题栏")

        # 右列（标识号 / 投影符号[占2行] / 页次）
        m.add_line((c2, y_r1), (x1, y_r1), dxfattribs={"layer": thin})
        m.add_line((c2, y_r3), (x1, y_r3), dxfattribs={"layer": thin})
        self.cell_text(f"图号 {meta.get('图号', '')}", c2, y_r1, x1, top, sp.h_dim, what="标题栏")
        self.projection_symbol((c2 + x1) / 2, (y_r3 + y_r1) / 2, sp.h_dim)
        mid_r = (c2 + x1) / 2
        m.add_line((mid_r, ty), (mid_r, y_r3), dxfattribs={"layer": thin})
        self.cell_text(f"共 {len(d.pages)} 张", c2, ty, mid_r, y_r3, sp.h_dim, what="标题栏")
        self.cell_text(f"第 {self.idx} 张", mid_r, ty, x1, y_r3, sp.h_dim, what="标题栏")

        # ISO 更改记录表（如有）：画在标题栏（或明细栏）正上方，自下而上填
        recs = list(d.changes)
        if recs:
            hdrs = list(lay.get("revision_headers", ["标记", "年月日", "更改文件号", "签名"]))
            rws = [float(w) for w in lay.get("revision_widths", [18, 30, 92, 40])]
            rxs = [tx]
            for w in rws:
                rxs.append(rxs[-1] + w)
            ry0 = ty + th + self.has_bom
            r_rh = 7.0
            r_top = ry0 + (len(recs) + 1) * r_rh
            m.add_lwpolyline([(tx, ry0), (x1, ry0), (x1, r_top), (tx, r_top)], close=True, dxfattribs={"layer": thick})
            for xx in rxs[1:-1]:
                m.add_line((xx, ry0), (xx, r_top), dxfattribs={"layer": thin})
            for i in range(1, len(recs) + 1):
                yy = ry0 + i * r_rh
                m.add_line((tx, yy), (x1, yy), dxfattribs={"layer": thin})
            for j, lab in enumerate(hdrs):
                self.cell_text(lab, rxs[j], ry0, rxs[j + 1], ry0 + r_rh, sp.h_dim, what="更改栏")
            for i, rec in enumerate(recs):
                ya = ry0 + (i + 1) * r_rh
                for j, lab in enumerate(hdrs):
                    self.cell_text(str(rec.get(lab, "") or ""), rxs[j], ya, rxs[j + 1], ya + r_rh, sp.h_dim, what="更改栏")
            self.has_bom += (len(recs) + 1) * r_rh

    def projection_symbol(self, cx, cy, h):
        """第一角画法识别符号（截锥：左边主视梯形小端在左，右边左视两个同心圆），细实线 + 中心线，大小按字高 h。"""
        m, thin, cen = self.msp, self.L("thin"), self.L("center")
        H = 2 * h          # 大端直径
        d = h              # 小端直径
        L = 2 * h          # 截锥长
        gap = h
        info = self.dw.spec.pack.info.get("projection") or {}
        method = self.dw.projection or info.get("method", "first_angle")
        third = method == "third_angle"  # 第三角：圆在左、截锥在右（左右镜像）

        def X(x):
            return 2 * cx - x if third else x
        xa = cx - (L + gap + H) / 2
        m.add_lwpolyline([(X(xa), cy - d / 2), (X(xa + L), cy - H / 2), (X(xa + L), cy + H / 2), (X(xa), cy + d / 2)], close=True,
                         dxfattribs={"layer": thin})
        xc = xa + L + gap + H / 2
        m.add_circle((X(xc), cy), H / 2, dxfattribs={"layer": thin})
        m.add_circle((X(xc), cy), d / 2, dxfattribs={"layer": thin})
        m.add_line((min(X(xa - 1), X(xc + H / 2 + 1)), cy), (max(X(xa - 1), X(xc + H / 2 + 1)), cy), dxfattribs={"layer": cen})


def _sym(s: str) -> str:
    return s.replace("%%c", "Ø").replace("%%C", "Ø").replace("%%d", "°").replace("%%p", "±")


# ---------------------------------------------------------------- 整套图纸
class Drawing:
    def __init__(self, name, out_dir, standard="gb-drawing", sheet="A3", binding=True, model=None, inputs=(), hatch_spacing=None,
                 material=None, changes=None, projection=None, **meta):
        """name 图样名称；out_dir 输出目录；standard 规则包；model 模型文件（写进证据，带 sha256）；
        changes 更改栏记录列表（自下而上填，最多 3 条）；没给就留空。
        inputs [(路径, 角色), ...] 其他输入（如 产品.json）；hatch_spacing 剖面线图上间距（薄壁件调小，默认按约定）；
        material 剖面材料类别 metal / nonmetal / unknown（材料未定时用 unknown：画通用剖面线，并在技术要求里说明）；meta：图号、材料、质量、设计、审核、单位、日期、阶段标记……
        没人签字的栏位（审核、工艺、标准化、批准）不给就留空；审核可写"待设计确认"，不要冒充有人审过。"""
        self.name, self.out, self.meta = name, Path(out_dir), meta
        self.changes = list(changes or [])  # 更改栏记录：[{"标记","处数","分区","更改文件号","签名","年月日"}, ...]
        self.projection = projection
        self.standard, self.binding = standard, binding
        self.spec = Spec(standard, sheet, binding)
        self.out.mkdir(parents=True, exist_ok=True)
        self.pages: list[Page] = []
        self.inputs = ([(model, "model")] if model else []) + list(inputs)
        self._hatch = {}
        self.hatch_spacing = hatch_spacing or CONVENTION["hatch_spacing"]
        self.default_material = material or CONVENTION["default_material"]
        if self.default_material not in self.spec.hatch_patterns:
            raise InputError(f"材料类别 {self.default_material} 不认识", "用 metal / nonmetal / unknown")
        self.font_cjk, self.font_cjk_real = self._pick_font("cjk", self.spec.cjk_patterns)
        self.font_latin, self.font_latin_real = self._pick_font("latin", self.spec.latin_patterns)
        self.problems, self.warnings, self.evidence_path = [], [], None

    @staticmethod
    def _pick_font(kind, patterns):
        """按约定候选找本机有的字体（只选名字合规则包 font_patterns 的）；都没有就仍写第一个合规名字（CAD 里按名找），
        返回 (写进 DXF 的字体名, 本机渲染实际用的字体)。"""
        from ezdxf.fonts import fonts
        cands = [f for f in CONVENTION["fonts"][kind] if any(str(p).lower() in f.lower() for p in patterns)]
        if not cands:
            raise InputError(f"字体候选里没有符合规则包 {kind} 字体要求 {patterns} 的", "在 cadkit/drawing.py 的 CONVENTION['fonts'] 里加候选")
        _register_user_fonts()
        for f in cands:
            if fonts.font_manager.has_font(f):
                return f, f
        if kind == "latin":  # 没有 isocpeur：渲染用 osifont，再没有才 Arial（DXF 里仍写 cands[0]）
            for f in CONVENTION["latin_render_chain"]:
                if fonts.font_manager.has_font(f):
                    return cands[0], f
        return cands[0], CONVENTION["fallback_fonts"][kind]

    def hatch_style(self, key):
        """同一零件各视图剖面线一致；新零件依次取 45°、135°，第 3 个起间距缩小以区分相邻零件。"""
        if key not in self._hatch:
            i = len(self._hatch)
            a = self.spec.hatch_angle
            ang = a if i % 2 == 0 else 180 - a
            sp = self.hatch_spacing * (0.6 ** (i // 2))
            self._hatch[key] = (ang, sp)
        return self._hatch[key]

    def page(self, subtitle=""):
        p = Page(self, len(self.pages) + 1, subtitle)
        self.pages.append(p)
        return p

    def _dxf_name(self, p):
        return f"工程图_第{p.idx}张.dxf" if len(self.pages) > 1 else "工程图.dxf"

    def save(self, pdf=True, check=True, black=True) -> list[str]:
        """出图并自检：反读尺寸、查文字重叠/压线/出框/压剖面线、按规则包做合规检查，写 出图证据.json。
        返回必须改的问题（尺寸不符、文字重叠、合规 error）；warning 放在 self.warnings 并打印。"""
        from .drawing_check import check as compliance
        problems, warnings = [], []
        files = []
        ev = Evidence(TOOL, tool_version=__version__, params={"standard": self.standard, "sheet": self.spec.sheet,
                                                              "binding": self.binding, "name": self.name,
                                                              "meta": {k: str(v) for k, v in self.meta.items()}})
        for path, role in self.inputs:
            ev.add_input(path, role)
        if not self.inputs:
            warnings.append("没给模型文件（Drawing(model=...)），出图证据里没有模型 sha256")
        n_dims = 0
        compliance_summary = []
        for p in self.pages:
            p.put_labels()
            p.frame()
            f = self.out / self._dxf_name(p)
            p.doc.saveas(f)
            files.append(f)
            bad, recs = verify(f, p.checks)
            problems += [f"第 {p.idx} 张：{x}" for x in bad]
            problems += [f"第 {p.idx} 张：{x}" for x in overlaps(f, self.spec, p)]
            warnings += [f"第 {p.idx} 张：{x}" for x in p.fit_warnings]
            for r in recs:
                n_dims += 1
                src = r["src"]
                basis = "confirmed" if r["expect"] is not None and r["ok_expect"] else ("derived" if r["expect"] is None else "pending")
                if r["expect"] is None:
                    warnings.append(f"第 {p.idx} 张 {r['view']} 尺寸「{r['shown']}」没给 expect（只有几何值，无法反查点选对错）")
                if not src:
                    warnings.append(f"第 {p.idx} 张 {r['view']} 尺寸「{r['shown']}」没写来源 src")
                ev.measure(r["name"] or f"第{p.idx}张 {r['view']} {r['kind']}尺寸 {r['shown']}", round(r["real"], 4),
                           "deg" if r["angle"] else "mm",
                           "图上两点（或圆心与半径）按视图比例换回实物值；显示文字从 DXF 尺寸块反读" if not r["angle"]
                           else "图上两条边的夹角（两边都平行于视图平面时为真角）；显示文字从 DXF 尺寸块反读",
                           basis, {"kind": "dimension", "page": p.idx, "view": r["view"], "shown": r["shown"],
                                   "geometric": round(r["real"], 4), "expect": r["expect"], "tolerance": r["tol"],
                                   "from": src, "dxf": f.name, "handle": r["handle"]})
            for sr in p.sym_rec:
                ev.measure(sr["name"] or f"第{p.idx}张 {sr['view']} {sr['kind']} {sr['text']}", sr["text"], "",
                           "出图脚本按需求标注，数值未由模型反算", sr["basis"],
                           {"kind": sr["kind"], "page": p.idx, "view": sr["view"], "from": sr["src"], "dxf": f.name})
            for nrec in p.notes_rec:
                txt = nrec["text"]
                flat = txt if isinstance(txt, str) else str(txt)
                has_num = bool(DIGIT_RE.search(flat))
                if has_num and not nrec["src"] and nrec["kind"] not in ("序号",):
                    warnings.append(f"第 {p.idx} 张 {nrec['kind']}「{flat[:30]}」含数字但没写来源 src")
                if has_num or nrec["src"]:
                    ev.measure(f"第{p.idx}张 {nrec['kind']} {nrec['view']}", txt, "", f"{nrec['kind']}文字（数字由出图脚本从来源算出）",
                               "confirmed" if nrec["src"] else "pending",
                               {"kind": nrec["kind"], "page": p.idx, "view": nrec["view"], "from": nrec["src"], "dxf": f.name})
        render(files, self.out / "工程图.pdf" if pdf else None, black=black)
        from .preview import write_2d
        htmls = []
        for f in files:
            h = f.with_name(f.stem.replace("工程图", "工程图预览") + ".html")
            write_2d(f, h, f"{self.name} {f.stem}")
            htmls.append(h)
        if check:
            for p, f in zip(self.pages, files):
                ce = compliance(f, self.standard, {"binding": self.binding})
                cd = ce.to_dict()
                cj = self.out / (f"合规检查_第{p.idx}张.json" if len(self.pages) > 1 else "合规检查.json")
                ce.write(cj)
                ne = sum(i["level"] == "error" for i in cd["issues"])
                nw = sum(i["level"] == "warning" for i in cd["issues"])
                compliance_summary.append({"page": p.idx, "dxf": f.name, "json": cj.name, "summary": cd["summary"],
                                           "error": ne, "warning": nw, "coverage": cd["coverage"]})
                for i in cd["issues"]:
                    msg = f"第 {p.idx} 张 合规[{i['code']}]：{i['message']}（{i['rule']}）"
                    if i["level"] == "error":
                        problems.append(msg)
                    elif i["level"] == "warning":
                        warnings.append(msg)
                    ev.issue(i["level"], i["code"], f"第 {p.idx} 张：{i['message']}", i["rule"], {**i["where"], "page": p.idx},
                             i["next_step"])
        for x in problems:
            if "合规[" not in x:
                ev.issue("error", "drawing.selfcheck", x, "出图自检（尺寸反读、文字重叠压线出框）", {}, "改出图脚本里对应的尺寸或文字位置")
        for x in warnings:
            if "合规[" not in x:
                ev.issue("warning", "drawing.selfcheck", x, "出图自检", {}, "")
        for f in files:
            ev.add_output(f, "drawing_dxf")
            ev.add_output(f.with_suffix(".png"), "drawing_png")
        if pdf:
            ev.add_output(self.out / "工程图.pdf", "drawing_pdf")
        for h in htmls:
            ev.add_output(h, "preview_html")
        for c in compliance_summary:
            ev.add_output(self.out / c["json"], "compliance_evidence")
        fonts_note = {"cjk": {"dxf": self.font_cjk, "render": self.font_cjk_real},
                      "latin": {"dxf": self.font_latin, "render": self.font_latin_real}}
        if self.font_latin != self.font_latin_real:
            warnings.append(f"本机没有 {self.font_latin}，PNG/PDF/网页预览里的数字字母用 {self.font_latin_real} 代替渲染；"
                            f"DXF 里写的是 {self.font_latin}，在装了该字体的 CAD 里按 ISO 工程字体显示")
        ev.d["details"] = {"pages": len(self.pages), "dimensions": n_dims, "compliance": compliance_summary, "fonts": fonts_note,
                           "spec": {"paper": self.spec.paper, "frame": self.spec.frame, "lineweights": [self.spec.thick, self.spec.thin],
                                    "h_dim": self.spec.h_dim, "h_label": self.spec.h_label, "h_cjk_min": self.spec.h_cjk_min,
                                    "arrow": self.spec.arrow, "layers": {k: self.spec.layer_name(k) for k in self.spec.layer_rows}},
                           "hatch_styles": {str(k): v for k, v in self._hatch.items() if isinstance(k, str)},
                           "title_block": {k: str(v) for k, v in self.meta.items()},
                           "scales": {p.idx: p.scales for p in self.pages}}
        ce = sum(c["error"] for c in compliance_summary)
        cw = sum(c["warning"] for c in compliance_summary)
        ev.d["summary"] = (f"{self.name}：{len(self.pages)} 张 {self.spec.sheet}，{n_dims} 条尺寸"
                           f"{'全部反读一致' if not any('应显示' in x or '期望' in x or '条数' in x for x in problems) else '有反读不一致'}；"
                           f"合规检查（{self.standard}）error {ce}、warning {cw}；自检问题 {len(problems)} 条")
        ev.d["coverage"] = ("尺寸：每条 DIMENSION 反读显示文字，与几何值、expect 比对；引出说明、序号、表格、技术要求只登记文字和来源，"
                            "不反算几何；合规：drawing_check 按规则包自动项检查（人工项见各张合规检查 JSON 的 manual_checklist）；"
                            "文字重叠/压粗实线/出图框/压剖面区域为外框近似判断；视图是否表达完整、尺寸是否齐全需人工审图")
        self.evidence_path = ev.write(self.out / "出图证据.json")
        self.problems, self.warnings = problems, warnings
        if problems:
            print("自检发现问题：\n  " + "\n  ".join(problems))
        else:
            print(f"尺寸自检通过：{n_dims} 条尺寸显示值与模型一致，文字无重叠、不压线、不出框")
        for c in compliance_summary:
            print(f"合规检查 第 {c['page']} 张：error {c['error']}、warning {c['warning']}（{c['json']}）")
        if warnings:
            print("提醒（warning，需人判断）：\n  " + "\n  ".join(warnings))
        print("已输出：" + "、".join(x.name for x in files) + ("、工程图.pdf" if pdf else "") + "、各张 PNG、网页预览、出图证据.json")
        return problems


# ---------------------------------------------------------------- 自检
def verify(dxf: Path, checks):
    """反读 DXF：每条尺寸图块里真正显示的文字，必须等于几何算出的实物值；你给的期望值和几何值也要对得上。
    返回 (问题清单, 记录列表[含 shown])。"""
    doc = ezdxf.readfile(dxf)
    dims = list(doc.modelspace().query("DIMENSION"))
    shown_by = {}
    for e in dims:
        t = [m.plain_text() for m in doc.blocks[e.dxf.geometry].query("MTEXT")]
        shown_by[e.dxf.handle] = t[0] if t else ""
    bad, recs = [], []
    if len(dims) != len(checks):
        bad.append(f"尺寸条数不对：记录 {len(checks)}，图上 {len(dims)}")
    for i, c in enumerate(checks, 1):
        got = shown_by.get(c["handle"], "")
        if "□" in c["text"] and "□" not in got:
            got = "□" + got  # □ 画成了方框（fix_square），文字里不再有这个字符
        want = _fmt(c["real"], CONVENTION["angle_decimals"] if c["angle"] else CONVENTION["decimals"])
        g = got.replace("Ø", "").replace("⌀", "").replace("°", "").replace("R", "").replace("□", "").strip()
        text = c["text"]
        if "<>" in text:
            core = _sym(text).replace("Ø", "").replace("<>", want).replace("R", "").replace("°", "").replace("□", "").strip()
            if not (g.startswith(core) if c.get("tform") == "deviation" else g == core):
                bad.append(f"{c['view']} {c['kind']}尺寸第 {i} 条应显示 {want}，图上是 {got}")
        ok_expect = True
        if c["expect"] is not None and abs(c["real"] - c["expect"]) > c["tol"]:
            ok_expect = False
            bad.append(f"{c['view']} {c['kind']}尺寸第 {i} 条：你期望 {c['expect']}，几何实际 {c['real']:.4f}（点选错了？）")
        recs.append({**c, "shown": got, "ok_expect": ok_expect})
    return bad, recs


def _text_boxes(doc):
    """所有文字的图上范围（含尺寸数字）。"""
    from ezdxf import bbox
    boxes = []
    msp = doc.modelspace()
    for e in msp.query("TEXT"):
        b = bbox.extents([e], fast=False)
        if b.has_data:
            boxes.append((e.dxf.text, (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y), False))
    for e in msp.query("DIMENSION"):
        for t in doc.blocks[e.dxf.geometry].query("MTEXT"):
            b = bbox.extents([t], fast=False)
            if b.has_data:
                boxes.append((t.plain_text(), (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y), True))
    return boxes


def _pt_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def overlaps(dxf: Path, spec: Spec | None = None, page: Page | None = None) -> list[str]:
    """文字和文字重叠、文字压到零件轮廓线（粗实线）、文字出图框、尺寸数字落进剖面区域，都报出来。"""
    spec = spec or Spec()
    doc = ezdxf.readfile(dxf)
    _render_fonts(doc)  # 文字外框按渲染实际用的字体算（与排版时量字宽的字体一致）
    boxes = _text_boxes(doc)
    out = []
    shrink = 0.25
    bb = [(t, (b[0] + shrink, b[1] + shrink, b[2] - shrink, b[3] - shrink), isdim) for t, b, isdim in boxes]
    for i in range(len(bb)):
        for j in range(i + 1, len(bb)):
            a, b = bb[i][1], bb[j][1]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                out.append(f"文字重叠：「{bb[i][0]}」和「{bb[j][0]}」")
    thick = spec.layer_name("thick")
    x0, y0, x1, y1 = spec.frame
    W, H = spec.paper
    segs = []
    for e in doc.modelspace().query("LINE LWPOLYLINE"):
        if e.dxf.layer != thick:
            continue
        pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)] if e.dxftype() == "LINE" else [tuple(p[:2]) for p in e.get_points()]
        if e.dxftype() == "LWPOLYLINE" and e.closed:
            pts.append(pts[0])
        segs += list(zip(pts, pts[1:]))
    polys = page.hatch_polys if page is not None else []
    for t, b, isdim in bb:
        for (p, q) in segs:
            if _seg_hits_box(p, q, b):
                out.append(f"文字压线：「{t}」压在粗实线上")
                break
        zone = len(t.strip()) <= 2 and t.strip().isalnum() and b[0] >= -0.5 and b[1] >= -0.5 and b[2] <= W + 0.5 and b[3] <= H + 0.5
        if not zone and (b[0] < x0 or b[2] > x1 or b[1] < y0 or b[3] > y1):
            out.append(f"文字出框：「{t}」")
        if isdim and polys:
            corners = [(b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3]), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)]
            if any(sum(_pt_in_poly(cx, cy, pl) for pl in polys) % 2 == 1 for cx, cy in corners):
                out.append(f"尺寸数字「{t}」落在剖面区域里（会被剖面线穿过）")
    return out


def _seg_hits_box(p, q, b):
    for k in range(17):
        x = p[0] + (q[0] - p[0]) * k / 16
        y = p[1] + (q[1] - p[1]) * k / 16
        if b[0] < x < b[2] and b[1] < y < b[3]:
            return True
    return False


# ---------------------------------------------------------------- 渲染
def render(dxfs, pdf_path=None, dpi=200, black=True, paper=None):
    """每张 DXF 出一张 PNG；pdf_path 给了就把所有张合成一个 PDF。
    black=True：按打印习惯全部画成黑色，只有"待确认事项"层保留红色（需要对方确认的红字）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext, config
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.npshapes import to_matplotlib_path
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.patches import PathPatch

    def recolor(props):
        if not black:
            return props
        keep = PENDING_LAYER_NAME in (props.layer or "")
        return props._replace(color=props.color if keep else "#000000")

    class Backend(MatplotlibBackend):
        """字形按非零环绕规则填充。ezdxf 默认自己判断内外圈，会把 Ø 的斜杠、仿宋"图"字的重叠笔画填成黑块（2026-12-11 实测）。"""
        def draw_filled_paths(self, paths, properties):
            paths = list(paths)
            if not paths:
                return
            properties = recolor(properties)
            try:
                patch = PathPatch(to_matplotlib_path(paths, detect_holes=False), color=properties.color, linewidth=0,
                                  fill=True, zorder=self._get_z())
            except ValueError:  # 空路径（例如只有空格的文字）没有可画的东西
                return
            self.ax.add_patch(patch)

        def draw_point(self, pos, properties):
            super().draw_point(pos, recolor(properties))

        def draw_line(self, start, end, properties):
            super().draw_line(start, end, recolor(properties))

        def draw_solid_lines(self, lines, properties):
            super().draw_solid_lines(lines, recolor(properties))

        def draw_path(self, path, properties):
            super().draw_path(path, recolor(properties))

        def draw_filled_polygon(self, points, properties):
            super().draw_filled_polygon(points, recolor(properties))

    pdf = PdfPages(pdf_path) if pdf_path else None
    for f in dxfs:
        doc = ezdxf.readfile(f)
        _render_fonts(doc)
        W, H = paper or _paper_of(doc)
        fig = plt.figure(figsize=(W / 25.4, H / 25.4))
        ax = fig.add_axes([0, 0, 1, 1])
        cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE, lineweight_scaling=1.4, min_lineweight=0.12)
        Frontend(RenderContext(doc), Backend(ax, adjust_figure=False), config=cfg).draw_layout(doc.modelspace())
        ax.set_xlim(0, W)
        ax.set_ylim(0, H)
        ax.set_aspect("equal")
        ax.axis("off")
        fig.savefig(Path(f).with_suffix(".png"), dpi=dpi, facecolor="white")
        if pdf:
            pdf.savefig(fig, facecolor="white")
        plt.close(fig)
    if pdf:
        pdf.close()


def _paper_of(doc):
    """图纸边界 = 模型空间范围（图纸边界线从原点画起）。"""
    from ezdxf import bbox
    b = bbox.extents(doc.modelspace().query("LWPOLYLINE LINE"), fast=True)
    return (round(b.extmax.x, 3), round(b.extmax.y, 3)) if b.has_data else (420.0, 297.0)


__all__ = ["CONVENTION", "Drawing", "Page", "Spec", "VIEWS", "View", "cut_keep", "overlaps", "pick_scale", "render",
           "scale_text", "verify"]
