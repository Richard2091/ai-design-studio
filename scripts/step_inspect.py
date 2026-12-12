"""STEP 测量仪：给 Agent 看懂一个现成零件用。只量、不判断——标哪些尺寸、画哪些视图由 Agent 自己定。

用法（--flip 把零件上下翻转；所有命令都先把主回转轴移到原点、底面放到 z=0，坐标和出图时一致）：
  python step_inspect.py <零件.stp> summary [--flip] [--json 输出.json]   特征总览：外形、回转面、平面族、圆角、斜孔（三种角度口径）、高度层
  python step_inspect.py <零件.stp> faces [--flip]                        全部面清单（类型、参数、面积、范围），逐个核对用
  python step_inspect.py <零件.stp> section --origin 0,0,0 --normal 1,0,0 [--up 0,0,1] [--flip]
        用平面切开，列出剖面轮廓的每段直线（长度、角度）和圆弧（半径、圆心），坐标是剖面内的 (横, 竖)
  python step_inspect.py <零件.stp> ray --point 0,0,5 --dir 1,0,0 [--flip]
        沿一条直线穿过零件，列出进出实体的位置，量壁厚、腔深、孔长
（兼容入口：实现已移到 cadkit.io / cadkit.measure；要带证据 JSON 用 python cadkit_cli.py inspect ...）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cadkit.errors import EXIT_CODES, CadkitError  # noqa: E402
from cadkit.io import load_step as load, main_axis  # noqa: E402,F401
from cadkit.measure import (CT, ST, _fit_r, axis_hits, cross, dot, face_info, faces, hole_angles, r4,  # noqa: E402,F401
                            ray, section, summary, unit, vec)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step")
    ap.add_argument("cmd", choices=["summary", "faces", "section", "ray"])
    ap.add_argument("--flip", action="store_true")
    ap.add_argument("--origin", default="0,0,0")
    ap.add_argument("--normal", default="1,0,0")
    ap.add_argument("--up")
    ap.add_argument("--point", default="0,0,0")
    ap.add_argument("--dir", default="1,0,0")
    ap.add_argument("--json")
    a = ap.parse_args()
    try:
        part = load(a.step, a.flip)
    except CadkitError as e:
        print(f"{e.message}\n下一步：{e.next_step}", file=sys.stderr)
        return EXIT_CODES[e.category]
    if a.cmd == "summary":
        res = summary(part)
    elif a.cmd == "faces":
        res = faces(part)
    elif a.cmd == "section":
        res = section(part, vec(a.origin), vec(a.normal), vec(a.up) if a.up else None)
    else:
        res = ray(part, vec(a.point), vec(a.dir))
    txt = json.dumps(res, ensure_ascii=False, indent=1)
    if a.json:
        Path(a.json).write_text(txt, encoding="utf-8")
        print(f"已写入 {a.json}")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
