"""cadkit.check + 五个工艺规则包：现场造"合规件"（零 error、零 warning）和"各违反一条的坏件"（必须报出对应规则 id，
且不多报别的 error/warning），证明不漏报、不误报。另用蓝牙音箱参数现场建上下壳，核对几个已知事实。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from cadkit_test_parts import zh_dir  # noqa: F401

from cadkit import check, standards
from cadkit.errors import InputError, UnsupportedError

PACKS = ("injection-molding", "sheet-metal", "cnc-machining", "additive-print", "interior-layout")


def codes(ev, levels=("error", "warning")) -> set[str]:
    return {i["code"] for i in ev.to_dict()["issues"] if i["level"] in levels}


def assert_evidence(ev):
    d = ev.to_dict()
    assert d["summary"] and d["coverage"]
    for m in d["measurements"]:
        assert m["method"] and m["basis"] in ("confirmed", "derived", "assumed", "pending")
    for i in d["issues"]:
        assert i["code"] and i["rule"] and i["next_step"], i
    return d


# ---------------------------------------------------------------- 规则包
@pytest.mark.parametrize("name", PACKS + ("gb-drawing",))
def test_packs_load(name):
    p = standards.load(name, reload=True)
    assert p.id == name and p.rules
    for r in p.rules.values():
        assert r.get("basis", "standard") in standards.BASES
        if r.get("by"):
            assert isinstance(r["value"], dict), r["id"]


def test_pack_auto_rules_present():
    want = {
        "injection-molding": ["wall.nominal", "wall.uniformity", "draft.min", "undercut.none", "radius.inner.min", "rib.thickness",
                              "rib.height.max", "boss.od", "boss.wall.max", "hole.edge_distance.min", "hole.spacing.min",
                              "hole.depth_ratio.max", "lip.gap"],
        "sheet-metal": ["sheet.thickness.series", "bend.radius.min", "bend.k_factor", "bend.flange.min", "hole.bend_distance.min",
                        "hole.edge_distance.min", "hole.spacing.min", "hole.diameter.min", "bend.relief.min"],
        "cnc-machining": ["wall.min", "radius.inner.min", "hole.depth_ratio.max", "hole.diameter.min"],
        "additive-print": ["wall.min", "overhang.max_angle", "hole.diameter.min", "pin.diameter.min", "clearance.assembly", "build.volume"],
        "interior-layout": ["aisle.main.min_width", "aisle.secondary.min_width", "door.clear_width.min", "accessible.route.min_width",
                            "accessible.turning.diameter", "seating.table_spacing.min"],
    }
    for name, ids in want.items():
        p = standards.load(name)
        for rid in ids:
            assert p.auto(rid), f"{name}:{rid}"


def test_limit_spec():
    assert check.limit(2.5)[0] == 2.5
    assert check.limit({"per_thickness": 2, "per_radius": 1}, t=1.5, r=2)[0] == pytest.approx(5.0)
    assert check.limit({"per_thickness": 1, "at_least": 1.0}, t=0.5)[0] == 1.0
    v, f, miss = check.limit({"max_of": [{"per_thickness": 2}, {"per_diameter": 2}]}, t=3, D=2)
    assert v == 6 and "max(" in f and not miss
    v, f, miss = check.limit({"per_depth": 0.333, "at_least": 0.8})
    assert v == 0.8 and miss  # 不知道深度时取下限，并说明缺了什么
    with pytest.raises(InputError):
        check.limit({"per_thickness": 2})


def test_pick_by_table():
    p = standards.load("injection-molding")
    v, k, assumed = check.pick(p, "wall.nominal", "abs")
    assert k == "ABS" and len(v) == 2 and not assumed
    with pytest.raises(UnsupportedError):
        check.pick(p, "wall.nominal", "PEEK")
    with pytest.raises(InputError):
        check.pick(p, "wall.nominal", None)
    lay = standards.load("interior-layout")
    _v, k, assumed = check.pick(lay, "aisle.main.min_width", None)
    assert k == "default" and assumed


# ---------------------------------------------------------------- 注塑：壁厚 / 拔模 / 圆角
def cup(wall=2.0, taper=2.5, fillet_r=4.0, L=60.0, W=40.0, H=25.0, r=8.0, side_hole=False):
    """开口朝上的锥度杯：外形向上张开 taper°，底边外圆角 fillet_r，抽壳壁厚 wall（内圆角 = fillet_r − wall）。"""
    from build123d import Axis, Cylinder, Pos, RectangleRounded, Rot, extrude, fillet, offset
    body = extrude(RectangleRounded(L, W, r), amount=H, taper=-taper)
    if fillet_r:
        body = fillet(body.edges().group_by(Axis.Z)[0], fillet_r)
    top = body.faces().sort_by(Axis.Z)[-1]
    part = offset(body, amount=-wall, openings=top)
    if side_hole:
        part = part - Pos(L / 2, 0, H / 2) * Rot(0, 90, 0) * Cylinder(2.0, 10)
    return part


@pytest.fixture(scope="module")
def good_cup():
    return cup()


def test_wall_ok(good_cup):
    ev = check.wall_thickness(good_cup, "injection-molding", material="ABS", samples=300)
    d = assert_evidence(ev)
    assert codes(ev) == set()
    med = next(m for m in d["measurements"] if m["name"] == "壁厚中位数")
    assert med["value"] == pytest.approx(2.0, abs=0.01)


def test_wall_thin():
    ev = check.wall_thickness(cup(wall=0.8), "injection-molding", material="ABS", samples=300)
    assert codes(ev) == {"wall.nominal"}
    assert ev.to_dict()["status"] == "issues"


def test_wall_unsupported_material(good_cup):
    with pytest.raises(UnsupportedError):
        check.wall_thickness(good_cup, "injection-molding", material="PEEK", samples=100)


def test_draft_ok(good_cup):
    ev = check.draft(good_cup, (0, 0, 1), "injection-molding")
    assert_evidence(ev)
    assert codes(ev) == set()


def test_draft_zero():
    ev = check.draft(cup(taper=0), (0, 0, 1), "injection-molding")
    assert codes(ev) == {"draft.min"}


def test_draft_texture_needs_more(good_cup):
    # 光面下限 1.0° 够了；纹深 0.05 mm 要再加 2×per_texture_step=3°，要求 4°，2.5° 的杯就不够
    ev = check.draft(good_cup, (0, 0, 1), "injection-molding", texture_depth=0.05)
    assert codes(ev) == {"draft.min"}


def test_undercut_side_hole():
    ev = check.draft(cup(side_hole=True), (0, 0, 1), "injection-molding")
    # 侧孔：孔壁平行于开模方向（拔模不足）且上下都被挡住（倒扣）
    assert codes(ev) == {"draft.min", "undercut.none"}
    uc = next(i for i in ev.to_dict()["issues"] if i["code"] == "undercut.none")
    assert all(e["type"] == "CYLINDER" for e in uc["where"]["examples"])


def test_radius_ok(good_cup):
    ev = check.min_radius(good_cup, "injection-molding", wall=2.0)
    assert_evidence(ev)
    assert codes(ev) == set()  # 杯口外棱是尖的，radius.outer.min 只给 info


def test_radius_sharp_inner():
    ev = check.min_radius(cup(fillet_r=0), "injection-molding", wall=2.0)
    assert codes(ev) == {"radius.inner.min"}


def test_radius_needs_wall(good_cup):
    with pytest.raises(InputError):
        check.min_radius(good_cup, "injection-molding")


# ---------------------------------------------------------------- 孔、螺丝柱
def plate(holes=(), L=60.0, W=40.0, T=3.0):
    from build123d import Align, Box, Cylinder, Pos
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    p = Box(L, W, T, align=lo)
    for x, y, d in holes:
        p = p - Pos(x, y, -1) * Cylinder(d / 2, T + 2, align=lo)
    return p


def test_holes_ok():
    ev = check.holes(plate([(0, 0, 4.0)]), "injection-molding", thickness=3.0)
    d = assert_evidence(ev)
    assert codes(ev) == set()
    h = d["details"]["孔"][0]
    assert h["D"] == pytest.approx(4.0) and h["through"] and h["edge_distance"] == pytest.approx(18.0, abs=0.05)


def test_hole_near_edge():
    ev = check.holes(plate([(25.0, 0, 4.0)]), "injection-molding", thickness=3.0)  # 孔边离板边 3 mm，要求 max(2t, 2D) = 8
    assert codes(ev) == {"hole.edge_distance.min"}
    it = ev.to_dict()["issues"][0]
    assert it["where"]["examples"][0]["value"] == pytest.approx(3.0, abs=0.05)


def test_holes_too_close():
    ev = check.holes(plate([(-3.5, 0, 4.0), (3.5, 0, 4.0)]), "injection-molding", thickness=3.0)  # 孔边距 3 mm
    assert codes(ev) == {"hole.spacing.min"}


def test_hole_deep_blind():
    from build123d import Align, Box, Cylinder, Pos
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    blk = Box(20, 20, 20, align=lo) - Pos(0, 0, 10) * Cylinder(1.0, 11, align=lo)  # Ø2 深 10 的盲孔
    ev = check.holes(blk, "injection-molding", thickness=3.0)
    assert codes(ev) == {"hole.depth_ratio.max"}
    assert ev.to_dict()["details"]["孔"][0]["through"] is False
    ev2 = check.holes(blk, "cnc-machining")  # 机加工允许 4×D，5×D 也超
    assert codes(ev2) == {"hole.depth_ratio.max"}


def test_boss_thin_od():
    from build123d import Align, Box, Cylinder, Pos
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    part = Box(60, 40, 3, align=lo) + Pos(0, 0, 3) * Cylinder(2.0, 6, align=lo)  # 外径 4
    part = part - Pos(0, 0, 5) * Cylinder(1.25, 5, align=lo)  # 孔径 2.5，深 4
    ev = check.holes(part, "injection-molding", thickness=3.0)
    d = ev.to_dict()
    assert codes(ev) == {"boss.od"}  # 外径 4 < 2 × 2.5
    assert d["details"]["孔"][0]["boss_od"] == pytest.approx(4.0)


def test_cnc_pocket_corner():
    from build123d import Align, Axis, Box, Pos, fillet
    lo = (Align.CENTER, Align.CENTER, Align.MIN)

    def pocket(r):
        cut = Pos(0, 0, 10) * Box(20, 20, 10, align=lo)
        if r:
            cut = fillet(cut.edges().filter_by(Axis.Z), r)
        return Box(40, 40, 20, align=lo) - cut

    # 竖直内角要 ≥ max(深度/3, 0.8) = 3.33；底面与侧壁的交线（与刀轴垂直）不算
    assert codes(check.min_radius(pocket(4.0), "cnc-machining", depth=10, tool_axis=(0, 0, 1))) == set()
    ev = check.min_radius(pocket(3.0), "cnc-machining", depth=10, tool_axis=(0, 0, 1))
    assert codes(ev) == {"radius.inner.min"}
    ev = check.min_radius(pocket(0), "cnc-machining", depth=10, tool_axis=(0, 0, 1))
    assert codes(ev) == {"radius.inner.min"}
    assert ev.to_dict()["issues"][0]["message"].startswith("4 条内凹尖棱")


# ---------------------------------------------------------------- 注塑特征清单
GOOD_MOLD = {"material": "ABS", "wall": 2.0, "ribs": [{"id": "R1", "thickness": 1.0, "height": 5.0}],
             "bosses": [{"id": "B1", "od": 4.6, "hole": 2.2}], "lip": {"gap": 0.08}}


def test_molding_features_ok():
    ev = check.molding_features(GOOD_MOLD, "injection-molding")
    assert_evidence(ev)
    assert codes(ev) == set()


@pytest.mark.parametrize("patch,code", [
    ({"ribs": [{"id": "R1", "thickness": 1.6, "height": 5.0}]}, "rib.thickness"),
    ({"ribs": [{"id": "R1", "thickness": 1.0, "height": 8.0}]}, "rib.height.max"),
    ({"bosses": [{"id": "B1", "od": 6.0, "hole": 2.2}]}, "boss.wall.max"),
    ({"bosses": [{"id": "B1", "od": 4.0, "hole": 2.2}]}, "boss.od"),
    ({"lip": {"gap": 0.3}}, "lip.gap"),
    ({"wall": 5.0, "ribs": [], "bosses": []}, "wall.nominal"),
])
def test_molding_features_bad(patch, code):
    ev = check.molding_features({**GOOD_MOLD, **patch}, "injection-molding")
    assert codes(ev) == {code}


# ---------------------------------------------------------------- 钣金
GOOD_SHEET = {"material": "SPCC", "thickness": 1.5,
              "bends": [{"id": "B1", "inner_radius": 1.5, "angle": 90, "flange": 10.0, "relief": {"width": 3.0, "depth": 5.0}}],
              "holes": [{"id": "H1", "diameter": 3.0, "to_bend": 8.0, "to_edge": 5.0, "to_hole": 6.0, "bend": "B1"}]}


def test_sheet_ok():
    ev = check.sheet_metal(GOOD_SHEET, "sheet-metal")
    d = assert_evidence(ev)
    assert codes(ev) == set()
    ba = next(m for m in d["measurements"] if "折弯补偿" in m["name"])
    assert ba["basis"] == "derived" and ba["value"] > 0


def _sheet(**kw):
    info = json.loads(json.dumps(GOOD_SHEET))
    for k, v in kw.items():
        tgt, key = k.split("__")
        (info[tgt][0] if tgt in ("bends", "holes") else info)[key] = v
    return info


@pytest.mark.parametrize("kw,code", [
    ({"bends__inner_radius": 0.5}, "bend.radius.min"),       # SPCC 要 ≥ 1.0t = 1.5
    ({"bends__flange": 4.0}, "bend.flange.min"),             # 要 ≥ 4t = 6
    ({"holes__to_bend": 3.0}, "hole.bend_distance.min"),     # 要 ≥ 2.5t + r = 5.25
    ({"holes__to_edge": 2.0}, "hole.edge_distance.min"),     # 要 ≥ max(2t, 1.575) = 3
    ({"holes__to_hole": 2.0}, "hole.spacing.min"),           # 要 ≥ 2t = 3
    ({"holes__diameter": 1.2}, "hole.diameter.min"),         # 要 ≥ max(t, 1.0) = 1.5
    ({"bends__relief": {"width": 1.0, "depth": 5.0}}, "bend.relief.min"),
    ({"info__thickness": 1.7}, "sheet.thickness.series"),
])
def test_sheet_bad(kw, code):
    if "info__thickness" in kw:
        info = {**GOOD_SHEET, "thickness": kw["info__thickness"]}
        info = json.loads(json.dumps(info))
        # 板厚变了，其余距离按新板厚仍合规
        info["bends"][0].update(inner_radius=1.7, flange=12.0, relief={"width": 3.0, "depth": 6.0})
        info["holes"][0].update(diameter=3.0, to_bend=9.0, to_edge=5.0, to_hole=6.0)
    else:
        info = _sheet(**kw)
    assert codes(check.sheet_metal(info, "sheet-metal")) == {code}


def test_sheet_unsupported_material():
    with pytest.raises(UnsupportedError):
        check.sheet_metal({**GOOD_SHEET, "material": "Ti6Al4V"}, "sheet-metal")


# ---------------------------------------------------------------- 3D 打印
def test_print_ok():
    from build123d import Align, Box
    ev = check.printability(Box(30, 30, 20, align=(Align.CENTER, Align.CENTER, Align.MIN)), "additive-print",
                            process="fdm", printer="bambu_x1c", samples=200)
    assert_evidence(ev)
    assert codes(ev) == set()


def test_print_overhang():
    from build123d import Align, Box, Pos
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    mushroom = Box(10, 10, 20, align=lo) + Pos(0, 0, 20) * Box(40, 40, 4, align=lo)  # 伞盖下面是朝下的水平面
    ev = check.printability(mushroom, "additive-print", process="fdm", printer="bambu_x1c", samples=200)
    assert codes(ev) == {"overhang.max_angle"}
    # 倒过来放（伞盖贴平台）就不用支撑
    ev2 = check.printability(mushroom, "additive-print", process="fdm", printer="bambu_x1c", up=(0, 0, -1), samples=200)
    assert codes(ev2) == set()


def test_print_too_big():
    from build123d import Align, Box
    ev = check.printability(Box(300, 30, 20, align=(Align.CENTER, Align.CENTER, Align.MIN)), "additive-print",
                            process="fdm", printer="bambu_a1_mini", samples=200)
    assert codes(ev) == {"build.volume"}


def test_print_thin_fin():
    from build123d import Align, Box, Pos
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    part = Box(30, 30, 10, align=lo) + Pos(0, 0, 10) * Box(0.6, 20, 15, align=lo)
    ev = check.printability(part, "additive-print", process="fdm", samples=600)
    assert codes(ev) == {"wall.min"}


def test_print_small_hole():
    ev = check.printability(plate([(0, 0, 1.5)]), "additive-print", process="fdm", samples=200)
    assert codes(ev) == {"hole.diameter.min"}


def test_print_mesh_input(zh_dir):
    from build123d import Align, Box
    from cadkit.io import export_stl, load_mesh
    p = export_stl(Box(30, 30, 20, align=(Align.CENTER, Align.CENTER, Align.MIN)), zh_dir / "打印块.stl")
    ev = check.printability(load_mesh(p), "additive-print", process="sla", samples=200)
    d = ev.to_dict()
    assert codes(ev) == set() and "网格没有圆柱面信息" in d["coverage"]


def test_print_unsupported_process():
    from build123d import Box
    with pytest.raises(UnsupportedError):
        check.printability(Box(10, 10, 10), "additive-print", process="sls", samples=100)


# ---------------------------------------------------------------- 装配
def test_interference_and_clearance():
    from build123d import Box, Pos
    a = Box(10, 10, 10)
    assert codes(check.interference([a, Pos(9, 0, 0) * Box(10, 10, 10)])) == {"assembly.interference"}
    assert codes(check.interference([a, Pos(10.2, 0, 0) * Box(10, 10, 10)])) == set()
    ev = check.clearance([a, Pos(10.2, 0, 0) * Box(10, 10, 10)], pack="additive-print", key="fdm")  # 0.2 < 0.5
    assert codes(ev) == {"clearance.assembly"}
    assert codes(check.clearance([a, Pos(11, 0, 0) * Box(10, 10, 10)], pack="additive-print", key="fdm")) == set()
    assert codes(check.clearance([a, Pos(10.2, 0, 0) * Box(10, 10, 10)], min_gap=0.1)) == set()


# ---------------------------------------------------------------- 布局通道
def layout(furniture, w=8000, d=6000, door_w=1000, venue="food"):
    return {"room": {"w": w, "d": d, "wall": 120}, "door": {"wall": "south", "offset": w / 2 - door_w / 2, "width": door_w},
            "venue": venue, "furniture": furniture}


COUNTER = {"name": "吧台", "type": "bar_counter", "x": 2500, "y": 5400, "w": 3000, "d": 600}
TABLES = [{"name": "桌1", "type": "table_square", "x": 800, "y": 2000, "w": 800, "d": 800},
          {"name": "桌2", "type": "table_square", "x": 6400, "y": 2000, "w": 800, "d": 800}]


def test_layout_ok():
    ev = check.layout_aisles(layout([COUNTER] + TABLES), "interior-layout")
    d = assert_evidence(ev)
    assert codes(ev) == set()
    w = {m["source"]["target"]: m["value"] for m in d["measurements"] if m["name"].startswith("到 ")}
    assert w["吧台"] >= 1450


def test_layout_narrow_main():
    walls = [{"name": "隔断左", "type": "partition", "x": 0, "y": 3000, "w": 3600, "d": 100},
             {"name": "隔断右", "type": "partition", "x": 4400, "y": 3000, "w": 3600, "d": 100}]  # 中间留 800
    ev = check.layout_aisles(layout([COUNTER] + walls), "interior-layout")
    got = codes(ev)
    assert "aisle.main.min_width" in got and got <= {"aisle.main.min_width", "accessible.route.min_width"}
    it = next(i for i in ev.to_dict()["issues"] if i["code"] == "aisle.main.min_width")
    assert abs(it["where"]["width"] - 800) <= 40 and set(it["where"]["between"]) == {"隔断左", "隔断右"}


def test_layout_table_spacing():
    t = [{"name": "桌1", "type": "table_square", "x": 2000, "y": 2000, "w": 800, "d": 800},
         {"name": "桌2", "type": "table_square", "x": 3800, "y": 2000, "w": 800, "d": 800}]  # 桌边净距 1000
    assert codes(check.layout_aisles(layout([COUNTER] + t), "interior-layout")) == {"seating.table_spacing.min"}


def test_layout_narrow_door():
    assert codes(check.layout_aisles(layout([COUNTER] + TABLES, door_w=800), "interior-layout")) == {"door.clear_width.min"}


def test_layout_example_fails_as_documented():
    ex = Path(check.__file__).resolve().parents[2] / "assets" / "layout_example.json"
    ev = check.layout_aisles(ex, "interior-layout", venue="food")
    assert "aisle.main.min_width" in codes(ev)


# ---------------------------------------------------------------- 命令行
def test_cli(zh_dir, tmp_path):
    lay = zh_dir / "布局.json"
    lay.write_text(json.dumps(layout([COUNTER] + TABLES), ensure_ascii=False), encoding="utf-8")
    out = zh_dir / "证据 布局.json"
    assert check.main(["aisles", str(lay), "--pack", "interior-layout", "--json", str(out)]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["schema"] == "cadkit.evidence/1" and d["status"] == "ok" and d["inputs"][0]["sha256"]
    info = zh_dir / "钣金.json"
    info.write_text(json.dumps({**GOOD_SHEET, "material": "Ti6Al4V"}), encoding="utf-8")
    out2 = zh_dir / "证据 钣金.json"
    assert check.main(["sheet-metal", str(info), "--pack", "sheet-metal", "--json", str(out2)]) == 3  # 不支持
    d2 = json.loads(out2.read_text(encoding="utf-8"))
    assert d2["status"] == "error" and d2["error"]["category"] == "unsupported" and d2["error"]["next_step"]
    assert check.main(["wall", str(zh_dir / "不存在.step"), "--pack", "injection-molding"]) == 2


# ---------------------------------------------------------------- 蓝牙音箱上下壳（只读调用 enclosure.build）
@pytest.fixture(scope="module")
def speaker():
    scripts = Path(check.__file__).resolve().parents[1]
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import enclosure
    p = enclosure.load(scripts.parent / "assets" / "parts" / "蓝牙音箱.json")
    upper, lower, _n = enclosure.build(p)
    return p, upper, lower


def test_speaker_known_facts(speaker):
    p, upper, lower = speaker
    assert codes(check.interference([upper, lower])) == set()
    for part in (upper, lower):
        d = check.wall_thickness(part, "injection-molding", material=p["material"], nominal=p["wall"], samples=300).to_dict()
        med = next(m for m in d["measurements"] if m["name"] == "壁厚中位数")
        assert med["value"] == pytest.approx(p["wall"], abs=0.05)
    # 喇叭网孔开在侧壁上、轴线垂直于开模方向：必须报倒扣；拔模 1° < 规则包光面 2°
    d = check.draft(upper, (0, 0, 1), "injection-molding").to_dict()
    uc = next(i for i in d["issues"] if i["code"] == "undercut.none")
    assert all(e["type"] == "CYLINDER" for e in uc["where"]["examples"])
    assert any(i["code"] == "draft.min" for i in d["issues"])
    # 上壳 4 个螺丝柱：孔径 = boss_hole_upper，柱外径 = boss_od
    h = check.holes(upper, "injection-molding", thickness=p["wall"]).to_dict()
    bosses = [x for x in h["details"]["孔"] if x["boss_od"]]
    assert len(bosses) == 4 and all(x["D"] == pytest.approx(p["boss_hole_upper"]) and x["boss_od"] == pytest.approx(p["boss_od"])
                                    for x in bosses)
