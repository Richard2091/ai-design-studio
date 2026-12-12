"""cadkit.drawing：现场用 build123d 建斜孔杯出一张 A3，断言
1) 合规检查（drawing_check，按 gb-drawing 规则包）零 error；2) 角度数字在 DXF 尺寸块里水平、标注变量 dimtih/dimtoh 按规则包；
3) 出图证据里尺寸条数 = 图上 DIMENSION 条数，且每条都有显示文字、几何值、期望值、来源；
4) 换一个改了数值的规则包，图框和尺寸字高跟着变（参数确实从规则包读，不是写死的）；5) 旧入口 drawing_kit 仍可用。"""
from __future__ import annotations

import json
import math

import ezdxf
import pytest

from cadkit_test_parts import CAV_R, CUP_H, CUP_R, FLOOR, HOLE_P, HOLE_TILT, make_cup  # noqa: F401  (同时把 scripts 加进路径)
from cadkit import STANDARDS_DIR
from cadkit.drawing import Drawing, Spec
from cadkit.evidence import load as load_evidence


def _draw(out, standard="gb-drawing"):
    cup = make_cup()
    dw = Drawing("斜孔杯", out, standard=standard, 图号="T-01", 材料="按需求", 设计="AI 出图", 审核="待设计确认")
    pg = dw.page()
    s = 5
    F = pg.view(cup, "front", (110, 190), s)
    F.no_label = True
    F.centerline((0, 0, -0.5), (0, 0, CUP_H + 0.5))
    F.dim((-CUP_R, 0, CUP_H), (CUP_R, 0, CUP_H), offset=10, text="%%c<>", expect=2 * CUP_R, src="测试零件参数 CUP_R")
    F.dim((CUP_R, 0, 0), (CUP_R, 0, CUP_H), offset=12, expect=CUP_H, src="测试零件参数 CUP_H")
    d = math.radians(HOLE_TILT)
    v = (math.cos(d), 0, -math.sin(d))
    A = pg.section(cup, (0, 0, 0), (0, -1, 0), (250, 190), s, label="A–A")
    A.centerline((0, 0, -0.5), (0, 0, CUP_H + 0.5))
    A.dim((-CAV_R, 0, CUP_H), (CAV_R, 0, CUP_H), offset=10, text="%%c<>", expect=2 * CAV_R, src="测试零件参数 CAV_R")
    A.dim((-CUP_R, 0, 0), (-CUP_R, 0, FLOOR), offset=-10, expect=FLOOR, src="测试零件参数 FLOOR")
    P = HOLE_P
    A.angle(P, tuple(P[i] + (3, 0, 0)[i] for i in range(3)), tuple(P[i] + v[i] * 3 for i in range(3)), radius=22,
            expect=HOLE_TILT, tol=0.05, src="测试零件参数 HOLE_TILT")
    A.leader((CAV_R, 0, CUP_H - 2), f"壁厚 {CUP_R - CAV_R:g}", dx=25, dy=12, src="测试零件参数 CUP_R−CAV_R")
    T = pg.view(cup, "top", (110, 95), s)
    T.no_label = True
    T.cross((0, 0, CUP_H), CUP_R)
    T.radius((0, 0, CUP_H), CUP_R, angle_deg=45, text="R<>", expect=CUP_R, src="测试零件参数 CUP_R")
    pg.notes(190, 120, ["未注公差按 GB/T 1804-m。", f"斜孔空间倾角 {HOLE_TILT:g}°，见 A–A。"], src="测试零件参数")
    problems = dw.save()
    return dw, problems


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    out = tmp_path_factory.mktemp("drawing") / "出图 测试"
    dw, problems = _draw(out)
    return dw, problems, out


def test_compliance_zero_errors(drawn):
    dw, problems, out = drawn
    assert problems == [], problems
    cj = json.loads((out / "合规检查.json").read_text(encoding="utf-8"))
    errors = [i for i in cj["issues"] if i["level"] == "error"]
    assert errors == [], errors
    for rid in ("sheet.frame.margins", "sheet.centering_marks", "title_block.size", "title_block.fields", "text.heights",
                "text.cjk_min_height", "lines.weights.ratio", "lines.weights.count", "layers.color", "layers.linetype",
                "dimension.angle_text"):
        assert rid in cj["details"]["auto_checked"], rid
    assert cj["details"]["frame_mode"].startswith("留装订边")
    assert cj["details"]["title_block"] == [235.0, 5.0, 415.0, 61.0]
    for f in ("工程图.dxf", "工程图.png", "工程图.pdf", "工程图预览.html", "出图证据.json"):
        assert (out / f).is_file(), f


def test_angle_text_horizontal(drawn):
    _, _, out = drawn
    doc = ezdxf.readfile(out / "工程图.dxf")
    sp = Spec("gb-drawing")
    angs = [d for d in doc.modelspace().query("DIMENSION") if d.dimtype & 0x0F in (2, 5)]
    assert len(angs) == 1
    d = angs[0]
    ov = d.override()
    for k, want in sp.angle_vars.items():
        assert ov.get(k) == want, (k, ov.get(k))
    mts = list(doc.blocks.get(d.dxf.geometry).query("MTEXT"))
    assert mts and all(abs(t.get_rotation() - sp.angle_rot) < 1e-6 for t in mts)
    assert mts[0].plain_text().startswith("30")


def test_evidence_counts_match_drawing(drawn):
    dw, _, out = drawn
    ev = load_evidence(out / "出图证据.json")
    doc = ezdxf.readfile(out / "工程图.dxf")
    n_dxf = len(doc.modelspace().query("DIMENSION"))
    dims = [m for m in ev["measurements"] if m["source"].get("kind") == "dimension"]
    assert n_dxf == 6 and len(dims) == n_dxf
    handles = {d.dxf.handle for d in doc.modelspace().query("DIMENSION")}
    assert {m["source"]["handle"] for m in dims} == handles
    for m in dims:
        s = m["source"]
        assert s["shown"] and s["from"] and s["expect"] is not None and m["basis"] == "confirmed"
        assert abs(s["geometric"] - s["expect"]) <= s["tolerance"]
    assert ev["inputs"] == [] or all(i["sha256"] for i in ev["inputs"])
    roles = {o["role"] for o in ev["outputs"]}
    assert {"drawing_dxf", "drawing_png", "drawing_pdf", "preview_html", "compliance_evidence"} <= roles
    assert ev["details"]["compliance"][0]["error"] == 0
    # 文字、引出、技术要求带来源
    assert any(m["source"].get("kind") == "引出" and m["source"]["from"] for m in ev["measurements"])


def test_layers_and_weights_from_pack(drawn):
    _, _, out = drawn
    doc = ezdxf.readfile(out / "工程图.dxf")
    sp = Spec("gb-drawing")
    for role, row in sp.layer_rows.items():
        name = sp.layer_name(role)
        assert doc.layers.has_entry(name) and name.startswith(str(row["id"]))
        lay = doc.layers.get(name)
        if row.get("aci") is not None:
            assert lay.color == int(row["aci"])
    used = {doc.layers.get(n).dxf.lineweight for n in (sp.layer_name(r) for r in sp.layer_rows)}
    assert used == {int(sp.thick * 100), int(sp.thin * 100)} and sp.thick / sp.thin == pytest.approx(2.0)


def test_other_pack_changes_output(tmp_path):
    """改一份规则包（c=10、尺寸数字字高 5），出图跟着变——证明出图参数都从规则包读。"""
    import yaml
    data = yaml.safe_load((STANDARDS_DIR / "gb-drawing.yaml").read_text(encoding="utf-8"))
    for r in data["rules"]:
        if r["id"] == "sheet.frame.margins":
            r["value"]["binding"]["c"]["A3"] = 10
        if r["id"] == "text.heights_by_sheet":
            r["value"]["latin"]["A3"] = 5
    d = tmp_path / "pack"
    d.mkdir()
    p = d / "gb-drawing.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    sp = Spec(str(p))
    assert sp.frame == (25.0, 10.0, 410.0, 287.0) and sp.h_dim == 5 and sp.h_label == 7
    dw = Drawing("改包测试", tmp_path / "out", standard=str(p))
    pg = dw.page()
    v = pg.view(make_cup(), "front", (150, 180), 5)
    v.dim((-CUP_R, 0, 0), (CUP_R, 0, 0), offset=-10, expect=2 * CUP_R, src="测试")
    dw.save(pdf=False)
    doc = ezdxf.readfile(tmp_path / "out" / "工程图.dxf")
    dim = next(iter(doc.modelspace().query("DIMENSION")))
    assert dim.override().get("dimtxt") == 5
    frames = [sorted((round(x, 3), round(y, 3)) for x, y in e.get_points("xy"))
              for e in doc.modelspace().query("LWPOLYLINE") if e.dxf.layer == sp.layer_name("thick") and e.closed]
    assert [(25.0, 10.0), (25.0, 287.0), (410.0, 10.0), (410.0, 287.0)] in frames


def test_drawing_kit_compat():
    import drawing_kit
    assert drawing_kit.Drawing is Drawing
    assert drawing_kit.A3 == (420.0, 297.0) and drawing_kit.FRAME == (25.0, 5.0, 415.0, 292.0)
    assert drawing_kit.pick_scale(40, 100) == 2 and 1.5 not in drawing_kit.GB_SCALES[:3]
