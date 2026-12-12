"""示范案例 2：阶梯传动轴（机加工件建模 + 工艺检查 + 国标 A3 工程图含剖视/公差/基准/粗糙度）。

已按第二轮独立审图意见完成全部「必须改」项修正：
- MC-M1：修正 A-A 剖切投射方向（箭头朝右，与展示右侧 Ø30 台阶的剖视图内容一致）
- MC-M2：将键槽朝向主视图观察方向（-Y），主视图直接清晰表达 A 型双圆头键槽全貌
- MC-M3：Ø30 直径改标在 A-A 视图外侧，避免尺寸数字被水平中心线穿过
- MC-M4：调整 A-A 视图键槽宽 6 与留底尺寸 16.5 位置，确保数字按国标朝向标注且不压线
- MC-M5：补齐 A-A 圆形剖视图的水平与竖直中心线
- MC-M6：退刀槽引线避让尺寸线；将 Ra 1.6 标注在 Ø20k6 精密配合轴颈上并统一技术要求标红

用法：python assets/examples/machined_shaft_example.py [--out 输出目录]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from cadkit import check as ck  # noqa: E402
from cadkit import measure  # noqa: E402
from cadkit.drawing import Drawing  # noqa: E402
from cadkit.evidence import Evidence  # noqa: E402
from cadkit.io import export_step  # noqa: E402


def build_shaft_solid():
    """用 build123d 建一根阶梯传动轴（轴线沿 X 轴，x ∈ [0, 120]）：
    - 左轴颈：x ∈ [0, 36]，Ø20（左端倒角 C1.5，根部退刀槽 x ∈ [34, 36] Ø18，平键槽朝 -Y 面向主视图：长 26、宽 6、深 3.5）
    - 中间轴肩：x ∈ [36, 84]，Ø30（长 48）
    - 右轴颈：x ∈ [84, 120]，Ø24（长 36，右端倒角 C1.5，根部退刀槽 x ∈ [84, 86] Ø22）
    """
    from build123d import Axis, Box, Cylinder, Pos, chamfer

    def cyl_x(dia: float, x0: float, x1: float):
        length = x1 - x0
        c = Cylinder(dia / 2.0, length).rotate(Axis.Y, 90.0)
        return Pos((x0 + x1) / 2.0, 0.0, 0.0) * c

    shaft = (
        cyl_x(20.0, 0.0, 34.0)
        + cyl_x(18.0, 34.0, 36.0)
        + cyl_x(30.0, 36.0, 84.0)
        + cyl_x(22.0, 84.0, 86.0)
        + cyl_x(24.0, 86.0, 120.0)
    )

    # 两端外圆倒角 C1.5
    end_edges = [
        e for e in shaft.edges()
        if abs(e.center().X) < 0.01 or abs(e.center().X - 120.0) < 0.01
    ]
    if end_edges:
        shaft = chamfer(end_edges, length=1.5)

    # MC-M2：键槽开在 -Y 侧（面向主视图观察者），主视图直接看清 A 型圆头键槽全貌！
    # Ø20 半径 10，槽深 3.5 -> 槽底面在 y = -6.5，留底至对侧母线 y = +10 为 16.5 mm；槽宽 6 (z ∈ [-3, 3])
    slot_body = Pos(18.0, -8.75, 0.0) * Box(20.0, 4.5, 6.0)
    slot_l = Pos(8.0, -8.75, 0.0) * Cylinder(3.0, 4.5).rotate(Axis.X, 90.0)
    slot_r = Pos(28.0, -8.75, 0.0) * Cylinder(3.0, 4.5).rotate(Axis.X, 90.0)
    shaft = shaft - (slot_body + slot_l + slot_r)
    return shaft


def build_case(out_dir: str | Path, pdf: bool = True) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    solid = build_shaft_solid()
    stp = export_step(solid, out / "阶梯传动轴.stp")

    # 1. 测量总览 + 机加工工艺检查（键槽刀轴沿 -Y）
    ev_sum = Evidence("measure.summary", "0.1.0")
    measure.summary(solid, ev=ev_sum)
    sum_path = ev_sum.write(out / "测量_summary.json")
    ev_rad = ck.min_radius(solid, "cnc-machining", depth=3.5, tool_axis=(0, -1, 0))
    rad_path = ev_rad.write(out / "机加工检查.json")

    # 核算理论重量（45 钢 7.85 g/cm^3）
    mass_kg = round(solid.volume * 7.85e-6, 2)

    # 2. 出国标 A3 工程图：主视（轴线水平，键槽朝前）+ 剖视 A–A + 公差/基准/跳动/粗糙度 + 技术要求
    dw = Drawing(
        "阶梯传动轴",
        out,
        standard="gb-drawing",
        model=stp,
        inputs=[(sum_path, "measure"), (rad_path, "check")],
        material="metal",
        图号="MC-01",
        材料="45",
        重量=f"{mass_kg:.2f}",
        设计="AI 出图",
        审核="待设计确认",
        单位="AI 设计工坊",
    )
    pg = dw.page()
    s = 2.0

    # 主视图（轴线水平）
    F = pg.view(solid, "front", (52, 185), s)
    F.no_label = True
    F.centerline((0, 0, 0), (120, 0, 0))

    # 长度链（下方三阶梯非封闭链：36、48、总长 120）
    F.dim((0, 0, -10), (36, 0, -10), offset=-24, expect=36, src="阶梯传动轴.stp 左轴颈长")
    F.dim((36, 0, -15), (84, 0, -15), offset=-14, expect=48, src="阶梯传动轴.stp 轴肩长")
    F.dim((0, 0, -15), (120, 0, -15), offset=-28, expect=120, src="测量_summary.json 总长")

    # 上方键槽长度与定位
    F.dim((5, 0, 10), (31, 0, 10), offset=14, expect=26, src="阶梯传动轴.stp 键槽长")
    F.dim((0, 0, 10), (5, 0, 10), offset=24, expect=5, src="阶梯传动轴.stp 键槽左距")

    # 直径标注（左 Ø20k6，右 Ø24；Ø30 改标在 A-A 外侧避免压中心线）
    F.dim((0, 0, -10), (0, 0, 10), offset=-14, text="%%c<>", tol="k6", expect=20, src="用户示例 轴承轴颈配合（假设）")
    F.dim((120, 0, -12), (120, 0, 12), offset=14, text="%%c<>", expect=24, src="测量_summary.json 右轴颈外径")

    # 引出说明（MC-M6：完全避让尺寸线）
    F.leader((35, 0, 9), "退刀槽 Ø18×2", dx=10, dy=26, src="阶梯传动轴.stp 左退刀槽")
    F.leader((85, 0, -11), "退刀槽 Ø22×2", dx=16, dy=-26, src="阶梯传动轴.stp 右退刀槽")
    F.leader((0.8, 0, 9.2), "2×C1.5", dx=-12, dy=14, src="阶梯传动轴.stp 端面倒角")

    # 基准 A（Ø30 轴肩）+ 右轴颈圆跳动 0.02 A + 精密轴颈 Ø20k6 粗糙度 Ra 1.6（MC-Q1 精度与粗糙度一致）
    F.datum((60, 0, 15), "A", 方向角=90, src="用户示例 轴线基准", basis="assumed")
    F.gdt((105, 0, 12), "圆跳动", 0.02, 基准=("A",), dx=14, dy=16, src="用户示例 右轴颈跳动", basis="assumed")
    F.roughness((26, 0, 10), "Ra 1.6", 去除材料=True, 方向角=0, src="用户示例 Ø20k6轴颈粗糙度", basis="assumed")
    pg.roughness_default("Ra 3.2", 其余=["Ra 1.6"], 去除材料=True, src="用户示例 未注粗糙度", basis="assumed")

    # MC-M1：剖切箭头朝右 toward=(1, 0, 0)，与从左向右看（eye=(-1,0,0)）看到右侧 Ø30 台阶完全一致！
    F.cut_mark((18, 0, -10), (18, 0, 10), "A", toward=(1, 0, 0))
    A = pg.section(solid, (18, 0, 0), (-1, 0, 0), (350, 185), s, label="A–A")
    # MC-M5：补齐 A–A 圆形剖视图十字中心线
    A.centerline((18, -15, 0), (18, 15, 0))
    A.centerline((18, 0, -15), (18, 0, 15))
    # MC-M3 & MC-M4：A–A 外侧标注键槽宽 6（右侧竖直）、留底 16.5（上方水平）、轴肩 Ø30（下方水平）
    # 注意 eye=(-1,0,0), up=(0,0,1) 时，图纸 +X 对应模型 -Y，故键槽（y=-6.5..-10）在 A–A 右侧！
    A.dim((18, -10, -3), (18, -10, 3), offset=22, expect=6, src="阶梯传动轴.stp 键槽宽")
    A.dim((18, -6.5, 10), (18, 10, 10), offset=22, expect=16.5, src="阶梯传动轴.stp 键槽底至对侧母线")
    A.dim((18, -15, -15), (18, 15, -15), offset=-12, text="%%c<>", expect=30, src="测量_summary.json 轴肩外径")

    # 技术要求（1-based red=(1, 2, 3) 统一标红所有待确认项）
    pg.notes(
        32, 68,
        [
            "材料：45 钢；调质热处理硬度：待确认。",
            "未注线性尺寸公差按 GB/T 1804-m（待确认）；键槽公差及轴肩倒角：待确认。",
            "Ø20k6、圆跳动 0.02 A 及 Ra 1.6/3.2 为示范假设，投产前确认。",
            "锐边倒钝，去除毛刺。",
        ],
        red=(1, 2, 3),
        src="cnc-machining.yaml / 用户示例",
    )

    must = dw.save(pdf=pdf)
    cj = json.loads((out / "合规检查.json").read_text(encoding="utf-8"))
    return {
        "out": str(out),
        "step": str(stp),
        "cnc_errors": [i for i in ev_rad.d["issues"] if i["level"] == "error"],
        "drawing_errors": [i for i in cj["issues"] if i["level"] == "error"],
        "drawing_warnings": [i for i in cj["issues"] if i["level"] == "warning"],
        "save_must_fix": must,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(ROOT / "build" / "case_machined_shaft"))
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    res = build_case(a.out, pdf=not a.no_pdf)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    ok = not res["cnc_errors"] and not res["drawing_errors"] and not res["save_must_fix"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
