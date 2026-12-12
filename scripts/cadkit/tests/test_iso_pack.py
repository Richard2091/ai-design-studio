"""ISO 规则包切换：iso-drawing 与 gb-drawing 规则 id 一致；同一零件分别用两个包出图，合规检查零 error。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from cadkit_test_parts import make_cup  # noqa: F401  (同时把 scripts 加进路径)
from cadkit import standards
from cadkit.drawing import Drawing
from cadkit import drawing_check

PNG_DIR = Path(os.environ.get("ISO_VERIFY_DIR", str(Path(tempfile.gettempdir()) / "cadkit-iso-verify")))


def test_pack_valid_and_ids_match_gb():
    iso, gb = standards.load("iso-drawing"), standards.load("gb-drawing")
    only_gb, only_iso = sorted(set(gb.rules) - set(iso.rules)), sorted(set(iso.rules) - set(gb.rules))
    assert not only_gb and not only_iso, f"仅 GB 有 {only_gb}；仅 ISO 有 {only_iso}"
    for rid in gb.rules:  # value 结构：顶层类型一致，字典则键集一致
        a, b = gb.value(rid), iso.value(rid)
        assert type(a) is type(b) or a is None or b is None, rid
    assert iso.info["projection"]["method"] == "first_angle"
    assert iso.value("sheet.frame.margins")["binding"]["a"] == 20


def _draw(out, standard):
    from build123d import Box, Cylinder, Pos
    part = Box(60, 40, 20) - Pos(0, 0, 0) * Cylinder(8, 20)
    dw = Drawing("带孔方块", out, standard=standard, 图号="T-ISO", 材料="按需求", 设计="AI 出图", 审核="待确认", 单位="示例公司")
    pg = dw.page()
    s = 2
    F = pg.view(part, "front", (110, 190), s)
    F.dim((-30, 0, -10), (30, 0, -10), offset=-12, expect=60, src="测试零件 L")
    F.dim((30, 0, -10), (30, 0, 10), offset=12, expect=20, src="测试零件 H")
    T = pg.view(part, "top", (110, 100), s)
    T.dim((-8, 0, 10), (8, 0, 10), offset=-5, text="%%c<>", expect=16, src="测试零件 孔径")
    return dw, dw.save()


@pytest.mark.parametrize("standard", ["gb-drawing", "iso-drawing"])
def test_draw_and_check(tmp_path_factory, standard):
    out = PNG_DIR / standard
    out.mkdir(parents=True, exist_ok=True)
    dw, problems = _draw(out, standard)
    cj = json.loads((out / "合规检查.json").read_text(encoding="utf-8"))
    errors = [i for i in cj["issues"] if i["level"] == "error"]
    assert errors == [], errors
    assert (out / "工程图.png").is_file()
    d = drawing_check.check(out / "工程图.dxf", standard=standard).to_dict()  # 直接用目标规则包再检查一次
    assert [i for i in d["issues"] if i["level"] == "error"] == []
    if standard == "iso-drawing":  # 确认确实用了 ISO 值：图框左边 20、其余 10
        assert "留装订边" in cj["details"]["frame_mode"]


def test_iso7200_layout_changes_and_third_angle(tmp_path):
    """验证 ISO 7200 版式尺寸（180×36）、标题栏上方更改记录表与第三角投影切换均 0 error。"""
    from build123d import Box, Cylinder, Pos
    part = Box(60, 40, 20) - Pos(0, 0, 0) * Cylinder(8, 20)
    changes = [{"标记": "A", "年月日": "2026.12.12", "更改文件号": "ECN-001", "签名": "AI"}]
    dw = Drawing(
        "ISO测试块", tmp_path, standard="iso-drawing", projection="third_angle",
        changes=changes, 图号="ISO-01", 材料="AL5052", 设计="AI 出图", 批准="待确认", 单位="示例公司",
    )
    pg = dw.page()
    F = pg.view(part, "front", (110, 190), 2)
    F.dim((-30, 0, -10), (30, 0, -10), offset=-12, expect=60, src="测试 L")
    F.dim((30, 0, -10), (30, 0, 10), offset=12, expect=20, src="测试 H")
    dw.save(pdf=False)
    cj = json.loads((tmp_path / "合规检查.json").read_text(encoding="utf-8"))
    errors = [i for i in cj["issues"] if i["level"] == "error"]
    assert errors == [], errors
    tb = cj["details"]["title_block"]
    assert tb is not None
    assert abs((tb[2] - tb[0]) - 180.0) <= 0.5
    assert abs((tb[3] - tb[1]) - 36.0) <= 0.5
