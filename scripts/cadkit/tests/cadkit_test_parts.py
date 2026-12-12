"""cadkit 测试共用：现场用 build123d 建小零件，写到含中文的临时目录。
不叫 conftest.py，免得和同目录其它测试（如 test_drawing_check.py）的 conftest 冲突；测试文件 import 这里的夹具。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

# 斜孔杯：外圆柱 R10 高 12，内腔 R6 从 z=2 开口到顶；+X 侧壁上一个 Ø2 斜孔，
# 孔轴过 (8,0,7)，朝外方向 (cos30°, 0, -sin30°)，即空间倾角 30°、切向角 0°
CUP_R, CUP_H, CAV_R, FLOOR = 10.0, 12.0, 6.0, 2.0
HOLE_R, HOLE_P, HOLE_TILT = 1.0, (8.0, 0.0, 7.0), 30.0
# 带孔块：20×10×8，中间竖直通孔 Ø4
BLOCK = (20.0, 10.0, 8.0)
BLOCK_HOLE_R = 2.0


def make_block():
    from build123d import Align, Box, Cylinder
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    return Box(*BLOCK, align=lo) - Cylinder(BLOCK_HOLE_R, BLOCK[2], align=lo)


def make_cup():
    from build123d import Align, Cylinder, Pos, Rot
    lo = (Align.CENTER, Align.CENTER, Align.MIN)
    cup = Cylinder(CUP_R, CUP_H, align=lo) - Pos(0, 0, FLOOR) * Cylinder(CAV_R, CUP_H, align=lo)
    # 圆柱默认轴向 +Z；绕 Y 转 120° 后轴向为 (sin120°, 0, cos120°) = (0.866, 0, -0.5)
    hole = Pos(*HOLE_P) * Rot(0, 90 + HOLE_TILT, 0) * Cylinder(HOLE_R, 30)
    return cup - hole


@pytest.fixture(scope="session")
def zh_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("cadkit") / "中文目录 测试"
    d.mkdir()
    return d


@pytest.fixture(scope="session")
def block_step(zh_dir) -> Path:
    from cadkit.io import export_step
    return export_step(make_block(), zh_dir / "带孔块.step")


@pytest.fixture(scope="session")
def cup_step(zh_dir) -> Path:
    from cadkit.io import export_step
    return export_step(make_cup(), zh_dir / "斜孔杯.stp")


@pytest.fixture(scope="session")
def cup(cup_step):
    from cadkit.io import load_step
    return load_step(cup_step)
