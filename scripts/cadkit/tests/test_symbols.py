"""公差、几何公差、基准、表面结构、更改栏：画一张小零件图（H7/g6 配合、偏差、位置度框格 + 基准 A、Ra 1.6 与"其余 Ra 3.2"、一条更改记录），
合规检查必须 0 error；再改 DXF 造三张各违反一条的图（框格格高、粗糙度比例、公差字高），必须被查出。"""
from __future__ import annotations

import shutil
from pathlib import Path

import ezdxf
import pytest

import cadkit_test_parts  # noqa: F401  (把 scripts 加进路径)
from build123d import Box, Cylinder, Pos
from cadkit.drawing import Drawing
from cadkit.drawing_check import check
from cadkit.evidence import load as load_evidence

CHANGES = [{"标记": "A", "处数": 1, "分区": "C3", "更改文件号": "ECN-001", "签名": "", "年月日": "2026.12.12"}]


def build(out: Path) -> Drawing:
    """60×40×20 的板，中间 Ø16 通孔（H7 孔配 g6 轴）。"""
    part = Box(60, 40, 20) - Cylinder(8, 20)
    dw = Drawing("符号示例板", out, 图号="SYM-01", 材料="待确认", 审核="待设计确认", changes=CHANGES)
    pg = dw.page()
    T = pg.view(part, "top", (210, 150), 2.0)
    T.no_label = True
    T.centerline((0, -22, 10), (0, 22, 10))
    T.centerline((-32, 0, 10), (32, 0, 10))
    T.radius((0, 0, 10), 8, angle_deg=40, dia=True, text="%%c<>", tol="H7/g6", expect=16, src="用户需求：孔径 Ø16 H7/g6")
    T.dim((-30, 20, 10), (30, 20, 10), offset=10, tol=("+0.02", "-0.01"), expect=60, src="用户需求：长 60")
    T.dim((30, -20, 10), (30, 20, 10), offset=14, tol=("±", 0.05), expect=40, src="用户需求：宽 40")
    T.gdt((-30, -10, 10), "位置度", 0.05, 基准=("A",), 直径符号=True, dx=-22, dy=-4)
    T.datum((0, -20, 10), "A", 方向角=270)
    T.roughness((-30, 8, 10), "Ra 1.6", 去除材料=True, 方向角=0)
    pg.roughness_default("Ra 3.2", 其余=["Ra 1.6"])
    dw.save()
    return dw


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    out = tmp_path_factory.mktemp("symbols")
    return out, build(out)


def errors(dxf):
    d = check(dxf).to_dict()
    return [i for i in d["issues"] if i["level"] == "error"], d


def test_symbols_zero_errors(drawn):
    out, dw = drawn
    errs, d = errors(out / "工程图.dxf")
    assert not errs, errs
    assert not dw.problems, dw.problems
    for rid in ("gdt.frame", "gdt.datum", "surface.symbol", "tolerance.notation", "tolerance.fit_codes"):
        assert rid in d["details"]["auto_checked"], rid


def test_evidence_records_annotations(drawn):
    out, _ = drawn
    ev = load_evidence(out / "出图证据.json")
    kinds = [m["source"].get("kind") for m in ev["measurements"]]
    assert kinds.count("几何公差") == 1 and kinds.count("基准符号") == 1
    assert kinds.count("表面结构") == 3 and kinds.count("尺寸公差") == 3  # 孔配合、偏差、对称偏差
    assert all(m["source"]["from"] == "用户需求" and m["basis"] == "assumed" for m in ev["measurements"] if m["source"].get("kind") in
               ("几何公差", "基准符号", "表面结构"))


def test_change_block_filled(drawn):
    out, _ = drawn
    texts = [t.dxf.text for t in ezdxf.readfile(out / "工程图.dxf").modelspace().query("TEXT")]
    assert "ECN-001" in texts and "2026.12.12" in texts


def test_fit_and_deviation_text(drawn):
    out, _ = drawn
    doc = ezdxf.readfile(out / "工程图.dxf")
    shown = [m.plain_text() for e in doc.modelspace().query("DIMENSION") for m in doc.blocks[e.dxf.geometry].query("MTEXT")]
    assert any("H7/g6" in s for s in shown)
    assert any("±0.05" in s for s in shown)


def _mutate(out, tmp_path, fn):
    dxf = tmp_path / "bad.dxf"
    shutil.copy(out / "工程图.dxf", dxf)
    doc = ezdxf.readfile(dxf)
    fn(doc)
    doc.saveas(dxf)
    return errors(dxf)[0]


def _tagged(doc, kind, role=None):
    for e in doc.modelspace():
        if e.has_xdata("CADKIT"):
            kv = dict(v.split("=", 1) for c, v in e.get_xdata("CADKIT") if c == 1000)
            if kv.get("kind") == kind and (role is None or kv.get("role") == role):
                yield e


def test_bad_gdt_frame_height(drawn, tmp_path):
    def f(doc):
        e = next(_tagged(doc, "gdt"))
        pts = [(x, y * 1.0 if i in (0, 1) else y + 1.5) for i, (x, y) in enumerate(e.get_points("xy"))]
        e.set_points(pts)
    errs = _mutate(drawn[0], tmp_path, f)
    assert any(i["code"] == "gdt.frame" for i in errs), errs


def test_bad_roughness_ratio(drawn, tmp_path):
    def f(doc):
        e = next(_tagged(doc, "roughness", "short"))
        s, t = e.dxf.start, e.dxf.end
        e.dxf.end = (s.x + (t.x - s.x) * 1.6, s.y + (t.y - s.y) * 1.6, 0)
    errs = _mutate(drawn[0], tmp_path, f)
    assert any(i["code"] == "surface.symbol" for i in errs), errs


def test_bad_tolerance_height(drawn, tmp_path):
    def f(doc):
        for e in doc.modelspace().query("DIMENSION"):
            ov = e.override()
            if ov.get("dimtol"):
                ov["dimtfac"] = 1.0
                ov.commit()
    errs = _mutate(drawn[0], tmp_path, f)
    assert any(i["code"] == "tolerance.notation" for i in errs), errs
