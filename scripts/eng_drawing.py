"""工程图：按国标第一角画法出 A3 装配图（主视图、俯视图、全剖左视图 A–A、尺寸、中心线、零件序号、技术要求、明细栏、标题栏）。

用法：python eng_drawing.py <产品.json> --dir <enclosure.py 的输出目录> [--no-pdf]
输出（在 --dir 里）：工程图.dxf（给工程师/工厂用 CAD 打开）、工程图.pdf（打印）、工程图.png、工程图预览.html（可缩放）、
出图证据.json（每条尺寸的显示值、几何值、产品.json 里的期望值和来源）、合规检查.json（按 standards/gb-drawing.yaml）。
画图用 cadkit/drawing.py（制图参数全部来自规则包）；视图从 3D 模型投影，尺寸期望值来自产品参数，出图时反读核对。
退出码：0 通过；1 尺寸自检或合规检查有 error。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build123d import import_step  # noqa: E402

from cadkit.drawing import Drawing, Spec, scale_text  # noqa: E402
from enclosure import inner_parts, load  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

STANDARD = "gb-drawing"
DRAWING_NO = "AIDS-001"


def pick_layout_scale(sp: Spec, L, W, H):
    """主视 + 左视并排、主视 + 俯视上下，右边留标注和序号、下边留技术要求和明细栏。
    先在第一系列里找，放不下或太小再用第二系列（GB/T 14690 "必要时"，合规检查记 info）。"""
    fx0, fy0, fx1, fy1 = sp.frame
    room_w, room_h = (fx1 - fx0) - 175, (fy1 - fy0) - 135
    cands = sorted([s for s in sp.scales_first + sp.scales_second if s <= 1], reverse=True)
    for s in cands:
        if (L + W) * s <= room_w and (H + W) * s <= room_h:
            return s
    return cands[-1]


def draw(params_path: Path, d: Path, want_pdf: bool) -> list[str]:
    t0 = time.perf_counter()
    p = load(params_path)
    user = json.loads(params_path.read_text(encoding="utf-8"))

    def src(key, sub=None):
        """期望值来源：产品.json 里写了的标"产品.json"，没写的是 enclosure.py 的默认值。"""
        given = key in user and (sub is None or (isinstance(user[key], dict) and sub in user[key]))
        name = f"{key}.{sub}" if sub else key
        return f"产品.json: {name}" if given else f"enclosure.py 默认值: {name}（产品.json 未写）"

    up, lo = import_step(str(d / "上壳.step")), import_step(str(d / "下壳.step"))
    info = json.loads((d / "零件信息.json").read_text(encoding="utf-8"))
    L, W, H, t = p["L"], p["W"], p["H"], p["wall"]
    others = inner_parts(p)  # 喇叭单元、按键帽、脚垫（和 3D 装配同一份几何）
    caps = [s for n, _, _, s in others if n.startswith("按键帽")]
    drivers = [s for n, _, _, s in others if n.startswith("喇叭单元")]
    feet = [s for n, _, _, s in others if n == "脚垫"]

    mass = {k: v["mass_g"] / 1000 for k, v in info["parts"].items()}
    dw = Drawing(p.get("name", "外壳") + "（装配图）", d, standard=STANDARD, model=d / "上壳.step",
                 inputs=[(d / "下壳.step", "model"), (params_path, "params"), (d / "零件信息.json", "part_info")],
                 图号=DRAWING_NO, 材料="见明细栏", 质量=f"{sum(mass.values()):.3f}", 设计="AI 出图", 审核="待设计确认",
                 hatch_spacing=1.0)  # 壳体壁薄（图上约 1.3），剖面线间距调小才看得出方向
    sp = dw.spec
    s = pick_layout_scale(sp, L, W, H)
    fx0, fy0, fx1, fy1 = sp.frame
    pg = dw.page("主视图 / 俯视图 / A–A")

    front_o = (fx0 + 34 + L / 2 * s, fy1 - 24 - H * s)              # 主视图：底边中点（左边留两道高度尺寸）
    left_o = (front_o[0] + L / 2 * s + 48 + W / 2 * s, front_o[1])   # 左视（A–A）在主视右边，高平齐；中间放零件序号
    top_o = (front_o[0], front_o[1] - 42 - W / 2 * s)                # 俯视在主视下边，长对正
    asm = [up, lo]

    # ---------------- 主视图 ----------------
    F = pg.view(asm, "front", front_o, s)
    F.no_label = True
    g = p["grille"]
    yf = -W / 2  # 正面
    for gx, _ in g["centers"]:
        F.cross((gx, yf, g["z"]), g["dia"] / 2)
    F.centerline((0, yf, -4 / s), (0, yf, H + 4 / s), ext=0)
    F.dim((-L / 2, yf, 0), (-L / 2, yf, H), offset=-20, expect=H, src=src("H"))
    F.dim((-L / 2, yf, 0), (-L / 2, yf, p["split_z"]), offset=-10, expect=p["split_z"], src=src("split_z"))
    (gl, _), (gr, _) = g["centers"][0], g["centers"][-1]
    if gr != gl:  # 只有一个网孔区时没有间距可标
        F.dim((gl, yf, g["z"]), (gr, yf, g["z"]), offset=(H - g["z"]) * s + 10, expect=gr - gl, src=src("grille", "centers"))
    F.dim((gr, yf, 0), (gr, yf, g["z"]), offset=(g["dia"] / 2) * s + 8, direction="v", expect=g["z"], src=src("grille", "z"))
    # 网孔区：细点画线圆表示孔系分布范围（GB/T 4457.4 孔系分布的中心线）
    for gx, _ in g["centers"]:
        c = F.P((gx, yf, g["z"]))
        pg.msp.add_circle(c, g["dia"] / 2 * s, dxfattribs={"layer": pg.L("center")})
    F.radius((gl, yf, g["z"]), g["dia"] / 2, angle_deg=-45, dia=True, expect=g["dia"], src=src("grille", "dia"))
    # 剖切位置：主视图上画剖切符号 A（剖切面过中间按键 x=0，避开加强筋）
    cut_x = 0.0
    F.cut_mark((cut_x, yf, H + 3 / s), (cut_x, yf, -3 / s), "A", toward=(1, 0, 0))

    # ---------------- 俯视图 ----------------
    dz = H * math.tan(math.radians(p["draft"]))
    per = math.pi * g["hole"] + 0.5
    # 正面有拔模，从上方能看到斜面上网孔的边，挤成粗线；国标画法省略这些细小可见线。
    # 只去掉网孔的曲线边；外轮廓直线被网孔边打断成小段，不能一起删（旧版俯视图前沿缺了一段）
    front_lines = []  # 前沿轮廓线被网孔边打断成的小段：收起来，最后画成一整条

    def keep(e):
        is_line = (e.geom_type.name if hasattr(e.geom_type, "name") else str(e.geom_type)) == "LINE"
        a_, b_ = e.position_at(0), e.position_at(1)
        near_front = max(q.Y for q in (a_, e.position_at(0.5), b_)) < -W / 2 + dz + 0.3
        if is_line and near_front and abs(a_.Y - b_.Y) < 1e-3:
            front_lines.append((min(a_.X, b_.X), max(a_.X, b_.X), a_.Y))
            return False
        return is_line or not (e.length < per and near_front)
    T = pg.view(asm, "top", top_o, s, edge_filter=keep)
    if front_lines:
        yl = min(y for *_, y in front_lines)
        pg.msp.add_line(T.P((min(a for a, *_ in front_lines), yl, H)), T.P((max(b for _, b, _ in front_lines), yl, H)),
                        dxfattribs={"layer": pg.L("thick")})
    T.no_label = True
    T.centerline((-L / 2 - 4 / s, 0, H), (L / 2 + 4 / s, 0, H), ext=0)
    T.centerline((0, -W / 2 - 4 / s, H), (0, W / 2 + 4 / s, H), ext=0)
    bt = p["buttons"]
    for x in bt["xs"]:
        T.cross((x, bt["y"], H), bt["dia"] / 2)
    T.dim((-L / 2, -W / 2, H), (-L / 2, W / 2, H), offset=-10, direction="v", expect=W, src=src("W"))
    T.dim((-L / 2, -W / 2, H), (L / 2, -W / 2, H), offset=-10, expect=L, src=src("L"))
    r = p["corner_r"]
    T.radius((-L / 2 + r, W / 2 - r, H), r, angle_deg=135, expect=r, src=src("corner_r"))
    xs = bt["xs"]
    T.dim((xs[0], bt["y"], H), (xs[1], bt["y"], H), offset=(W / 2 - bt["y"]) * s + 4, expect=xs[1] - xs[0], src=src("buttons", "xs"))
    if len(xs) > 2:
        T.dim((xs[0], bt["y"], H), (xs[-1], bt["y"], H), offset=(W / 2 - bt["y"]) * s + 13, expect=xs[-1] - xs[0], src=src("buttons", "xs"))
    T.dim((xs[-1], 0, H), (xs[-1], bt["y"], H), offset=(L / 2 - xs[-1]) * s + 8, direction="v", expect=bt["y"], src=src("buttons", "y"),
          text_at=(7, -4))
    T.radius((xs[-1], bt["y"], H), bt["dia"] / 2, angle_deg=-60, dia=True, text=f"{len(xs)}×<>", expect=bt["dia"], src=src("buttons", "dia"))

    # ---------------- A–A 全剖左视图（装配：上壳、下壳、按键帽剖开；喇叭单元、脚垫按外形画） ----------------
    feet_kept = [f for f in feet if f.center().X > cut_x]
    A = pg.section([up, lo] + caps, (cut_x, 0, 0), (-1, 0, 0), left_o, s, label="A–A",
                   names=["上壳", "下壳"] + ["按键帽"] * len(caps), uncut=drivers + feet_kept)
    bx, by = L / 2 - p["boss_inset_x"], W / 2 - p["boss_inset_y"]
    for sy in (-1, 1):  # 螺丝柱轴线（在剖切面后面，按外形可见）
        A.centerline((bx, sy * by, -3 / s), (bx, sy * by, H + 3 / s), ext=0)
    A.centerline((0, 0, -3 / s), (0, 0, H + 3 / s), ext=0)
    A.dim((0, W / 2, 0), (0, -W / 2, 0), offset=-12, expect=W, src=src("W"))
    A.dim((bx, by, H * 0.6), (bx, -by, H * 0.6), offset=(H * 0.4) * s + 6, direction="h", expect=2 * by,
          src=f"{src('W')} − 2×{src('boss_inset_y')}")
    yb = -W / 2 + 18  # 顶板厚：在按键孔外侧量（顶板厚 = wall，侧壁因拔模比 wall 略薄，见汇报）
    A.dim((0, yb, H - t), (0, yb, H), offset=0, direction="v", expect=t, src=src("wall"), text_at=(10, 9))
    # 结构说明（引出）
    lip_y = W / 2 - t - p["split_z"] * math.tan(math.radians(p["draft"]))
    ann_x = (W / 2) * s + 18
    A.leader((bx, -by - p["boss_od"] / 2, H * 0.7), f"螺丝柱 Ø{p['boss_od']:g}，自攻底孔 Ø{p['boss_hole_upper']:g}（ST2.2）",
             dx=ann_x - (by + p["boss_od"] / 2) * s, dy=6,
             src=f"{src('boss_od')}；{src('boss_hole_upper')}")
    A.leader((0, -lip_y + p["lip_t"] / 2, p["split_z"] + p["lip_h"] / 2),
             f"止口 {p['lip_t']:g}×{p['lip_h']:g}，单边间隙 {p['lip_gap']:g}", dx=ann_x - (lip_y - p["lip_t"] / 2) * s, dy=8,
             src=f"{src('lip_t')}；{src('lip_h')}；{src('lip_gap')}")
    A.leader((bx, -by - p["boss_od"] / 2, p["wall"] + 2), f"下壳过孔 Ø{p['boss_hole_lower']:g}，沉头 Ø{p['cbore_d']:g}",
             dx=ann_x - (by + p["boss_od"] / 2) * s, dy=4, src=f"{src('boss_hole_lower')}；{src('cbore_d')}")
    # 零件序号：指引线从零件剖面/可见轮廓内引出，序号在 A–A 左边排成一列（按引出点高低排，指引线不交叉）
    def back_wall(z):  # 后壁（图上左边）壁厚中点
        return (0, W / 2 - z * math.tan(math.radians(p["draft"])) - t / 2, z)
    y0 = -W / 2 + t + 0.2  # 喇叭单元贴正面内壁
    tags = [(1, back_wall(H * 0.78)), (2, back_wall(p["split_z"] * 0.45)), (3, (0, bt["y"], H + 1.0)),
            (4, (0, y0 + 6, g["z"] + p["driver"]["dia"] * 0.22))]
    if feet_kept:
        fc = feet_kept[0].center()
        tags.append((6, (fc.X, fc.Y, -0.3)))
    col_x = left_o[0] - W / 2 * s - 16
    ys, last = [], None
    for num, p3 in sorted(tags, key=lambda t_: -A.P(t_[1])[1]):
        y = A.P(p3)[1] + 4
        y = min(y, last - 11) if last is not None else y
        ys.append((num, p3, y))
        last = y
    for num, p3, yb_ in ys:
        a = A.P(p3)
        A.balloon(p3, num, dx=col_x - a[0], dy=yb_ - a[1])

    # ---------------- 技术要求 ----------------
    n_holes = info.get("grille_holes", 0)
    reqs = [f"材料 {p['material']}，主体壁厚 {t:g}，上壳与下壳配合后分模缝均匀，单边间隙 ≤ 0.15。",
            f"外表面光面，侧壁拔模角 {p['draft']:g}°；内部螺丝柱、筋开模前补 0.25° 拔模。",
            "未注圆角 R0.5；未注尺寸公差按 GB/T 1804-m。",
            "外观面不得有缩痕、熔接痕、飞边；网孔通透无堵塞。",
            (f"正面喇叭网：每侧 {n_holes // max(len(g['centers']), 1)} 个" if len(g["centers"]) > 1 else f"正面喇叭网：共 {n_holes} 个")
            + f" Ø{g['hole']:g} 通孔，六角排布，节距 {g['pitch']:g}"
            + ("，跨上下壳分模线。" if g["z"] - g["dia"] / 2 < p["split_z"] < g["z"] + g["dia"] / 2 else "。"),
            f"序号 5 自攻螺丝为标准件，图中未画出，装在 4 个螺丝柱内；",
            "+质量按 ABS 密度估算，单位 kg；尺寸单位 mm。"]
    pg.notes(fx0 + 6, top_o[1] - W / 2 * s - 22, reqs,
             src={1: f"{src('material')}；{src('wall')}；配合间隙 0.15 为工程经验值（未在产品参数里）",
                  2: f"{src('draft')}；0.25° 为塑胶件经验值", 3: "R0.5 为未注圆角约定；GB/T 1804 一般公差",
                  5: f"零件信息.json: grille_holes={n_holes}；{src('grille', 'hole')}；{src('grille', 'pitch')}；{src('grille', 'z')}；{src('split_z')}",
                  6: "零件信息.json: bom 序号 5（4 个）", 7: f"零件信息.json: parts.mass_g；{src('density')}"})

    # ---------------- 明细栏 ----------------
    rows = []
    for b in info.get("bom", []):
        made = str(b["来源"]).startswith("自制")
        unit = mass.get(b["名称"])
        note = {"自制（注塑）": "注塑", "外购（标准件）": "标准件"}.get(str(b["来源"]), str(b["来源"]))  # 备注栏宽 20，写短
        rows.append({"序号": b["序号"], "代号": f"{DRAWING_NO}-{b['序号']:02d}" if made else "", "名称": b["名称"],
                     "数量": b["数量"], "材料": b["材料"],
                     "质量单件": f"{unit:.3f}" if unit is not None else "",
                     "质量总计": f"{unit * b['数量']:.3f}" if unit is not None else "", "备注": note})
    pg.bom(rows, src="零件信息.json: bom、parts.mass_g（体积 × 密度）")

    problems = dw.save(pdf=want_pdf)
    n = sum(len(x.checks) for x in dw.pages)
    if not problems:
        print(f"尺寸自检通过：{n} 条标注显示值与产品参数一致（比例 {scale_text(s)}，用时 {time.perf_counter() - t0:.1f} 秒）")
    print(f"工程图：{d / '工程图.dxf'}；出图证据：{dw.evidence_path}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("params")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    problems = draw(Path(a.params), Path(a.dir), not a.no_pdf)
    if problems:
        print("工程图自检不通过：" + "；".join(problems), file=sys.stderr)
        return 1
    print(f"已导出 工程图.dxf、{'工程图.pdf、' if not a.no_pdf else ''}工程图.png、工程图预览.html、出图证据.json、合规检查.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
