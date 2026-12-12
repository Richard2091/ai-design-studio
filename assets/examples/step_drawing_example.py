"""示例：Agent 给一个现成零件（STEP）写的出图脚本——带中心孔和两个安装孔的板件。

这不是通用脚本——每个零件都由 Agent 先用测量仪（cadkit.measure：summary / section / ray）量清楚、想好视图和尺寸，再照这个样子写一份自己的。
看点：
  1. 所有数值从模型测量结果算出，每次测量的证据存成 测量_*.json；图上每个数字都带 src="测量_xxx.json 编号"，写进 出图证据.json；
  2. 视图按"每个特征都在能看清它的视图里标一次"来选：外形看主视和俯视，孔深和壁看全剖；
  3. 用户没给的公差、材料写"待确认"，不编造；
  4. 制图参数（图框、字高、线宽、图层、标题栏）全部来自规则包 standards/gb-drawing.yaml，脚本里不写。
用法：python step_drawing_example.py <零件.stp> <输出目录>
没有现成零件时，用 --demo 先生成一块示例板：python step_drawing_example.py --demo <输出目录>
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(HERE))
from cadkit.drawing import Drawing, num  # noqa: E402
from cadkit.evidence import Evidence  # noqa: E402
from cadkit.io import load_step  # noqa: E402
from cadkit.measure import summary  # noqa: E402

if sys.argv[1] == "--demo":
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    from build123d import BuildPart, Box, Hole, Locations, export_step  # noqa: E402
    with BuildPart() as bp:
        Box(60, 40, 10)
        Hole(8)
        with Locations((20, 10, 0), (-20, -10, 0)):
            Hole(3)
    stp = out / "示例板.step"
    export_step(bp.part, str(stp))
else:
    stp, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
part = load_step(stp)


class Ledger:
    """每次测量的证据存成 测量_<名>.json；ref() 返回"文件 编号（名称=值）"，作为图上数字的来源。"""

    def __init__(self):
        self.evs = {}

    def run(self, key, tool, fn, *args, **params):
        ev = Evidence(tool, params=params)
        ev.add_input(stp, "model")
        res = fn(part, *args, ev=ev)
        f = out / f"测量_{key}.json"
        ev.write(f)
        self.evs[key] = (ev, f.name)
        return res

    def ref(self, key, pred, note=""):
        ev, fname = self.evs[key]
        m = next(m for m in ev.d["measurements"] if pred(m))
        return f"{fname} {m['id']}（{m['name']}={m['value']}）" + (f"；{note}" if note else "")


M = Ledger()
S = M.run("summary", "measure.summary", summary)
by_name = lambda s: (lambda m: s in m["name"])  # noqa: E731
L, W, H = S["外形"]["X"], S["外形"]["Y"], S["外形"]["Z"]
bb = part.bounding_box()
x0, x1, y0, y1, z0, z1 = bb.min.X, bb.max.X, bb.min.Y, bb.max.Y, bb.min.Z, bb.max.Z
main = next(g for g in S["主轴回转面"] if g["类型"] == "圆柱")          # 中心孔（主轴圆柱）
holes = sorted(S["孔_非主轴整圈圆柱"], key=lambda h: h["入口中心_轴线与内表面交点"][0])
d_main, d_hole = main["直径"], holes[0]["直径"]
src = {
    "长": M.ref("summary", by_name("外形 X")),
    "宽": M.ref("summary", by_name("外形 Y")),
    "厚": M.ref("summary", by_name("外形 Z")),
    "中心孔": M.ref("summary", by_name(f"主轴圆柱 Ø{d_main:g}")),
    "安装孔": M.ref("summary", by_name(f"孔（面 {holes[0]['面']}）直径")),
}

dw = Drawing("示例板", out, standard="gb-drawing", model=stp, material="unknown",
             图号="EX-PLATE-01", 材料="待确认", 单位="（待填）", 审核="待设计确认")
pg = dw.page("主视图 / 俯视图 / A–A")
s = 2
F = pg.view(part, "front", (120, 215), s, label=None)
F.no_label = True
F.centerline((0, 0, z0), (0, 0, z1))
F.dim((x0, 0, z1), (x1, 0, z1), offset=12, expect=L, src=src["长"])
F.dim((x1, 0, z0), (x1, 0, z1), offset=10, expect=H, src=src["厚"])

T = pg.view(part, "top", (120, 120), s, label=None, hidden=False)
T.no_label = True
T.centerline((x0, 0, z1), (x1, 0, z1))
T.centerline((0, y0, z1), (0, y1, z1))
T.dim((x1, y0, z1), (x1, y1, z1), offset=10, expect=W, src=src["宽"])
T.leader((d_main / 2 * 0.7071, d_main / 2 * 0.7071, z1), f"%%c{num(d_main)}", dx=22, dy=18, src=src["中心孔"])
hx, hy, _ = holes[-1]["入口中心_轴线与内表面交点"]
T.leader((hx + d_hole / 2 * 0.7071, hy + d_hole / 2 * 0.7071, z1), f"{len(holes)}×%%c{num(d_hole)} 通孔", dx=20, dy=14,
         src=src["安装孔"])
T.cut_mark((0, y0 - 3, z1), (0, y1 + 3, z1), "A", toward=(1, 0, 0))

A = pg.section(part, (0, 0, 0), (-1, 0, 0), (300, 215), s, label="A–A")
A.centerline((0, 0, z0), (0, 0, z1))

pg.notes(240, 150, [
    "未注尺寸公差按 GB/T 1804-m。",
    "锐边去毛刺。",
    "材料、表面处理待确认。",
], src={1: "GB/T 1804 一般公差", 2: "通用工艺要求", 3: "用户未提供（待确认）"})
problems = dw.save()
sys.exit(1 if problems else 0)
