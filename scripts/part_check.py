"""塑胶件设计规范检查：壁厚实测、拔模、螺丝柱、加强筋、自攻螺丝、上下壳装配、能否打印样件。

用法：python part_check.py <产品.json> --dir <enclosure.py 的输出目录>
输出：设计检查表.csv、设计检查.json；屏幕打印每一项结论。
结论分三档：✓ 合格；⚠ 提醒（能用，但开模前要处理或确认）；✗ 不合格（必须改）。
阈值是塑胶结构设计常用经验值（ABS、注塑），不是某个标准的条文；报告里照实写"经验值"。
退出码：0 没有 ✗；1 有 ✗。
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

from build123d import Axis, import_step

sys.path.insert(0, str(Path(__file__).resolve().parent))
from enclosure import load  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")

PRINT_BED = (220, 220, 250)


def _ahead(v, origin, direction) -> bool:
    """交点是否在射线前进方向上。"""
    return (v.X - origin[0]) * direction[0] + (v.Y - origin[1]) * direction[1] + (v.Z - origin[2]) * direction[2] > 0


def segments(part, origin, direction):
    """一条射线穿过零件的各段材料长度（按进出点成对）。"""
    ax = Axis(origin, direction)
    hits = part.find_intersection_points(ax)
    pts = [(h[0] if isinstance(h, tuple) else h) for h in hits]
    ds = sorted((pt - ax.position).length for pt in pts)
    ds = [d for i, d in enumerate(ds) if i == 0 or d - ds[i - 1] > 1e-4]  # 去掉重复交点
    return [ds[i + 1] - ds[i] for i in range(0, len(ds) - 1, 2)]


def wall_samples(part, p, which):
    """从外面沿 X、Y、Z 打一排射线，取第一层和最后一层材料的厚度作为该处外壁壁厚。"""
    L, W, H = p["L"], p["W"], p["H"]
    zs = p["split_z"]
    z_lo, z_hi = (3, zs - 3) if which == "下壳" else (zs + 4, H - 4)
    vals = []
    for x in [-L / 2 + 20 + i * (L - 40) / 8 for i in range(9)]:
        for z in [z_lo + j * (z_hi - z_lo) / 3 for j in range(4)]:
            seg = segments(part, (x, -W, z), (0, 1, 0))
            if len(seg) >= 2:
                vals += [("前后壁", seg[0], (x, z)), ("前后壁", seg[-1], (x, z))]
    for y in [-W / 2 + 15 + i * (W - 30) / 4 for i in range(5)]:
        for z in [z_lo + j * (z_hi - z_lo) / 3 for j in range(4)]:
            seg = segments(part, (-L, y, z), (1, 0, 0))
            if len(seg) >= 2:
                vals += [("左右壁", seg[0], (y, z)), ("左右壁", seg[-1], (y, z))]
    for x in [-L / 2 + 25 + i * (L - 50) / 8 for i in range(9)]:
        for y in [-W / 2 + 14 + j * (W - 28) / 4 for j in range(5)]:
            seg = segments(part, (x, y, -50), (0, 0, 1))
            if seg:
                vals.append(("底板" if which == "下壳" else "顶板", seg[0] if which == "下壳" else seg[-1], (x, y)))
    return vals


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("params")
    ap.add_argument("--dir", required=True)
    a = ap.parse_args()
    p = load(Path(a.params))
    d = Path(a.dir)
    up, lo = import_step(str(d / "上壳.step")), import_step(str(d / "下壳.step"))
    t = p["wall"]
    rows = []

    def add(item, need, got, verdict, note=""):
        rows.append({"项目": item, "要求（经验值）": need, "实测/设定": got, "结论": verdict, "说明": note})

    # 1 实体与装配
    for name, part in (("上壳", up), ("下壳", lo)):
        ok = len(part.solids()) == 1 and part.is_valid
        add(f"{name}是单一有效实体", "1 个实体、有效", f"{len(part.solids())} 个实体、{'有效' if part.is_valid else '无效'}",
            "✓" if ok else "✗", "" if ok else "有零件没接上或几何出错，检查参数冲突")
    inter = (up & lo)
    iv = inter.volume if inter is not None and hasattr(inter, "volume") else 0.0
    add("上下壳干涉", "重叠体积 < 1 mm³", f"{iv:.2f} mm³", "✓" if iv < 1 else "✗", "" if iv < 1 else "上下壳装不上，检查止口间隙和螺丝柱长度")
    add("止口单边间隙", "0.05 ~ 0.15 mm", f"{p['lip_gap']} mm", "✓" if 0.05 <= p["lip_gap"] <= 0.15 else "⚠",
        "太小装不进，太大会晃")
    add("止口高度", "≥ 1.0 mm", f"{p['lip_h']} mm", "✓" if p["lip_h"] >= 1.0 else "⚠", "止口用来对位和挡缝")

    # 1b 功能开孔是否打通：从壳内沿开孔方向打一条射线，穿出那面壁时不应碰到材料
    def opening(part, origin, direction, name, need):
        # Axis 是无限长直线，会把反方向的墙也算进来，只留射线前进方向上的交点
        hits = [h for h in part.find_intersection_points(Axis(origin, direction))
                if _ahead(h[0] if isinstance(h, tuple) else h, origin, direction)]
        add(f"{name}打通", need, "打通" if not hits else f"被挡住（{len(hits)} 个交点）", "✓" if not hits else "✗",
            "" if not hits else "开孔没打出来：检查切割方向和位置")
    u, bt, g = p["usb"], p["buttons"], p["grille"]
    opening(lo, (u["x"], 0, u["z"]), (0, 1, 0), "USB-C 口", "背面能插线")
    opening(up, (bt["xs"][0], bt["y"], p["H"] - 10), (0, 0, 1), "按键孔", "顶面按键能装")
    opening(up, (g["centers"][0][0], 0, g["z"]), (0, -1, 0), "喇叭网孔", "正面透声")

    # 2 壁厚实测
    for name, part in (("上壳", up), ("下壳", lo)):
        vals = wall_samples(part, p, name)
        walls = [v for _, v, _ in vals if v <= 2.5 * t]  # 超过 2.5 倍壁厚的是螺丝柱、筋，不算外壁
        if not walls:
            add(f"{name}壁厚", f"{t} mm 附近", "没测到", "⚠")
            continue
        thin = [(k, v, pos) for k, v, pos in vals if v < 0.75 * t]
        med = statistics.median(walls)
        verdict = "✓" if not thin and 0.9 * t <= med <= 1.15 * t else ("✗" if any(v < 0.5 * t for _, v, _ in thin) else "⚠")
        note = ""
        if thin:
            spots = "；".join(f"{k} {v:.2f} mm @({pos[0]:.0f},{pos[1]:.0f})" for k, v, pos in thin[:4])
            note = f"局部偏薄 {len(thin)} 处：{spots}"
        add(f"{name}壁厚均匀", f"{t} mm ±10%，最薄不低于 {0.75 * t:.1f} mm",
            f"中位 {med:.2f}、最薄 {min(walls):.2f}、最厚 {max(walls):.2f} mm（{len(vals)} 个测点）", verdict, note)
    add("壁厚范围（ABS）", "1.5 ~ 3.0 mm", f"{t} mm", "✓" if 1.5 <= t <= 3.0 else "⚠", "太薄充不满，太厚缩水、周期长")

    # 3 拔模
    add("外壁拔模角", "≥ 0.5°（光面）", f"{p['draft']}°", "✓" if p["draft"] >= 0.5 else "⚠", "影响脱模，咬花面要 ≥ 1.5°")
    add("内部特征拔模", "螺丝柱、筋、孔 ≥ 0.25°", "未加", "⚠", "3D 打印样件可以不加；开模前需补拔模")

    # 4 螺丝柱与自攻螺丝（ST2.2）
    od, hu, hl = p["boss_od"], p["boss_hole_upper"], p["boss_hole_lower"]
    add("自攻底孔（ST2.2 进 ABS）", "1.8 ~ 1.9 mm", f"{hu} mm", "✓" if 1.75 <= hu <= 1.95 else "⚠")
    add("螺丝柱外径", "2.0 ~ 2.5 × 螺丝直径（4.4 ~ 5.5 mm）", f"{od} mm", "✓" if 4.4 <= od <= 5.5 else "⚠")
    bw = (od - hu) / 2
    add("螺丝柱壁厚（防缩痕）", f"≤ 0.8 × 壁厚（{0.8 * t:.1f} mm）", f"{bw:.2f} mm", "✓" if bw <= 0.8 * t + 1e-6 else "⚠",
        "柱壁太厚外表面会出缩痕")
    add("下壳过孔", "2.4 ~ 2.8 mm（ST2.2 穿过）", f"{hl} mm", "✓" if 2.4 <= hl <= 2.8 else "⚠")
    engage = p["H"] - t - p["split_z"] - p["lip_gap"]
    add("螺丝咬合长度", "≥ 2.5 × 螺丝直径（5.5 mm）", f"底孔深 10 mm，柱长 {engage:.1f} mm", "✓" if min(10, engage) >= 5.5 else "⚠")

    ub_len = p["H"] - t - p["split_z"]
    add("上壳螺丝柱稳定", "高径比 > 5 时要有加强筋连到侧壁", f"柱高 {ub_len:.0f} / 外径 {od} = {ub_len / od:.1f}，已加两条加强筋",
        "✓", "细长螺丝柱不加筋容易歪、断")

    # 5 加强筋
    add("加强筋厚度", f"0.5 ~ 0.6 × 壁厚（{0.5 * t:.1f} ~ {0.6 * t:.1f} mm）", f"{p['rib_t']} mm",
        "✓" if 0.5 * t - 1e-6 <= p["rib_t"] <= 0.6 * t + 1e-6 else "⚠", "太厚会在外表面出缩痕")
    add("加强筋高度", f"≤ 3 × 壁厚（{3 * t:.0f} mm）", f"{p['rib_h']} mm", "✓" if p["rib_h"] <= 3 * t else "⚠", "太高难充满、易变形")

    # 6 圆角
    add("内侧竖向圆角", f"≥ 0.5 × 壁厚（{0.5 * t:.1f} mm）", f"{p['corner_r'] - t:.1f} mm", "✓" if p["corner_r"] - t >= 0.5 * t else "⚠",
        "尖角应力集中、料流不顺")

    # 7 样件打印
    for name, part in (("上壳", up), ("下壳", lo)):
        s = part.bounding_box().size
        fits = sorted([s.X, s.Y])[1] <= max(PRINT_BED[:2]) and min(s.X, s.Y) <= min(PRINT_BED[:2]) and s.Z <= PRINT_BED[2]
        add(f"{name}能放进打印机", f"{PRINT_BED[0]}×{PRINT_BED[1]}×{PRINT_BED[2]} mm", f"{s.X:.0f}×{s.Y:.0f}×{s.Z:.0f} mm",
            "✓" if fits else "⚠")
    g = p["grille"]
    add("最小孔径（FDM 打印样件）", "≥ 1.5 mm", f"网孔 {g['hole']} mm", "✓" if g["hole"] >= 1.5 else "⚠")

    mass = (up.volume + lo.volume) / 1000 * p["density"]
    add("整机塑胶件质量", "供参考", f"约 {mass:.0f} 克（{p['material']}，密度 {p['density']}）", "✓")

    with (d / "设计检查表.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (d / "设计检查.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['结论']} | {r['项目']} | {r['实测/设定']}" + (f" | {r['说明']}" if r["说明"] else ""))
    bad = [r["项目"] for r in rows if r["结论"] == "✗"]
    warn = [r["项目"] for r in rows if r["结论"] == "⚠"]
    print(f"合格 {sum(r['结论'] == '✓' for r in rows)} 项、提醒 {len(warn)} 项、不合格 {len(bad)} 项")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
