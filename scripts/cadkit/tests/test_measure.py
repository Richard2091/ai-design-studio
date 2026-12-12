"""cadkit.measure：斜孔杯 / 带孔块的数值（已知几何、手算期望值），以及证据里每个数都带方法和依据。"""
from __future__ import annotations

import math

import pytest
from cadkit_test_parts import (CAV_R, CUP_H, CUP_R, FLOOR, HOLE_P, HOLE_R, HOLE_TILT, block_step, cup,  # noqa: F401
                               cup_step, make_block, zh_dir)

from cadkit import measure
from cadkit.evidence import BASES, Evidence

T = math.radians(HOLE_TILT)


def _check_evidence(ev: Evidence):
    d = ev.to_dict()
    assert d["summary"] and d["coverage"]
    assert d["measurements"]
    for m in d["measurements"]:
        assert set(m) >= {"id", "name", "value", "unit", "method", "basis", "source"}
        assert m["method"] and m["unit"] and m["basis"] in BASES and m["value"] is not None
    assert len({m["id"] for m in d["measurements"]}) == len(d["measurements"])
    return d


def test_summary_cup(cup):
    ev = Evidence("measure.summary")
    s = measure.summary(cup, ev=ev)
    assert s["外形"] == {"X": 2 * CUP_R, "Y": 2 * CUP_R, "Z": CUP_H}
    assert s["实体数"] == 1 and s["有效"]
    rev = {(g["类型"], g.get("直径")): g["z范围"] for g in s["主轴回转面"]}
    assert rev[("圆柱", 2 * CUP_R)] == [0.0, CUP_H]
    assert rev[("圆柱", 2 * CAV_R)] == [FLOOR, CUP_H]
    assert s["水平面高度"] == [0.0, FLOOR, CUP_H]
    (h,) = s["孔_非主轴整圈圆柱"]
    assert h["直径"] == 2 * HOLE_R
    # 全精度计算、只在输出时取整：按几何真值断言（角度容差 0.001°，长度容差 0.001 mm）
    assert h["空间倾角_相对水平面向下"] == pytest.approx(HOLE_TILT, abs=1e-3)
    assert h["径向截面投影角"] == pytest.approx(HOLE_TILT, abs=1e-3)
    assert h["切向角"] == pytest.approx(0, abs=1e-3)
    assert h["投影角_对称面内"] == pytest.approx(HOLE_TILT, abs=1e-3)
    assert h["参考对称面方位"] == 0 and h["孔轴到主轴距离"] == pytest.approx(0, abs=1e-3)
    assert h["轴向_朝外"] == pytest.approx([math.cos(T), 0, -math.sin(T)], abs=1e-3)
    # 孔口中心：孔轴线与内壁 r=6、外壁 r=10 的交点
    zi = HOLE_P[2] - (CAV_R - HOLE_P[0]) * math.tan(T)
    zo = HOLE_P[2] - (CUP_R - HOLE_P[0]) * math.tan(T)
    assert h["入口中心_轴线与内表面交点"] == pytest.approx([CAV_R, 0, zi], abs=1e-3)
    assert h["出口中心_轴线与外表面交点"] == pytest.approx([CUP_R, 0, zo], abs=1e-3)
    assert h["孔长_沿轴线"] == pytest.approx((CUP_R - CAV_R) / math.cos(T), abs=1e-3)
    d = _check_evidence(ev)
    by_name = {m["name"]: m for m in d["measurements"]}
    m = by_name[f"孔（面 {h['面']}）孔长_沿轴线"]
    assert m["value"] == h["孔长_沿轴线"] and m["basis"] == "derived"
    assert by_name[f"孔（面 {h['面']}）参考对称面方位"]["basis"] == "assumed"
    assert by_name["外形 Z"]["value"] == CUP_H


def test_summary_without_evidence_is_same(cup):
    ev = Evidence("x")
    s = measure.summary(cup, ev=ev)
    assert measure.summary(cup) == s
    assert ev.to_dict()["details"] == s and ev.d["details"] is not s  # details 是完整结果的副本


def test_faces_output_unchanged_by_full_precision(cup):
    """face_info 对外输出仍是取整后的值（与原版一致），全精度值只在 summary 内部用。"""
    f = cup.faces()[0]
    raw, out = measure._face_raw(0, f), measure.face_info(0, f)
    assert out["area"] == round(raw["area"], 4) and out["center"] == measure.r4(raw["center"])


def test_hole_angles_three_conventions():
    # 孔心在 +X，孔轴朝外向下 30°、水平投影偏 20°：tan(投影角) = tan(空间角)/cos(切向角)
    sp, tg = math.radians(30), math.radians(20)
    v = (math.cos(sp) * math.cos(tg), math.cos(sp) * math.sin(tg), -math.sin(sp))
    s, p, t = measure.hole_angles((8, 0, 5), v)
    assert s == pytest.approx(30, abs=1e-3) and t == pytest.approx(20, abs=1e-3)
    assert math.tan(math.radians(p)) == pytest.approx(math.tan(sp) / math.cos(tg), rel=1e-4)


def test_faces_cup(cup):
    ev = Evidence("measure.faces")
    fs = measure.faces(cup, ev=ev)
    assert len(fs) == len(cup.faces())
    cyl_r = sorted({f["r"] for f in fs if f["type"] == "圆柱"})
    assert cyl_r == [HOLE_R, CAV_R, CUP_R]
    _check_evidence(ev)


def test_ray_wall_and_floor(cup):
    ev = Evidence("measure.ray")
    r = measure.ray(cup, (0, 0, 5), (0, 1, 0), ev=ev)
    assert [s["长度"] for s in r["实体段（壁厚/材料长度）"]] == [CUP_R - CAV_R] * 2
    assert [s["长度"] for s in r["空腔段（腔宽/孔深）"]] == [2 * CAV_R]
    d = _check_evidence(ev)
    assert d["measurements"][0]["method"] == "射线 (0,0,5)→(0,1,0) 第 1 次穿入到穿出实体的距离"
    floor = measure.ray(cup, (0, 0, 5), (0, 0, 1))
    assert [s["长度"] for s in floor["实体段（壁厚/材料长度）"]] == [FLOOR]


def test_ray_miss_and_odd_issue(cup):
    ev = Evidence("measure.ray")
    r = measure.ray(cup, (50, 50, 5), (0, 0, 1), ev=ev)
    assert r["交点"] == []
    assert [i["code"] for i in ev.to_dict()["issues"]] == ["ray.miss"]


def test_section_circles(cup):
    ev = Evidence("measure.section")
    s = measure.section(cup, (0, 0, 3), (0, 0, 1), ev=ev)
    assert {seg["半径"] for seg in s["段"] if seg["类型"] == "圆弧"} == {CAV_R, CUP_R}
    assert s["剖面竖轴"] == [0, 1, 0]
    _check_evidence(ev)
    # 竖直剖面（过轴线、法线 Y）：外壁、内壁都是竖直线
    v = measure.section(cup, (0, 0, 0), (0, 1, 0))
    lines = [seg for seg in v["段"] if seg["类型"] == "直线"]
    assert any(seg["长度"] == CUP_H and seg["与竖直线夹角"] in (0.0, 180.0) for seg in lines)


def test_fit_r():
    pts = [(5 * math.cos(a), 5 * math.sin(a)) for a in (0.1, 0.8, 1.5)]
    assert measure._fit_r(*pts) == 5.0
    assert measure._fit_r((0, 0), (1, 1), (2, 2)) is None


def test_bbox_volume_area_block(block_step):
    from cadkit.io import load_mesh, load_step, to_trimesh
    part = load_step(block_step)
    ev = Evidence("measure.bbox")
    b = measure.bbox(part, ev=ev)
    assert b["外形"] == {"X": 20.0, "Y": 10.0, "Z": 8.0}
    va = measure.volume_area(part, ev=ev)
    assert va["体积_mm3"] == pytest.approx(1600 - math.pi * 4 * 8, abs=1e-3)
    assert va["表面积_mm2"] == pytest.approx(2 * (200 + 160 + 80) - 2 * math.pi * 4 + 2 * math.pi * 2 * 8, abs=1e-3)
    _check_evidence(ev)
    mb = measure.bbox(to_trimesh(part))
    assert mb["外形"] == b["外形"]


def test_mesh_check_closed_open_components():
    import trimesh
    closed = trimesh.creation.box((10, 20, 30))
    ev = Evidence("measure.mesh_check")
    r = measure.mesh_check(closed, ev=ev)
    assert r["闭合"] and r["破边数"] == 0 and r["连通块数"] == 1 and r["非流形边数"] == 0
    assert r["体积_mm3"] == pytest.approx(6000) and r["外形"] == {"X": 10.0, "Y": 20.0, "Z": 30.0}
    assert ev.to_dict()["issues"] == []
    _check_evidence(ev)

    opened = trimesh.Trimesh(closed.vertices, closed.faces[1:], process=False)
    ev = Evidence("measure.mesh_check")
    r = measure.mesh_check(opened, ev=ev)
    assert not r["闭合"] and r["破边数"] == 3
    assert [i["code"] for i in ev.to_dict()["issues"]] == ["mesh.not_watertight"]

    two = trimesh.util.concatenate([closed, closed.copy().apply_translation((50, 0, 0))])
    r = measure.mesh_check(two)
    assert r["连通块数"] == 2 and r["闭合"]


def test_mesh_check_raw_values_match_trimesh():
    import trimesh
    m = trimesh.creation.icosphere(subdivisions=2, radius=7.3)
    r = measure.mesh_check(m, ndigits=None)
    assert r["体积_mm3"] == float(m.volume)
    assert [r["外形"][k] for k in "XYZ"] == (m.bounds[1] - m.bounds[0]).tolist()


def test_step_inspect_wrapper_reexports():
    import step_inspect
    from cadkit import io as cio
    assert step_inspect.load is cio.load_step
    for name in ("section", "summary", "ray", "faces", "face_info", "hole_angles", "axis_hits", "main_axis"):
        assert callable(getattr(step_inspect, name))
    import web_preview
    for name in ("load_meshes", "write_3d", "write_2d", "pack", "crease_normals"):
        assert callable(getattr(web_preview, name))
