"""cadkit.io：中文路径往返（STEP / STL / GLB / DXF）、GLB 坐标与颜色约定、三类报错。"""
from __future__ import annotations

import math

import pytest
from cadkit_test_parts import BLOCK, BLOCK_HOLE_R, block_step, make_block, zh_dir  # noqa: F401

from cadkit import io
from cadkit.errors import DependencyError, InputError, UnsupportedError

BLOCK_VOL = BLOCK[0] * BLOCK[1] * BLOCK[2] - math.pi * BLOCK_HOLE_R ** 2 * BLOCK[2]


def test_step_roundtrip_chinese_path(block_step):
    assert block_step.name == "带孔块.step" and block_step.is_file()
    part = io.load_step(block_step)
    assert part.volume == pytest.approx(BLOCK_VOL, rel=1e-6)
    bb = part.bounding_box()
    assert (bb.size.X, bb.size.Y, bb.size.Z) == pytest.approx(BLOCK, abs=1e-6)
    assert bb.min.Z == pytest.approx(0, abs=1e-9)  # 底面放到 z=0


def test_load_step_flip_and_axis(block_step):
    part = io.load_step(block_step, flip=True)
    bb = part.bounding_box()
    assert bb.min.Z == pytest.approx(0, abs=1e-9)
    assert io.main_axis(part) == pytest.approx((0, 0), abs=1e-9)  # 主轴（孔）在原点


def test_stl_roundtrip_chinese_path(zh_dir):
    p = io.export_stl(make_block(), zh_dir / "模型.stl")
    assert "模型.stl" in [f.name for f in zh_dir.iterdir()]  # 文件名不乱码（build123d export_stl 的坑）
    m = io.load_mesh(p)
    assert m.is_watertight
    assert m.volume == pytest.approx(BLOCK_VOL, rel=2e-3)
    assert (m.bounds[1] - m.bounds[0]).tolist() == pytest.approx(BLOCK, abs=1e-6)


def test_glb_roundtrip_units_axes_colors(zh_dir):
    import trimesh
    p = io.export_glb([(make_block(), "#808080", "wood", "块")], zh_dir / "场景.glb")
    scene = trimesh.load(p, force="scene")
    # 文件里按 glTF：米、Y 朝上（原 Z 高 8 mm → Y 向 0.008 m）
    assert scene.extents.tolist() == pytest.approx([0.020, 0.008, 0.010], abs=1e-9)
    mat = next(iter(scene.geometry.values())).visual.material
    assert mat.name == "wood_808080"
    assert list(mat.baseColorFactor[:3]) == [55, 55, 55]  # sRGB 128 → 线性 55
    # 读回：毫米、Z 朝上
    m = io.load_mesh(p)
    assert (m.bounds[1] - m.bounds[0]).tolist() == pytest.approx(BLOCK, abs=1e-6)
    assert m.bounds[0][2] == pytest.approx(0, abs=1e-6)


def test_color_conversions():
    assert io.srgb_to_linear255(0) == 0 and io.srgb_to_linear255(255) == 255
    assert io.srgb_to_linear255(128) == 55
    assert io.linear_to_srgb(55 / 255) * 255 == pytest.approx(128, abs=0.6)


def test_read_dxf_chinese_path(zh_dir):
    import ezdxf
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (100, 0))
    p = zh_dir / "平面图.dxf"
    doc.saveas(p)
    d = io.read_dxf(p)
    assert len(list(d.modelspace().query("LINE"))) == 1


@pytest.mark.parametrize("fn,name", [(io.load_step, "没有.stp"), (io.load_mesh, "没有.stl"), (io.read_dxf, "没有.dxf")])
def test_missing_file_is_input_error(zh_dir, fn, name):
    with pytest.raises(InputError) as e:
        fn(zh_dir / name)
    assert "找不到文件" in e.value.message and e.value.next_step


@pytest.mark.parametrize("name,content", [("坏.stp", "garbage"), ("坏.stl", "garbage"), ("坏.dxf", "garbage")])
def test_broken_file_is_input_error(zh_dir, name, content):
    p = zh_dir / name
    p.write_text(content, encoding="utf-8")
    fn = {".stp": io.load_step, ".stl": io.load_mesh, ".dxf": io.read_dxf}[p.suffix]
    with pytest.raises(InputError):
        fn(p)


@pytest.mark.parametrize("name", ["图纸.dwg", "零件.igs", "零件.sldprt"])
def test_unsupported_format(zh_dir, name):
    p = zh_dir / name
    p.write_bytes(b"x")
    fn = io.read_dxf if name.endswith(".dwg") else io.load_step
    with pytest.raises(UnsupportedError) as e:
        fn(p)
    assert e.value.next_step


def test_wrong_extension_is_input_error(zh_dir):
    p = zh_dir / "说明.txt"
    p.write_text("x", encoding="utf-8")
    with pytest.raises(InputError):
        io.load_step(p)
    with pytest.raises(InputError):
        io.export_stl(make_block(), zh_dir / "模型.obj.txt")


def test_missing_dependency(monkeypatch, block_step, zh_dir):
    import sys
    monkeypatch.setitem(sys.modules, "trimesh", None)  # 模拟没装 trimesh
    with pytest.raises(DependencyError) as e:
        io.export_stl(make_block(), zh_dir / "不会写出.stl")
    assert "setup_env.py" in e.value.next_step
