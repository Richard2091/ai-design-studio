"""cadkit 命令行：每个子命令都是一个原子工具，stdout 先打一句摘要再打细节，--json 写统一证据文件。

  python scripts/cadkit_cli.py inspect summary|faces <模型.stp> [--flip] [--json 证据.json] [--brief]
  python scripts/cadkit_cli.py inspect section <模型.stp> --origin 0,0,5 --normal 1,0,0 [--up 0,0,1] [--flip]
  python scripts/cadkit_cli.py inspect ray <模型.stp> --point 0,0,5 --dir 1,0,0 [--flip]
  python scripts/cadkit_cli.py mesh-check <模型.stl|.glb> [--json 证据.json]
  python scripts/cadkit_cli.py preview 3d <模型.stl|.glb> --out 预览.html [--title 名称] [--color #E6C9A0]
  python scripts/cadkit_cli.py preview 2d <图纸.dxf> --out 预览.html [--title 名称]
  python scripts/cadkit_cli.py hash <文件>
  python scripts/cadkit_cli.py check-drawing ...      （转给 cadkit/drawing_check.py 的 main）
（也可以 cd scripts 后用 python -m cadkit ...）

退出码：0 正常；1 检查出 error 级问题；2 输入不对；3 目标不支持；4 缺依赖（见 errors.EXIT_CODES）。
出错时 stderr 写"哪里不对 + 下一步"，给了 --json 也会写一份 status=error 的证据。
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import sys
from pathlib import Path

if __package__ in (None, ""):  # 直接 python cadkit/__main__.py 时也能找到包
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "cadkit"

from . import __version__  # noqa: E402
from .errors import EXIT_CODES, CadkitError, DependencyError, InputError  # noqa: E402
from .evidence import Evidence  # noqa: E402

CATEGORY_ZH = {"input": "输入不对", "unsupported": "目标不支持", "dependency": "缺依赖"}
PLACEMENT = "主回转轴移到原点、底面放到 z=0"


def _utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        rc = getattr(s, "reconfigure", None)
        if rc is not None:
            rc(encoding="utf-8")


def _vec(s: str | None, name: str):
    if s is None:
        return None
    try:
        v = tuple(float(x) for x in s.split(","))
    except ValueError as e:
        raise InputError(f"--{name} 应写成 x,y,z 三个数，收到 {s!r}", f"例如 --{name} 0,0,5") from e
    if len(v) != 3:
        raise InputError(f"--{name} 应写成 x,y,z 三个数，收到 {s!r}", f"例如 --{name} 0,0,5")
    if name in ("normal", "dir", "up") and all(abs(c) < 1e-12 for c in v):
        raise InputError(f"--{name} 不能是零向量", f"例如 --{name} 1,0,0")
    return v


def _emit(ev: Evidence, detail, a) -> int:
    d = ev.to_dict()
    print(d["summary"])
    for i in d["issues"]:
        print(f"[{i['level']}] {i['message']}" + (f"（下一步：{i['next_step']}）" if i["next_step"] else ""))
    if a.json:
        p = ev.write(a.json)
        print(f"证据已写入 {p}")
    if detail is not None and not a.brief:
        print(json.dumps(detail, ensure_ascii=False, indent=1))
    return EXIT_CODES[d["status"]]


# ---------- 子命令 ----------
def cmd_inspect(a, ev: Evidence):
    from .io import load_step
    from .measure import faces, ray, section, summary
    params = {"flip": a.flip, "placement": PLACEMENT + ("，再绕 X 轴翻 180°" if a.flip else "")}
    if a.what == "section":
        origin, normal, up = _vec(a.origin, "origin"), _vec(a.normal, "normal"), _vec(a.up, "up")
        params.update(origin=list(origin), normal=list(normal), up=list(up) if up else None)
    elif a.what == "ray":
        point, direction = _vec(a.point, "point"), _vec(a.dir, "dir")
        params.update(point=list(point), dir=list(direction))
    ev.d["params"].update(params)
    ev.add_input(a.model, "model")  # 先登记输入，读失败时证据里也有路径
    part = load_step(a.model, a.flip)
    if a.what == "summary":
        return summary(part, ev=ev)
    if a.what == "faces":
        return faces(part, ev=ev)
    if a.what == "section":
        return section(part, origin, normal, up, ev=ev)
    return ray(part, point, direction, ev=ev)


def cmd_mesh_check(a, ev: Evidence):
    from .io import load_mesh
    from .measure import mesh_check
    ev.add_input(a.mesh, "mesh")
    return mesh_check(load_mesh(a.mesh), ev=ev)


def cmd_preview(a, ev: Evidence):
    from . import preview
    if a.kind == "3d":
        res = preview.preview_3d(a.src, a.out, a.title, a.color)
    else:
        res = preview.preview_2d(a.src, a.out, a.title)
    ev.d.update({k: v for k, v in res.d.items() if k not in ("created",)})
    return None


def cmd_unfold(a, ev: Evidence):
    from .sheetmetal import unfold_chain
    try:
        segs = [float(x) for x in a.segments.split(",") if x.strip()]
        angs = [float(x) for x in a.angles.split(",") if x.strip()] if a.angles else []
        rads = [float(x) for x in a.radii.split(",") if x.strip()] if a.radii else []
    except ValueError as e:
        raise InputError(f"数字列表格式不对：{e}", "用逗号分隔数字，如 --segments 30,80,30 --angles 90,90 --radii 1.5,1.5") from e
    if len(rads) == 1 and len(angs) > 1:
        rads = rads * len(angs)
    if len(angs) != len(rads):
        raise InputError(f"折弯角度数（{len(angs)}）与内半径数（{len(rads)}）不一致", "每道折弯给一个内半径，或只给一个共用内半径")
    bends = [{"id": f"B{i}", "angle": ang, "inner_radius": rad} for i, (ang, rad) in enumerate(zip(angs, rads), 1)]
    return unfold_chain(a.thickness, segs, bends, pack=a.pack, k_override=a.k, dimension_mode=a.mode, ev=ev)


def cmd_hash(a, ev: Evidence):
    p = Path(a.file)  # 任何格式都能算指纹（DWG 也行），只确认文件存在
    if not p.is_file():
        raise InputError(f"找不到文件：{p}", "检查路径是否写对（盘符、文件夹、扩展名），路径里有空格要加引号")
    ev.add_input(p, "file")
    sha = ev.d["inputs"][-1]["sha256"]
    ev.measure("文件大小", p.stat().st_size, "byte", "文件字节数")
    ev.d["summary"] = f"sha256 {sha}  {p}"
    ev.d["coverage"] = "只算整个文件的 SHA-256 指纹，不解析内容"
    res = {"path": str(p), "sha256": sha, "bytes": p.stat().st_size}
    ev.d["details"] = dict(res)
    return res


def load_drawing_check():
    """预留：cadkit/drawing_check.py 存在且有 main(argv) 就返回它，否则抛 DependencyError。"""
    if importlib.util.find_spec(f"{__package__}.drawing_check") is None:
        raise DependencyError("制图合规检查模块还没装上（缺 cadkit/drawing_check.py）",
                              "更新 ai-design-studio Skill 到带 drawing_check 的版本后再运行 check-drawing")
    mod = importlib.import_module(f"{__package__}.drawing_check")
    fn = getattr(mod, "main", None)
    if not callable(fn):
        raise DependencyError("cadkit/drawing_check.py 里没有 main(argv) 入口",
                              "更新 ai-design-studio Skill 到带 drawing_check 的版本后再运行 check-drawing")
    return fn


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cadkit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"cadkit {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--json", help="把证据写到这个 JSON 文件")
        p.add_argument("--brief", action="store_true", help="只打摘要，不打细节")

    p = sub.add_parser("inspect", help="STEP 测量：summary / faces / section / ray")
    p.add_argument("what", choices=["summary", "faces", "section", "ray"])
    p.add_argument("model")
    p.add_argument("--flip", action="store_true", help="绕 X 轴翻 180°（尖端朝上的零件翻过来）")
    p.add_argument("--origin", default="0,0,0")
    p.add_argument("--normal", default="1,0,0")
    p.add_argument("--up")
    p.add_argument("--point", default="0,0,0")
    p.add_argument("--dir", default="1,0,0")
    common(p)

    p = sub.add_parser("mesh-check", help="网格体检：闭合、破边、连通块、体积、外形")
    p.add_argument("mesh")
    common(p)

    p = sub.add_parser("preview", help="离线网页预览：3d（STL/GLB）或 2d（DXF）")
    p.add_argument("kind", choices=["3d", "2d"])
    p.add_argument("src")
    p.add_argument("--out", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--color", default="#E6C9A0", help="STL 的显示颜色（GLB 自带颜色）")
    common(p)

    p = sub.add_parser("hash", help="算文件的 SHA-256 指纹")
    p.add_argument("file")
    common(p)

    p = sub.add_parser("unfold", help="钣金展开计算：按规则包查 K 因子，算 BA/BD/展开总长与折弯线")
    p.add_argument("--thickness", type=float, required=True, help="板厚（mm）")
    p.add_argument("--segments", required=True, help="各边长度，逗号分隔（mm），如 30,80,30")
    p.add_argument("--angles", default="", help="各道折弯角度，逗号分隔（°），正向上负向下，如 90,90")
    p.add_argument("--radii", default="", help="各道折弯内半径，逗号分隔（mm），可只写一个共用值")
    p.add_argument("--k", type=float, default=None, help="显式指定 K 因子（不传则按规则包 bend.k_factor 查表）")
    p.add_argument("--mode", choices=["outside", "tangent"], default="outside", help="segments 口径：outside 外形尺寸 / tangent 直边净长")
    p.add_argument("--pack", default="sheet-metal", help="钣金规则包名或 yaml 路径，默认 sheet-metal")
    common(p)

    sub.add_parser("check-drawing", help="制图合规检查（转给 cadkit/drawing_check.py）", add_help=False)
    return ap


TOOLS = {"inspect": (lambda a: f"measure.{a.what}", cmd_inspect), "mesh-check": (lambda a: "measure.mesh_check", cmd_mesh_check),
         "preview": (lambda a: f"preview.{a.kind}", cmd_preview), "hash": (lambda a: "io.hash", cmd_hash),
         "unfold": (lambda a: "sheetmetal.unfold", cmd_unfold)}


def main(argv: list[str] | None = None) -> int:
    _utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "check-drawing":
        try:
            fn = load_drawing_check()
        except CadkitError as e:
            print(f"错误（{CATEGORY_ZH[e.category]}）：{e.message}\n下一步：{e.next_step}", file=sys.stderr)
            return EXIT_CODES[e.category]
        return fn(argv[1:])
    a = build_parser().parse_args(argv)
    name, fn = TOOLS[a.cmd]
    ev = Evidence(name(a), tool_version=__version__)
    try:
        detail = fn(a, ev)
    except CadkitError as e:
        ev.fail(e.category, e.message, e.next_step)
        ev.d["summary"] = f"出错（{CATEGORY_ZH[e.category]}）：{e.message}"
        print(f"错误（{CATEGORY_ZH[e.category]}）：{e.message}\n下一步：{e.next_step}", file=sys.stderr)
        if a.json:
            print(f"证据已写入 {ev.write(a.json)}", file=sys.stderr)
        return EXIT_CODES[e.category]
    return _emit(ev, detail, a)


if __name__ == "__main__":
    sys.exit(main())
