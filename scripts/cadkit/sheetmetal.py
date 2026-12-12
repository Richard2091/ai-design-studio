"""cadkit.sheetmetal：钣金展开、K 因子计算、折弯件/展开板参数化建模与检查清单导出。

所有标准/经验数值从规则包读取（默认 standards/sheet-metal.yaml）：K 因子分段表（bend.k_factor）等；
代码里不写死任何标准或经验数值。

主要能力：
- lookup_k_factor(thickness, inner_radius, pack)：按规则包 bend.k_factor 查 K 因子
- bend_allowance(thickness, inner_radius, angle_deg, k_factor=None, pack="sheet-metal")：
  计算折弯补偿 BA、折弯扣除 BD、外退让 OSSB、内退让 ISSB
- unfold_chain(thickness, segments, bends, ...)：计算多道折弯展开总长、各直边净长、折弯中心线位置并输出统一证据
- SheetPart：由板厚、板宽、各边长度、折弯参数、孔位一键生成：
  1) build_3d()：成型 3D build123d 实体（含折弯圆角与孔）
  2) build_flat()：展开板 3D/2D build123d 实体（含映射到展开面的孔）
  3) bend_lines()：展开图折弯线坐标、方向、角度、内半径（可直接画进 cadkit.drawing）
  4) to_manifest()：直接输出 cadkit.check.sheet_metal() 所需清单 JSON，免手抄
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__, standards
from .errors import InputError
from .evidence import Evidence


def _load_pack(pack: str | Path | standards.Pack) -> standards.Pack:
    return pack if isinstance(pack, standards.Pack) else standards.load(pack)


def lookup_k_factor(thickness: float, inner_radius: float, pack: str | Path | standards.Pack = "sheet-metal") -> tuple[float, bool]:
    """按规则包 bend.k_factor 分段表查 K 因子，返回 (k, assumed=True)。"""
    t, r = float(thickness), float(inner_radius)
    if t <= 0:
        raise InputError(f"板厚必须大于 0，收到 {t}", "给定正数板厚（mm）")
    if r < 0:
        raise InputError(f"折弯内半径不能为负，收到 {r}", "给定非负内半径（mm）")
    pk = _load_pack(pack)
    table = pk.value("bend.k_factor")
    ratio = r / t
    for row in table:
        if ratio <= float(row["r_over_t_max"]):
            return float(row["k"]), True
    return float(table[-1]["k"]), True


def bend_allowance(
    thickness: float,
    inner_radius: float,
    angle_deg: float,
    k_factor: float | None = None,
    pack: str | Path | standards.Pack = "sheet-metal",
) -> dict[str, Any]:
    """计算单道折弯的 BA（折弯补偿）、BD（折弯扣除）、OSSB（外退让）、ISSB（内退让）。

    angle_deg 为板料折过的角度（如 90° 弯取 90，方向符号会被取绝对值）。
    """
    t, r = float(thickness), float(inner_radius)
    ang = abs(float(angle_deg))
    if t <= 0:
        raise InputError(f"板厚必须大于 0，收到 {t}", "给定正数板厚（mm）")
    if r < 0:
        raise InputError(f"折弯内半径不能为负，收到 {r}", "给定非负内半径（mm）")
    if not (0.0 < ang < 180.0):
        raise InputError(f"折弯角度须在 (0, 180)° 之间，收到 {angle_deg}", "输入板料折过的角度，例如 90")
    if k_factor is None:
        k, k_assumed = lookup_k_factor(t, r, pack)
    else:
        k = float(k_factor)
        if not (0.0 < k <= 1.0):
            raise InputError(f"K 因子应在 (0, 1] 之间，收到 {k}", "一般取 0.30~0.50")
        k_assumed = False

    rad = math.radians(ang)
    half_tan = math.tan(rad / 2.0)
    ba = math.pi * (r + k * t) * ang / 180.0
    ossb = (r + t) * half_tan
    issb = r * half_tan
    bd = 2.0 * ossb - ba
    return {
        "thickness": t,
        "inner_radius": r,
        "angle_deg": ang,
        "r_over_t": round(r / t, 4),
        "k_factor": k,
        "k_assumed": k_assumed,
        "ba": ba,
        "bd": bd,
        "ossb": ossb,
        "issb": issb,
    }


def unfold_chain(
    thickness: float,
    segments: list[float],
    bends: list[dict[str, Any]],
    pack: str | Path | standards.Pack = "sheet-metal",
    k_override: float | None = None,
    dimension_mode: str = "outside",
    ev: Evidence | None = None,
) -> dict[str, Any]:
    """计算串联折弯件的展开总长、各段直边净长、各道折弯线位置（写入证据）。

    segments: 各段长度（mm），数量须为 len(bends) + 1。
    bends: [{"id": "B1", "angle": 90, "inner_radius": 1.5, "k_factor": None}, ...]
           angle > 0 表示向上折弯（逆时针），angle < 0 表示向下折弯（顺时针）。
    dimension_mode:
      - "outside"：segments 按外轮廓交点（外形尺寸）给出，直边净长 = seg - 左 OSSB - 右 OSSB，
                   展开总长 = sum(segments) - sum(BD) = sum(flat_segs) + sum(BA)。
      - "tangent"：segments 直接按折弯切线之间的直边净长给出，展开总长 = sum(segments) + sum(BA)。
    """
    t = float(thickness)
    segs = [float(s) for s in segments]
    if len(segs) != len(bends) + 1:
        raise InputError(
            f"边段数（{len(segs)}）必须比折弯数（{len(bends)}）多 1",
            "例如 1 道折弯（L 形）需要 2 段边长，2 道折弯（U 形）需要 3 段边长",
        )
    if dimension_mode not in ("outside", "tangent"):
        raise InputError(f"不支持的 dimension_mode={dimension_mode!r}", "用 'outside' 或 'tangent'")

    pk = _load_pack(pack)
    ev = ev or Evidence("sheetmetal.unfold", __version__)
    ev.d["params"].update({
        "thickness": t,
        "segments": segs,
        "dimension_mode": dimension_mode,
        "pack": pk.id,
        "k_override": k_override,
    })
    ev.measure("板厚", t, "mm", "输入给定")

    bend_calcs = []
    for idx, b in enumerate(bends, 1):
        bid = str(b.get("id", f"B{idx}"))
        ang = float(b.get("angle", 90.0))
        r = float(b["inner_radius"])
        k_in = b.get("k_factor", k_override)
        calc = bend_allowance(t, r, ang, k_factor=k_in, pack=pk)
        calc["id"] = bid
        calc["signed_angle_deg"] = ang
        calc["direction"] = "UP" if ang > 0 else "DOWN"
        bend_calcs.append(calc)
        ev.measure(
            f"折弯 {bid} K 因子",
            calc["k_factor"],
            "",
            ("用户输入" if not calc["k_assumed"] else f"规则包 {pk.id} bend.k_factor（r/t={calc['r_over_t']:g}）"),
            basis="confirmed" if not calc["k_assumed"] else "assumed",
            source={"bend": bid, "rule": "bend.k_factor"},
        )
        ev.measure(
            f"折弯 {bid} 折弯补偿 BA",
            round(calc["ba"], 4),
            "mm",
            f"BA = π·(R + K·T)·A/180（R={r:g}, K={calc['k_factor']:g}, T={t:g}, A={abs(ang):g}°）",
            basis="derived",
            source={"bend": bid, "rule": "bend.allowance.formula"},
        )
        ev.measure(
            f"折弯 {bid} 折弯扣除 BD",
            round(calc["bd"], 4),
            "mm",
            f"BD = 2·OSSB - BA（OSSB={calc['ossb']:.4f}）",
            basis="derived",
            source={"bend": bid},
        )

    flat_segments: list[float] = []
    for i, s in enumerate(segs):
        if dimension_mode == "outside":
            left_sb = bend_calcs[i - 1]["ossb"] if i > 0 else 0.0
            right_sb = bend_calcs[i]["ossb"] if i < len(bend_calcs) else 0.0
            fs = s - left_sb - right_sb
            if fs < -1e-6:
                raise InputError(
                    f"第 {i + 1} 段外形长度 {s:g} mm 小于相邻折弯退让之和 {left_sb + right_sb:.3f} mm",
                    "加长该段翻边或减小折弯内半径",
                )
            flat_segments.append(max(0.0, fs))
        else:
            if s < 0:
                raise InputError(f"第 {i + 1} 段直边长度不能为负：{s}", "给定非负直边长度")
            flat_segments.append(s)

    # 逐段累计展开坐标，给出每段直边起止与每道折弯中心线位置
    cursor = 0.0
    segment_spans = []
    bend_lines = []
    for i, fs in enumerate(flat_segments):
        seg_start = cursor
        seg_end = cursor + fs
        left_sb = bend_calcs[i - 1]["ossb"] if (dimension_mode == "outside" and i > 0) else 0.0
        right_sb = bend_calcs[i]["ossb"] if (dimension_mode == "outside" and i < len(bend_calcs)) else 0.0
        segment_spans.append({
            "index": i,
            "input_length": segs[i],
            "flat_length": round(fs, 4),
            "x_start": round(seg_start, 4),
            "x_end": round(seg_end, 4),
            "left_ossb": round(left_sb, 4),
            "right_ossb": round(right_sb, 4),
        })
        cursor = seg_end
        if i < len(bend_calcs):
            bc = bend_calcs[i]
            b_start = cursor
            b_mid = cursor + bc["ba"] / 2.0
            b_end = cursor + bc["ba"]
            bend_lines.append({
                "id": bc["id"],
                "x_center": round(b_mid, 4),
                "x_tangent_start": round(b_start, 4),
                "x_tangent_end": round(b_end, 4),
                "direction": bc["direction"],
                "angle_deg": bc["angle_deg"],
                "signed_angle_deg": bc["signed_angle_deg"],
                "inner_radius": bc["inner_radius"],
                "k_factor": bc["k_factor"],
                "ba": round(bc["ba"], 4),
                "bd": round(bc["bd"], 4),
                "ossb": round(bc["ossb"], 4),
            })
            cursor = b_end

    flat_length = cursor
    ev.measure(
        "展开总长",
        round(flat_length, 4),
        "mm",
        "各段直边净长之和 + 各道折弯补偿 BA 之和",
        basis="derived",
    )
    ev.d["summary"] = (
        f"板厚 {t:g} mm，{len(bends)} 道折弯，展开总长 {flat_length:.2f} mm"
        + ("（折弯线 x=" + ", ".join(f"{bl['x_center']:.2f}" for bl in bend_lines) + "）" if bend_lines else "")
    )
    ev.d["coverage"] = "串联折弯件中性层展开（BA / BD / K 因子与折弯线定位）"
    result = {
        "thickness": t,
        "dimension_mode": dimension_mode,
        "flat_length": round(flat_length, 4),
        "segments": segment_spans,
        "bends": bend_lines,
        "k_assumed": any(bc["k_assumed"] for bc in bend_calcs),
    }
    ev.d["details"] = result
    return result


@dataclass
class SheetPart:
    """参数化折弯钣金件：同时生成成型 3D 实体、展开板实体、折弯线和工艺检查清单。

    坐标系约定：
    - 成型件：第 0 段底面落在 z=0、从 x=0 沿 +X 延伸；板宽沿 Y 轴对称分布在 [-width/2, +width/2]。
    - 展开件：底面落在 z=0、从 x=0 沿 +X 延伸至 flat_length；板宽沿 Y 轴分布在 [-width/2, +width/2]。
    - 孔定义（holes 列表每项）：
      {"id": "H1", "segment": 0, "pos": 15.0, "y": 0.0, "diameter": 6.0}
      其中 pos 为孔中心沿该段方向的距离（outside 模式下从该段外轮廓起点量起，tangent 模式下从该段直边起点量起）。
    """

    material: str
    thickness: float
    width: float
    segments: list[float]
    bends: list[dict[str, Any]]
    holes: list[dict[str, Any]] = field(default_factory=list)
    pack: str | Path | standards.Pack = "sheet-metal"
    k_override: float | None = None
    dimension_mode: str = "outside"

    def unfold(self, ev: Evidence | None = None) -> dict[str, Any]:
        return unfold_chain(
            self.thickness,
            self.segments,
            self.bends,
            pack=self.pack,
            k_override=self.k_override,
            dimension_mode=self.dimension_mode,
            ev=ev,
        )

    def _profile_frames(self, uf: dict[str, Any]) -> tuple[list[dict[str, Any]], list[tuple], list[tuple]]:
        """计算 2D 截面（X-Z 平面）各段局部坐标系与底/顶轮廓链。"""
        t = float(self.thickness)
        phi = 0.0
        p_bot = (0.0, 0.0)
        p_top = (0.0, t)
        bot_segs: list[tuple] = []
        top_segs: list[tuple] = []
        frames: list[dict[str, Any]] = []

        for i, sp in enumerate(uf["segments"]):
            fs = float(sp["flat_length"])
            ux, uz = math.cos(phi), math.sin(phi)
            nx, nz = -math.sin(phi), math.cos(phi)
            frames.append({
                "index": i,
                "p_bot": p_bot,
                "p_top": p_top,
                "u": (ux, uz),
                "n": (nx, nz),
                "phi": phi,
                "flat_length": fs,
                "left_ossb": float(sp["left_ossb"]),
                "right_ossb": float(sp["right_ossb"]),
                "x_flat_start": float(sp["x_start"]),
            })
            if fs > 1e-9:
                nb = (p_bot[0] + fs * ux, p_bot[1] + fs * uz)
                nt = (p_top[0] + fs * ux, p_top[1] + fs * uz)
                bot_segs.append(("line", p_bot, nb))
                top_segs.append(("line", p_top, nt))
                p_bot, p_top = nb, nt

            if i < len(uf["bends"]):
                b = uf["bends"][i]
                ang_signed = float(b["signed_angle_deg"])
                r = float(b["inner_radius"])
                dphi = math.radians(ang_signed)
                if ang_signed > 0:
                    # 向上折弯（CCW）：top 为内弧 r，bot 为外弧 r + t
                    cx, cz = p_top[0] + r * nx, p_top[1] + r * nz
                    a0 = phi - math.pi / 2.0
                    amid = a0 + dphi / 2.0
                    a1 = a0 + dphi
                    b_mid = (cx + (r + t) * math.cos(amid), cz + (r + t) * math.sin(amid))
                    b_end = (cx + (r + t) * math.cos(a1), cz + (r + t) * math.sin(a1))
                    t_mid = (cx + r * math.cos(amid), cz + r * math.sin(amid))
                    t_end = (cx + r * math.cos(a1), cz + r * math.sin(a1))
                else:
                    # 向下折弯（CW）：bot 为内弧 r，top 为外弧 r + t
                    cx, cz = p_bot[0] - r * nx, p_bot[1] - r * nz
                    a0 = phi + math.pi / 2.0
                    amid = a0 + dphi / 2.0
                    a1 = a0 + dphi
                    b_mid = (cx + r * math.cos(amid), cz + r * math.sin(amid))
                    b_end = (cx + r * math.cos(a1), cz + r * math.sin(a1))
                    t_mid = (cx + (r + t) * math.cos(amid), cz + (r + t) * math.sin(amid))
                    t_end = (cx + (r + t) * math.cos(a1), cz + (r + t) * math.sin(a1))
                bot_segs.append(("arc", p_bot, b_mid, b_end))
                top_segs.append(("arc", p_top, t_mid, t_end))
                p_bot, p_top = b_end, t_end
                phi += dphi

        return frames, bot_segs, top_segs

    def build_3d(self):
        """生成成型 3D build123d Solid（含精确折弯内外圆弧与各段通孔）。"""
        from build123d import Cylinder, Edge, Face, Location, Plane, Wire, extrude

        uf = self.unfold()
        frames, bot_segs, top_segs = self._profile_frames(uf)
        edges = []
        for seg in bot_segs:
            if seg[0] == "line":
                edges.append(Edge.make_line((seg[1][0], 0, seg[1][1]), (seg[2][0], 0, seg[2][1])))
            else:
                edges.append(Edge.make_three_point_arc(
                    (seg[1][0], 0, seg[1][1]), (seg[2][0], 0, seg[2][1]), (seg[3][0], 0, seg[3][1])
                ))
        end_bot = bot_segs[-1][-1]
        end_top = top_segs[-1][-1]
        edges.append(Edge.make_line((end_bot[0], 0, end_bot[1]), (end_top[0], 0, end_top[1])))
        for seg in reversed(top_segs):
            if seg[0] == "line":
                edges.append(Edge.make_line((seg[2][0], 0, seg[2][1]), (seg[1][0], 0, seg[1][1])))
            else:
                edges.append(Edge.make_three_point_arc(
                    (seg[3][0], 0, seg[3][1]), (seg[2][0], 0, seg[2][1]), (seg[1][0], 0, seg[1][1])
                ))
        edges.append(Edge.make_line((0, 0, float(self.thickness)), (0, 0, 0)))

        face = Face(Wire(edges))
        solid = extrude(face, amount=float(self.width) / 2.0, both=True)

        # 在各对应折弯面上垂直打通孔
        t = float(self.thickness)
        for h in self.holes:
            idx = int(h["segment"])
            fr = frames[idx]
            s_flat = float(h["pos"]) - fr["left_ossb"]
            ux, uz = fr["u"]
            nx, nz = fr["n"]
            cx = fr["p_bot"][0] + s_flat * ux + 0.5 * t * nx
            cz = fr["p_bot"][1] + s_flat * uz + 0.5 * t * nz
            cy = float(h.get("y", 0.0))
            pl = Plane(origin=(cx, cy, cz), x_dir=(ux, 0.0, uz), z_dir=(nx, 0.0, nz))
            cyl = Location(pl) * Cylinder(float(h["diameter"]) / 2.0, t + 4.0)
            solid = solid - cyl
        return solid

    def build_flat(self):
        """生成展开板 3D build123d Solid（底面 z=0，长 flat_length，宽 width，含映射到展开面的孔）。"""
        from build123d import Box, Cylinder, Pos

        uf = self.unfold()
        fl = float(uf["flat_length"])
        w = float(self.width)
        t = float(self.thickness)
        blank = Pos(fl / 2.0, 0.0, t / 2.0) * Box(fl, w, t)
        for h in self.holes:
            idx = int(h["segment"])
            sp = uf["segments"][idx]
            s_flat = float(h["pos"]) - float(sp["left_ossb"])
            x = float(sp["x_start"]) + s_flat
            y = float(h.get("y", 0.0))
            blank = blank - Pos(x, y, t / 2.0) * Cylinder(float(h["diameter"]) / 2.0, t + 4.0)
        return blank

    def bend_lines(self) -> list[dict[str, Any]]:
        """返回展开图折弯线信息（x 中心位置、折弯方向 UP/DOWN、角度、内半径）。"""
        return self.unfold()["bends"]

    def to_manifest(self) -> dict[str, Any]:
        """生成 cadkit.check.sheet_metal() 所需的完整清单字典，避免手抄出错。"""
        uf = self.unfold()
        t = float(self.thickness)
        w = float(self.width)
        bends_out = []
        for i, b in enumerate(self.bends):
            bid = str(b.get("id", f"B{i + 1}"))
            # 翻边高度取该折弯两侧较短边（外形尺寸）
            flange = float(b.get("flange", min(self.segments[i], self.segments[i + 1])))
            item: dict[str, Any] = {
                "id": bid,
                "inner_radius": float(b["inner_radius"]),
                "angle": abs(float(b.get("angle", 90.0))),
                "flange": round(flange, 4),
            }
            if "relief" in b and b["relief"] is not None:
                item["relief"] = dict(b["relief"])
            bends_out.append(item)

        # 计算每个孔到最近折弯内侧面、到板边、到同段最近孔的净距
        holes_out = []
        # 先算每个孔在对应段内的局部坐标 (s_flat, y)
        local_holes = []
        for j, h in enumerate(self.holes, 1):
            idx = int(h["segment"])
            sp = uf["segments"][idx]
            s_flat = float(h["pos"]) - float(sp["left_ossb"])
            local_holes.append({
                "id": str(h.get("id", f"H{j}")),
                "segment": idx,
                "s_flat": s_flat,
                "y": float(h.get("y", 0.0)),
                "diameter": float(h["diameter"]),
                "sp": sp,
            })

        for lh in local_holes:
            idx = lh["segment"]
            d = lh["diameter"]
            rad = d / 2.0
            s_flat = lh["s_flat"]
            fs = float(lh["sp"]["flat_length"])
            y = lh["y"]

            # 到板边净距：Y 方向两端总是板边；首段起点、末段终点也是板边
            edge_dists = [w / 2.0 - abs(y) - rad]
            if idx == 0:
                edge_dists.append(s_flat - rad)
            if idx == len(self.segments) - 1:
                edge_dists.append(fs - s_flat - rad)
            to_edge = min(edge_dists)

            # 到相邻折弯内侧面净距 = 孔边到折弯切线距离 + 内半径 r（按规则包 hole.bend_distance.min 量法）
            bend_dists = []
            if idx > 0:
                r_left = float(self.bends[idx - 1]["inner_radius"])
                bid_left = str(self.bends[idx - 1].get("id", f"B{idx}"))
                bend_dists.append((s_flat - rad + r_left, bid_left))
            if idx < len(self.bends):
                r_right = float(self.bends[idx]["inner_radius"])
                bid_right = str(self.bends[idx].get("id", f"B{idx + 1}"))
                bend_dists.append((fs - s_flat - rad + r_right, bid_right))

            entry: dict[str, Any] = {
                "id": lh["id"],
                "diameter": d,
                "to_edge": round(to_edge, 4),
            }
            if bend_dists:
                min_bd, nearest_bid = min(bend_dists, key=lambda x: x[0])
                entry["to_bend"] = round(min_bd, 4)
                entry["bend"] = nearest_bid

            # 同段最近孔净距
            same_seg = [o for o in local_holes if o["segment"] == idx and o["id"] != lh["id"]]
            if same_seg:
                to_hole = min(
                    math.hypot(lh["s_flat"] - o["s_flat"], lh["y"] - o["y"]) - (d + o["diameter"]) / 2.0
                    for o in same_seg
                )
                entry["to_hole"] = round(to_hole, 4)
            holes_out.append(entry)

        return {
            "material": self.material,
            "thickness": t,
            "width": w,
            "flat_length": uf["flat_length"],
            "bends": bends_out,
            "holes": holes_out,
        }
