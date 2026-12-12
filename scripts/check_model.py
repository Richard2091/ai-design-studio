"""3D 模型检查：闭合、外形尺寸、打印机能否放下，并出预览图和三视图对照图。

用法：python check_model.py <model.stl> --out <目录> [--expect 宽x深x高] [--tol 2]
                            [--bed 220x220x250] [--ref 三视图.png] [--title 名称]
输出：check.json、预览图.png（正面偏 45°/侧面/俯视）、正交三视图.png、对照图.png（给了 --ref 才有）
退出码：0 全部通过；1 有不通过项；2 文件读不了。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cadkit.measure import mesh_check  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_xyz(s: str) -> list[float]:
    return [float(v) for v in s.lower().replace("×", "x").split("x")]


def render_views(mesh: trimesh.Trimesh, png: Path, title: str, ortho: bool) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "PingFang SC", "SimHei", "DejaVu Sans"]
    tris = mesh.vertices[mesh.faces]
    light = np.array([0.4, -0.6, 0.7]) / np.linalg.norm([0.4, -0.6, 0.7])
    shade = 0.35 + 0.65 * np.abs(mesh.face_normals @ light)
    colors = np.stack([0.95 * shade, 0.78 * shade, 0.55 * shade], axis=1)
    views = ([("FRONT 正视", 0, -90), ("SIDE 侧视", 0, 0), ("TOP 俯视", 90, -90)] if ortho
             else [("正面偏 45°", 20, -60), ("侧面", 0, 0), ("俯视", 90, -90)])
    lo, hi = mesh.bounds
    span, mid = (hi - lo).max() / 2, (hi + lo) / 2
    fig = plt.figure(figsize=(12, 4.4), dpi=110)
    for i, (name, elev, azim) in enumerate(views, 1):
        ax = fig.add_subplot(1, 3, i, projection="3d")
        ax.add_collection3d(Poly3DCollection(tris, facecolors=colors, edgecolor="none"))
        for setter, c in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), mid):
            setter(c - span, c + span)
        ax.set_box_aspect((1, 1, 1))
        if ortho:
            ax.set_proj_type("ortho")
        ax.view_init(elev=elev, azim=azim)
        ax.set_axis_off()
        ax.set_title(name)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(png)
    plt.close(fig)


def side_by_side(left: Path, right: Path, out: Path, h: int = 600) -> None:
    from PIL import Image
    a, b = (Image.open(p).convert("RGB") for p in (left, right))
    a, b = (im.resize((h * im.width // im.height, h)) for im in (a, b))
    c = Image.new("RGB", (a.width + b.width + 20, h), "white")
    c.paste(a, (0, 0))
    c.paste(b, (a.width + 20, 0))
    c.save(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stl")
    ap.add_argument("--out", required=True)
    ap.add_argument("--expect", help="期望外形 宽x深x高（毫米），如 90x75x108")
    ap.add_argument("--tol", type=float, default=2.0, help="外形允许误差（毫米）")
    ap.add_argument("--bed", help="打印机可打印尺寸，物件默认 220x220x250；空间模式默认不查")
    ap.add_argument("--kind", choices=["object", "room"], default="object",
                    help="object=小物件（毫米级）；room=店铺/房间（米级，放宽尺寸量级检查）")
    ap.add_argument("--ref", help="参考三视图，给了就生成对照图")
    ap.add_argument("--title", default="模型")
    ap.add_argument("--color", default="#E6C9A0", help="网页预览里的模型颜色")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    try:
        mesh = trimesh.load_mesh(args.stl, force="mesh")
    except Exception as e:  # noqa: BLE001  trimesh 读坏文件时异常类型不固定，统一报给学员
        print(f"读不了模型文件：{e}", file=sys.stderr)
        return 2

    mc = mesh_check(mesh, ndigits=None)  # 通用网格体检（闭合、体积、外形），这里只加"能不能打印"的判断
    size = np.round(np.array([mc["外形"][k] for k in "XYZ"]), 2).tolist()
    checks = []

    def add(name, ok, detail):
        checks.append({"检查项": name, "通过": bool(ok), "说明": detail})

    add("模型闭合（可打印）", mc["闭合"], "闭合" if mc["闭合"] else "有破洞或缝隙，切片软件可能报错")
    add("体积为正", mc["体积_mm3"] > 0, f"{mc['体积_mm3'] / 1000:.2f} 立方厘米")
    lo_hi = (5, 2000) if args.kind == "object" else (1000, 100000)
    if max(size) < lo_hi[0] or max(size) > lo_hi[1]:
        add("尺寸量级", False, f"最长边 {max(size)} 毫米，像是单位错了（米当毫米或反过来）")
    else:
        add("尺寸量级", True, f"最长边 {max(size)} 毫米")
    if args.expect:
        want = parse_xyz(args.expect)
        diff = [abs(a - b) for a, b in zip(size, want)]
        add("外形尺寸与确认表一致", max(diff) <= args.tol,
            f"实测 {size[0]}×{size[1]}×{size[2]}，期望 {args.expect}，最大偏差 {max(diff):.1f} 毫米")
    bed_s = args.bed or ("220x220x250" if args.kind == "object" else None)
    if bed_s:
        bed = sorted(parse_xyz(bed_s)[:2]) + [parse_xyz(bed_s)[2]]
        fits = sorted(size[:2])[0] <= bed[0] and sorted(size[:2])[1] <= bed[1] and size[2] <= bed[2]
        add("放得进打印机", fits, f"打印机 {bed_s}，模型 {size[0]}×{size[1]}×{size[2]}")

    title = f"{args.title}  外形 {size[0]:.0f}×{size[1]:.0f}×{size[2]:.0f} mm"
    render_views(mesh, out / "预览图.png", title, ortho=False)
    render_views(mesh, out / "正交三视图.png", title, ortho=True)
    if args.ref:
        side_by_side(Path(args.ref), out / "正交三视图.png", out / "对照图.png")
    if args.kind == "object":  # 店铺的网页预览由 shop_3d.py 用带颜色的展示版生成
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from web_preview import load_meshes, write_3d
        write_3d(load_meshes(Path(args.stl), args.color), out / "模型预览.html", args.title)
        print(f"网页预览：{out / '模型预览.html'}（双击用浏览器打开，可旋转缩放）")

    report = {"外形_mm": size, "三角面数": int(len(mesh.faces)), "检查": checks}
    (out / "check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in checks:
        print(f"{'通过' if c['通过'] else '不通过'} | {c['检查项']} | {c['说明']}")
    failed = [c["检查项"] for c in checks if not c["通过"]]
    print("检查全部通过" if not failed else f"不通过：{'、'.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
