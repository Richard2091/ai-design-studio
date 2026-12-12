"""几何公差特征符号的线条图形（单位坐标 -1..1，x 向右 y 向上）。
画法按 GB/T 1182 / ISO 1101 的符号外形，只用直线和圆，不依赖字体字形。数值（格高、字高）不在这里，全部来自规则包。"""
from __future__ import annotations

import math

_S60, _C60 = math.sin(math.radians(60)), math.cos(math.radians(60))


def _arrow(x, y, sx=1.0, sy=1.0):
    """指向右上的箭头：杆 + 两条翼线。"""
    return [[(x - 0.8 * sx, y - 0.8 * sy), (x + 0.8 * sx, y + 0.8 * sy)],
            [(x + 0.8 * sx, y + 0.8 * sy), (x + 0.8 * sx - 0.65 * sx, y + 0.8 * sy - 0.05 * sy)],
            [(x + 0.8 * sx, y + 0.8 * sy), (x + 0.8 * sx - 0.05 * sx, y + 0.8 * sy - 0.65 * sy)]]


def _circ_cyl():
    r = 0.5
    nx, ny = -_S60, _C60  # 斜线的法向
    lines = []
    for sgn in (1, -1):
        cx, cy = sgn * r * nx, sgn * r * ny
        lines.append([(cx - 0.95 * _C60, cy - 0.95 * _S60), (cx + 0.95 * _C60, cy + 0.95 * _S60)])
    return {"lines": lines, "circles": [(0, 0, r)]}


def _full_runout():
    lines = []
    for ox in (-0.45, 0.5):
        for ln in _arrow(ox, 0.0, 0.5, 0.5):
            lines.append([(x, y) for x, y in ln])
    lines.append([(-1.0, -0.85), (1.0, -0.85)])
    return {"lines": lines, "circles": []}


GLYPHS = {
    "直线度": {"lines": [[(-1, 0), (1, 0)]], "circles": []},
    "平面度": {"lines": [[(-1, -0.5), (0.5, -0.5), (1, 0.5), (-0.5, 0.5), (-1, -0.5)]], "circles": []},
    "圆度": {"lines": [], "circles": [(0, 0, 0.9)]},
    "圆柱度": _circ_cyl(),
    "平行度": {"lines": [[(-0.6, -0.85), (0.0, 0.85)], [(0.0, -0.85), (0.6, 0.85)]], "circles": []},
    "垂直度": {"lines": [[(-1, -0.85), (1, -0.85)], [(0, -0.85), (0, 0.9)]], "circles": []},
    "倾斜度": {"lines": [[(-0.95, -0.7), (0.95, -0.7)], [(-0.95, -0.7), (0.7, 0.95)]], "circles": []},
    "位置度": {"lines": [[(-1, 0), (1, 0)], [(0, -1), (0, 1)]], "circles": [(0, 0, 0.7)]},
    "同轴度": {"lines": [], "circles": [(0, 0, 0.4), (0, 0, 0.85)]},
    "对称度": {"lines": [[(-0.7, 0.5), (0.7, 0.5)], [(-1, 0), (1, 0)], [(-0.7, -0.5), (0.7, -0.5)]], "circles": []},
    "圆跳动": {"lines": _arrow(0, 0), "circles": []},
    "全跳动": _full_runout(),
}
ALIASES = {"同心度": "同轴度", "圆柱面度": "圆柱度"}
