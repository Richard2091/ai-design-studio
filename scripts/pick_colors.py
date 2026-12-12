"""从家具款式表底部的色块取配色，写成布局 JSON 能直接用的 palette。

用法：python pick_colors.py <家具款式表.png> --out <目录> [--row-y 0.89] [--keys floor,wall,wood,dark,top]
款式表模板要求最下面一排依次画 地面、墙面、主要木色、深色金属、台面 五个色块；脚本在这一排等分取色。
输出：配色.json（{"palette": {...}}）和 取色位置.png（标出取样点，自己看一眼取得对不对）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image")
    ap.add_argument("--out", required=True)
    ap.add_argument("--row-y", type=float, default=0.89, help="色块那一排的高度位置（0 顶部 ~ 1 底部）")
    ap.add_argument("--keys", default="floor,wall,wood,dark,top")
    a = ap.parse_args()
    im = Image.open(a.image).convert("RGB")
    W, H = im.size
    keys = a.keys.split(",")
    n = len(keys)
    y = int(a.row_y * H)
    r = max(6, int(min(W / n, H) * 0.03))
    mark = im.copy()
    draw = ImageDraw.Draw(mark)
    pal = {}
    for i, k in enumerate(keys):
        x = int((i + 0.5) * W / n)
        c = im.crop((x - r, y - r, x + r, y + r)).resize((1, 1), Image.BOX).getpixel((0, 0))
        pal[k] = "#%02X%02X%02X" % c
        draw.rectangle((x - r, y - r, x + r, y + r), outline=(255, 0, 0), width=3)
        draw.text((x - r, y + r + 4), k, fill=(255, 0, 0))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "配色.json").write_text(json.dumps({"palette": pal}, ensure_ascii=False, indent=2), encoding="utf-8")
    mark.save(out / "取色位置.png")
    for k, v in pal.items():
        print(f"{k}: {v}")
    print("请打开 取色位置.png 确认红框都落在对应色块上；没落准就调 --row-y 重取")
    return 0


if __name__ == "__main__":
    sys.exit(main())
