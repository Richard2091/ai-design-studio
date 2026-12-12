"""兼容入口：工程图零件库已迁到 cadkit/drawing.py（所有制图参数从规则包 standards/*.yaml 读）。
旧脚本 `from drawing_kit import Drawing` 照常能跑；新脚本请直接 `from cadkit.drawing import Drawing`。
用法、坐标约定见 cadkit/drawing.py 开头的说明。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cadkit.drawing import (CONVENTION, VIEWS, Drawing, Page, Spec, View, _arrow, _clip_circle, _edge_pts, _hlr,  # noqa: E402,F401
                            cut_keep, overlaps, pick_scale, render, scale_text, verify)

_SPEC = Spec("gb-drawing")
A3 = _SPEC.paper                       # 默认规则包的 A3 横放尺寸
FRAME = _SPEC.frame                    # 默认规则包的 A3 留装订边图框
GB_SCALES = _SPEC.scales_first + _SPEC.scales_second  # 默认规则包的比例系列（第一系列在前）
