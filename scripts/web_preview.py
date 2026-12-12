"""网页预览：把 3D 模型或 2D 平面图做成一个离线单文件 HTML，双击用浏览器打开，不用装任何软件。

用法：
  python web_preview.py 3d <模型.stl | 店铺.glb> --out <预览.html> [--title 名称] [--color "#E6C9A0"]
  python web_preview.py 2d <平面图.dxf> --out <预览.html> [--title 名称]
3D：鼠标左键拖动旋转、滚轮缩放、右键（或按住 Shift）拖动平移、双击复位；手机单指旋转、双指缩放；
    按钮切换正面/侧面/俯视、外框尺寸、地面网格。查看器是本脚本自带的 WebGL 代码，不依赖 three.js 等外部库。
2D：滚轮缩放、拖动平移、双击复位；平面图转成 SVG 内嵌，中文文字已转成线条，离线也能正常显示。
页面里没有任何外部链接，断网也能打开；文件可以直接微信发给别人。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cadkit.errors import EXIT_CODES, CadkitError  # noqa: E402
from cadkit.preview import (MAT_IDS, PAGE_2D, PAGE_3D, _hex_rgb, _linear_to_srgb, crease_normals,  # noqa: E402,F401
                            load_meshes, pack, write_2d, write_3d)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["3d", "2d"])
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--color", default="#E6C9A0", help="STL 的显示颜色（GLB 自带颜色）")
    a = ap.parse_args()
    src, out = Path(a.src), Path(a.out)
    if not src.is_file():
        print(f"找不到文件：{src}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    title = a.title or src.stem
    try:
        if a.kind == "3d":
            write_3d(load_meshes(src, a.color), out, title)
        else:
            write_2d(src, out, title)
    except CadkitError as e:
        print(f"{e.message}\n下一步：{e.next_step}", file=sys.stderr)
        return EXIT_CODES[e.category]
    print(f"已生成网页预览：{out}（{out.stat().st_size / 1024:.0f} KB），双击用浏览器打开，不需要联网")
    return 0


if __name__ == "__main__":
    sys.exit(main())
