"""读写原子能力：STEP / STL / GLB / DXF，中文路径安全。

约定：零件坐标单位毫米、Z 轴朝上；GLB 按 glTF 规范写成米、Y 轴朝上、颜色线性值，读回时换回毫米、Z 轴朝上。
报错只抛 errors.py 的三类：文件不存在/格式坏 → InputError；DWG 等不支持的格式 → UnsupportedError；缺库 → DependencyError。
"""
from __future__ import annotations

import importlib
import math
from pathlib import Path
from typing import Any, Iterable

from .errors import DependencyError, InputError, UnsupportedError
from .evidence import file_sha256  # noqa: F401  重新导出，调用方 from cadkit.io import file_sha256

SETUP_HINT = "运行 python scripts/setup_env.py 安装建模环境，之后用它打印的 Python 运行脚本"

STEP_EXTS = (".stp", ".step")
MESH_EXTS = (".stl", ".glb", ".gltf")
# 常见但本工具读不了的格式：给出替代办法
UNSUPPORTED = {
    ".dwg": "DWG 是 AutoCAD 私有格式，读不了。请在 CAD 里另存为 DXF（R2013 或更新）再给我",
    ".igs": "IGES 暂不支持。请在 CAD 里另存为 STEP（AP214）",
    ".iges": "IGES 暂不支持。请在 CAD 里另存为 STEP（AP214）",
    ".sldprt": "SolidWorks 零件文件读不了。请另存为 STEP（AP214）",
    ".prt": "NX/Creo 零件文件读不了。请另存为 STEP（AP214）",
    ".x_t": "Parasolid 文件读不了。请另存为 STEP（AP214）",
    ".3mf": "3MF 暂不支持。请导出 STL",
    ".obj": "OBJ 暂不支持。请导出 STL 或 GLB",
}


def require(module: str, package: str | None = None):
    """导入一个依赖库；没装就抛 DependencyError 并给出安装办法。"""
    try:
        return importlib.import_module(module)
    except ImportError as e:
        raise DependencyError(f"缺少依赖库 {package or module}（{e}）", SETUP_HINT) from e


def check_file(path: str | Path, exts: Iterable[str], what: str) -> Path:
    """确认文件存在且扩展名在 exts 里；不支持的格式抛 UnsupportedError，其它问题抛 InputError。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in UNSUPPORTED:
        raise UnsupportedError(f"不支持的文件格式 {ext}：{p}", UNSUPPORTED[ext])
    exts = tuple(exts)
    if ext not in exts:
        raise InputError(f"{what}应为 {'/'.join(exts)} 文件，收到 {p.name}",
                         f"确认传的是{what}；其它格式请先在 CAD 里另存为 {exts[0]}")
    if not p.is_file():
        raise InputError(f"找不到文件：{p}", "检查路径是否写对（盘符、文件夹、扩展名），路径里有空格要加引号")
    return p


# ---------- STEP ----------
def main_axis(shape) -> tuple[float, float]:
    """主回转轴：面积最大的平行于 Z 的圆柱/圆锥的轴；没有就用外包框中心。"""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType as ST
    best = None
    for f in shape.faces():
        a = BRepAdaptor_Surface(f.wrapped)
        t = a.GetType()
        if t not in (ST.GeomAbs_Cylinder, ST.GeomAbs_Cone):
            continue
        ax = (a.Cylinder() if t == ST.GeomAbs_Cylinder else a.Cone()).Axis()
        d = ax.Direction()
        if abs(abs(d.Z()) - 1) < 1e-6 and (best is None or f.area > best[0]):
            best = (f.area, ax.Location().X(), ax.Location().Y())
    if best:
        return best[1], best[2]
    bb = shape.bounding_box()
    return (bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2


def import_step_raw(path: str | Path):
    """原样读 STEP，不摆正。文件不存在/读出来是空的抛 InputError。"""
    p = check_file(path, STEP_EXTS, "STEP 模型")
    b3d = require("build123d")
    try:
        raw = b3d.import_step(str(p))
    except (OSError, ValueError, RuntimeError) as e:
        raise InputError(f"STEP 文件读不了：{p}（{e}）", "用 CAD 重新导出 STEP（AP214），确认文件没有损坏") from e
    if not raw.faces():
        raise InputError(f"STEP 文件里没有读到任何几何：{p}",
                         "文件可能损坏或不是 STEP；用 CAD 重新导出 STEP（AP214），确认导出的是实体而不是空装配")
    return raw


def load_step(path: str | Path, flip: bool = False):
    """读 STEP，主回转轴移到 (0,0)，flip 时绕 X 轴翻 180°，底面放到 z=0。出图脚本也用这个函数，坐标才对得上。"""
    from build123d import Pos, Rot
    raw = import_step_raw(path)
    cx, cy = main_axis(raw)
    s = Pos(-cx, -cy, 0) * raw
    if flip:
        s = Rot(180, 0, 0) * s
    bb = s.bounding_box()
    return Pos(0, 0, -bb.min.Z) * s


def _out_path(path: str | Path, exts: Iterable[str], what: str) -> Path:
    p = Path(path)
    exts = tuple(exts)
    if p.suffix.lower() not in exts:
        raise InputError(f"{what}输出文件扩展名应为 {'/'.join(exts)}，收到 {p.name}", f"把输出文件名改成 *{exts[0]}")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def export_step(shape, path: str | Path) -> Path:
    """写 STEP（build123d 写 STEP 时中文路径没问题，2026-12-11 实测）。"""
    p = _out_path(path, STEP_EXTS, "STEP ")
    b3d = require("build123d")
    if not b3d.export_step(shape, str(p)):
        raise InputError(f"STEP 写出失败：{p}", "确认传入的是有效实体（is_valid 为 True），输出目录可写")
    return p


def to_trimesh(shape, tolerance: float = 0.05, angular_tolerance: float = 0.2, scale: float = 1.0,
               clean: bool = False):
    """把 build123d 形体三角化成 trimesh 网格。clean=True 先清掉已有三角化（否则内核复用之前更细的网格，粗参数不生效）。"""
    trimesh = require("trimesh")
    if clean:
        from OCP.BRepTools import BRepTools
        BRepTools.Clean_s(shape.wrapped)
    verts, tris = shape.tessellate(tolerance, angular_tolerance)
    return trimesh.Trimesh(vertices=[(v.X * scale, v.Y * scale, v.Z * scale) for v in verts], faces=tris, process=True)


def export_stl(shape, path: str | Path, tolerance: float = 0.05, angular_tolerance: float = 0.2) -> Path:
    """写 STL：三角化后由 trimesh 写文件。build123d 的 export_stl 在 Windows 中文路径下文件名会乱码（踩坑表）。"""
    p = _out_path(path, (".stl",), "STL ")
    to_trimesh(shape, tolerance, angular_tolerance).export(p)
    return p


def srgb_to_linear255(c: int) -> int:
    """屏幕色值（sRGB 0~255）→ 线性值（0~255）。GLB 颜色要写线性值，直接写屏幕色会发白（踩坑表）。"""
    v = c / 255
    return round(255 * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4))


def linear_to_srgb(c: float) -> float:
    """线性值（0~1）→ sRGB（0~1）。"""
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _glb_item(item: Any) -> dict:
    if isinstance(item, dict):
        d = dict(item)
    elif isinstance(item, (tuple, list)):
        keys = ("shape", "color", "material", "name")
        d = dict(zip(keys, item))
    else:
        d = {"shape": item}
    if d.get("shape") is None:
        raise InputError("export_glb 的每一项都要有 shape", "传 [形体, ...] 或 [(形体, '#RRGGBB', 材质, 名称), ...]")
    d.setdefault("color", "#C8C8C8")
    d.setdefault("material", "default")
    return d


def export_glb(items, path: str | Path, tolerance: float = 2.0, angular_tolerance: float = 0.45) -> Path:
    """写 GLB：单位换成米、Z 朝上 → Y 朝上（绕 X 轴转 -90°）、颜色 sRGB → 线性值；材质名写成"材质类型_颜色"。
    items：形体，或 (形体, "#RRGGBB", 材质类型, 名称) 元组，或 {"shape", "color", "material", "name", "alpha",
    "metallic", "roughness"} 字典的列表。默认三角化较粗（网页和渲染用），打印请用 export_stl。"""
    p = _out_path(path, (".glb",), "GLB ")
    trimesh = require("trimesh")
    if not isinstance(items, list):  # 单个形体也行；多个部件请传列表
        items = [items]
    if not items:
        raise InputError("export_glb 没有收到任何形体", "传 [形体, ...] 或 [(形体, '#RRGGBB', 材质, 名称), ...]")
    scene = trimesh.Scene()
    rot = trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0])
    for k, raw in enumerate(items):
        d = _glb_item(raw)
        color = str(d["color"]).lstrip("#")
        if len(color) != 6:
            raise InputError(f"颜色应写成 #RRGGBB，收到 {d['color']!r}", "例如 #E6C9A0")
        m = to_trimesh(d["shape"], tolerance, angular_tolerance, scale=0.001, clean=True)
        r, g, b = (srgb_to_linear255(int(color[i:i + 2], 16)) for i in (0, 2, 4))
        alpha = int(d.get("alpha", 255))
        m.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            name=f"{d['material']}_{color}", baseColorFactor=[r, g, b, alpha],
            metallicFactor=float(d.get("metallic", 0.0)), roughnessFactor=float(d.get("roughness", 0.75)),
            alphaMode="BLEND" if alpha < 255 else "OPAQUE"))
        m.apply_transform(rot)
        scene.add_geometry(m, node_name=d.get("name") or f"part{k + 1}")
    scene.export(p)
    return p


# ---------- 网格 ----------
def load_mesh(path: str | Path):
    """读 STL / GLB 成一个 trimesh 网格（单位毫米、Z 轴朝上；GLB 的多个部件合并成一个）。"""
    p = check_file(path, MESH_EXTS, "网格模型")
    trimesh = require("trimesh")
    np = require("numpy")
    try:
        if p.suffix.lower() in (".glb", ".gltf"):
            scene = trimesh.load(p, force="scene")
            parts = []
            for node in scene.graph.nodes_geometry:
                tf, gname = scene.graph[node]
                g = scene.geometry[gname]
                v = trimesh.transform_points(g.vertices, tf) * 1000.0
                v = np.column_stack([v[:, 0], -v[:, 2], v[:, 1]])  # Y 朝上 → Z 朝上
                parts.append(trimesh.Trimesh(vertices=v, faces=np.asarray(g.faces), process=False))
            mesh = trimesh.util.concatenate(parts) if parts else trimesh.Trimesh()
            mesh = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=True)
        else:
            mesh = trimesh.load_mesh(p, force="mesh")
    except (OSError, ValueError, KeyError, IndexError) as e:
        raise InputError(f"网格文件读不了：{p}（{e}）", "用建模软件重新导出 STL（二进制）或 GLB") from e
    if len(mesh.faces) == 0:
        raise InputError(f"网格文件里没有三角面：{p}", "文件可能损坏或是空的；用建模软件重新导出 STL（二进制）或 GLB")
    return mesh


# ---------- DXF ----------
def read_dxf(path: str | Path):
    """读 DXF，返回 ezdxf 文档。DWG 抛 UnsupportedError。"""
    p = check_file(path, (".dxf",), "DXF 图纸")
    ezdxf = require("ezdxf")
    try:
        return ezdxf.readfile(p)
    except (OSError, ezdxf.DXFError) as e:
        raise InputError(f"DXF 文件读不了：{p}（{e}）", "用 CAD 重新另存为 DXF（R2013 或更新），确认文件没有损坏") from e
