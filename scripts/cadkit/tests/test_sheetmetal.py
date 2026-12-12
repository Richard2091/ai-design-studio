"""cadkit.sheetmetal 单元测试：K 因子查表、折弯补偿/扣除、多道折弯展开、3D/展开板建模、清单检查与 CLI。"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from cadkit_test_parts import make_cup  # noqa: F401  (把 scripts 加进 sys.path)
from cadkit import check as ck
from cadkit import sheetmetal as sm
from cadkit.errors import InputError

CLI = Path(__file__).resolve().parents[2] / "cadkit_cli.py"


def test_k_factor_lookup_from_pack():
    # standards/sheet-metal.yaml: <=1.0 -> 0.38, <=3.0 -> 0.43, >3.0 -> 0.50
    assert sm.lookup_k_factor(2.0, 2.0) == (0.38, True)
    assert sm.lookup_k_factor(2.0, 4.0) == (0.43, True)
    assert sm.lookup_k_factor(2.0, 8.0) == (0.50, True)


def test_bend_allowance_and_deduction_math():
    # 90° 折弯：t=2, r=2, K=0.38
    res = sm.bend_allowance(2.0, 2.0, 90.0)
    assert res["k_factor"] == pytest.approx(0.38)
    assert res["k_assumed"] is True
    expected_ba = math.pi * (2.0 + 0.38 * 2.0) * 90.0 / 180.0
    expected_ossb = (2.0 + 2.0) * math.tan(math.radians(45.0))
    assert res["ba"] == pytest.approx(expected_ba, rel=1e-6)
    assert res["ossb"] == pytest.approx(expected_ossb, rel=1e-6)
    assert res["bd"] == pytest.approx(2.0 * expected_ossb - expected_ba, rel=1e-6)

    # 非 90°（45°）并显式指定 K=0.42
    res45 = sm.bend_allowance(1.5, 3.0, 45.0, k_factor=0.42)
    assert res45["k_assumed"] is False
    assert res45["ba"] == pytest.approx(math.pi * (3.0 + 0.42 * 1.5) * 45.0 / 180.0, rel=1e-6)
    assert res45["ossb"] == pytest.approx(4.5 * math.tan(math.radians(22.5)), rel=1e-6)


def test_unfold_outside_equals_tangent():
    # U 形支架：外形 30 + 80 + 30，板厚 2，R2，两道 90° 弯
    bends = [{"id": "B1", "angle": 90, "inner_radius": 2.0}, {"id": "B2", "angle": 90, "inner_radius": 2.0}]
    uf_out = sm.unfold_chain(2.0, [30.0, 80.0, 30.0], bends, dimension_mode="outside")
    # OSSB = 4.0，对应切线直边净长为 [26, 72, 26]
    uf_tan = sm.unfold_chain(2.0, [26.0, 72.0, 26.0], bends, dimension_mode="tangent")
    assert uf_out["flat_length"] == pytest.approx(uf_tan["flat_length"], abs=1e-3)
    assert len(uf_out["bends"]) == 2
    assert uf_out["bends"][0]["direction"] == "UP"


def test_unfold_invalid_inputs():
    with pytest.raises(InputError):
        sm.unfold_chain(2.0, [30.0, 40.0], [])  # 边段数与折弯数不匹配
    with pytest.raises(InputError):
        sm.unfold_chain(2.0, [3.0, 30.0], [{"angle": 90, "inner_radius": 2.0}])  # 边长小于 OSSB=4


def test_sheetpart_l_bracket_3d_flat_and_check():
    part = sm.SheetPart(
        material="SPCC",
        thickness=2.0,
        width=40.0,
        segments=[60.0, 35.0],
        bends=[{"id": "B1", "angle": 90.0, "inner_radius": 2.0}],
        holes=[
            {"id": "H1", "segment": 0, "pos": 20.0, "y": -10.0, "diameter": 6.0},
            {"id": "H2", "segment": 0, "pos": 20.0, "y": 10.0, "diameter": 6.0},
            {"id": "H3", "segment": 1, "pos": 20.0, "y": 0.0, "diameter": 6.0},
        ],
    )
    solid = part.build_3d()
    flat = part.build_flat()
    bb = solid.bounding_box()
    # 精确外包尺寸 60 × 40 × 35
    assert bb.size.X == pytest.approx(60.0, abs=0.05)
    assert bb.size.Y == pytest.approx(40.0, abs=0.05)
    assert bb.size.Z == pytest.approx(35.0, abs=0.05)

    # 展开板尺寸
    uf = part.unfold()
    fbb = flat.bounding_box()
    assert fbb.size.X == pytest.approx(uf["flat_length"], abs=0.05)
    assert fbb.size.Y == pytest.approx(40.0, abs=0.05)
    assert fbb.size.Z == pytest.approx(2.0, abs=0.05)

    # 自动导出清单并喂给 cadkit.check.sheet_metal：应 0 error、0 warning
    manifest = part.to_manifest()
    ev = ck.sheet_metal(manifest, "sheet-metal")
    errs = [i for i in ev.d["issues"] if i["level"] == "error"]
    warns = [i for i in ev.d["issues"] if i["level"] == "warning"]
    assert errs == [], errs
    assert warns == [], warns


def test_sheetpart_z_bracket_bidirectional():
    # Z 形件（一道向上 90°、一道向下 -90°）
    part = sm.SheetPart(
        material="AL5052",
        thickness=1.5,
        width=30.0,
        segments=[25.0, 40.0, 25.0],
        bends=[
            {"id": "B1", "angle": 90.0, "inner_radius": 1.5},
            {"id": "B2", "angle": -90.0, "inner_radius": 1.5},
        ],
    )
    solid = part.build_3d()
    assert solid.is_valid
    bb = solid.bounding_box()
    assert bb.size.Y == pytest.approx(30.0, abs=0.05)
    assert bb.size.Z == pytest.approx(40.0, abs=0.05)
    bls = part.bend_lines()
    assert [b["direction"] for b in bls] == ["UP", "DOWN"]


def test_cli_unfold(tmp_path):
    ev_path = tmp_path / "展开证据.json"
    p = subprocess.run(
        [
            sys.executable, str(CLI), "unfold",
            "--thickness", "1.5",
            "--segments", "30,80,30",
            "--angles", "90,90",
            "--radii", "1.5,1.5",
            "--json", str(ev_path),
            "--brief",
        ],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert p.returncode == 0, p.stderr
    assert ev_path.is_file()
    data = json.loads(ev_path.read_text(encoding="utf-8"))
    assert data["status"] == "ok"
    assert data["details"]["flat_length"] > 130.0
