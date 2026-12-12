"""塑胶零件设计分环节运行：每个环节交出成品并写报告，停下来等用户确认或提修改。

用法：
  python run_part.py 产品.json --out <作品文件夹> --stage 1 [--chosen 参考图/概念图_2.png]
  python run_part.py 产品.json --out <作品文件夹> --stage 2
  python run_part.py 产品.json --out <作品文件夹> --stage 3 [--final] [--no-render]
  python run_part.py 产品.json --out <作品文件夹> --all     （讲师自检用）

环节一 概念与工程图：选定的概念图 + 国标 A3 工程图（DXF/PDF/PNG/网页预览）          → 环节一_概念与工程图/
环节二 3D 模型：     上壳、下壳 STEP/STL + 装配 + 白模网页预览与渲染 + 设计规范检查表 → 环节二_3D模型/
环节三 材质与渲染：  配色材质网页预览 + 产品主图、背面图、爆炸图 [+ 旋转视频]          → 环节三_材质渲染/

修改规则：改几何尺寸（外形、壁厚、螺丝柱、网孔……）后，工程图和 3D 必须一致——重跑环节二时会自动同步重出工程图；
只改颜色（colors）只需重跑环节三。下游环节和当前参数不一致时会被拦下，提示先重跑。
退出码：0 本环节通过；1 有检查没通过；2 输入有误或上游环节过期/没做。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_pipeline as rp  # noqa: E402  复用环节报告和指纹的写法

STAGE_DIR = {1: "环节一_概念与工程图", 2: "环节二_3D模型", 3: "环节三_材质渲染"}
STAGE_NAME = {1: "环节一 · 概念与工程图", 2: "环节二 · 3D 模型", 3: "环节三 · 材质与渲染"}
NEXT_HINT = {
    1: "满意请回复「确认工程图」进入环节二（3D 建模与设计检查）。想改就直接说，例如「换第 3 张概念图」「长度改 200」「圆角大一点」「按键改成 4 个」，改完重跑环节一。",
    2: "满意请回复「确认 3D」进入环节三（配色与渲染）。想改就直接说，例如「壁厚改 2.5」「螺丝柱加粗」「网孔再密一点」，改完重跑环节二，工程图会自动同步。",
    3: "满意就完成了。想改就直接说，例如「上壳换成浅灰」「下壳换木纹色」「出一段旋转视频」「换个角度」，改完只重跑环节三。",
}


def fp(p: dict, kind: str) -> str:
    """geom：几何参数（决定工程图和 3D）；look：外观（颜色）。"""
    q = {k: v for k, v in p.items() if (k != "colors") == (kind == "geom")}
    return hashlib.sha1(json.dumps(q, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def mark(d: Path, text: str):
    (d / "指纹.txt").write_text(text, encoding="utf-8")


def read_mark(d: Path) -> str:
    f = d / "指纹.txt"
    return f.read_text(encoding="utf-8") if f.exists() else ""


class Stage(rp.Stage):
    """沿用店铺流程的报告样式，换成零件的环节名称和下一步提示。"""
    def __init__(self, n, out, p):
        self.n, self.out, self.lay = n, out, p
        self.dir = out / STAGE_DIR[n]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps, self.images, self.links, self.extra_html = [], [], [], ""
        import time
        self.t0 = time.perf_counter()
        self.report_path = self.dir / f"{STAGE_DIR[n].split('_')[0]}报告.html"

    def finish(self, fingerprint: str) -> int:
        ok = all(s["ok"] for s in self.steps)
        mark(self.dir, fingerprint if ok else "未通过")
        rp.STAGE_NAME[self.n], rp.NEXT_HINT[self.n] = STAGE_NAME[self.n], NEXT_HINT[self.n]
        rp.STAGE_DIR.update(STAGE_DIR)
        self.report(ok)
        if self.extra_html:  # 设计检查表等，插到"检查结果"前
            html_text = self.report_path.read_text(encoding="utf-8").replace("<h2>检查结果</h2>", self.extra_html + "<h2>检查结果</h2>")
            self.report_path.write_text(html_text, encoding="utf-8")
        print(f"{STAGE_NAME[self.n]}报告：{self.report_path}")
        print(f"{STAGE_NAME[self.n]}{'通过，等用户确认或提修改' if ok else '没通过，先修再给用户看'}")
        return 0 if ok else 1


def build_and_draw(st: Stage, params: Path, where: Path, plain: bool) -> bool:
    args = [str(HERE / "enclosure.py"), str(params), "--out", str(where)] + (["--plain"] if plain else [])
    return st.step("参数化建模（上壳、下壳）", args)


def stage1(out: Path, p: dict, a) -> int:
    st = Stage(1, out, p)
    d = st.dir
    if a.chosen and Path(a.chosen).is_file():
        for old in d.glob("选定概念图.*"):
            old.unlink()
        shutil.copy(a.chosen, d / f"选定概念图{Path(a.chosen).suffix}")
    chosen = next(iter(sorted(d.glob("选定概念图.*"))), None)
    work = d / "_模型"
    if build_and_draw(st, out / "产品.json", work, plain=True):
        if st.step("国标工程图（A3）", [str(HERE / "eng_drawing.py"), str(out / "产品.json"), "--dir", str(work)]):
            for f in ("工程图.dxf", "工程图.pdf", "工程图.png", "工程图预览.html", "出图证据.json", "合规检查.json"):
                shutil.copy(work / f, d / f)
    if chosen:
        st.images.append(("选定概念图", chosen))
    else:
        st.steps.append({"title": "选定概念图", "ok": True, "seconds": 0,
                         "log": "没有提供选定的概念图（--chosen）。正式给用户做时应先出候选概念图让用户挑。"})
    for c in sorted((out / "参考图").glob("概念图_*.png")) if (out / "参考图").exists() else []:
        st.images.append((f"候选 {c.stem}", c))
    st.images.append(("工程图", d / "工程图.png"))
    st.links += [("工程图网页预览（可缩放，先看这个）", d / "工程图预览.html"), ("工程图 PDF（打印）", d / "工程图.pdf"),
                 ("工程图 DXF（给工程师/工厂）", d / "工程图.dxf"), ("工程图 PNG", d / "工程图.png"),
                 ("出图证据（每条尺寸的来源）", d / "出图证据.json"), ("制图合规检查（GB 规则包）", d / "合规检查.json")]
    return st.finish(fp(p, "geom"))


def dfm_table(d: Path) -> str:
    f = d / "设计检查.json"
    if not f.exists():
        return ""
    import html
    rows = json.loads(f.read_text(encoding="utf-8"))
    color = {"✓": "#2e7d4f", "⚠": "#b7791f", "✗": "#b3402a"}
    body = "".join(f"<tr><td style='color:{color.get(r['结论'], '#333')};font-weight:bold'>{r['结论']}</td><td>{html.escape(r['项目'])}</td>"
                   f"<td>{html.escape(r['要求（经验值）'])}</td><td>{html.escape(r['实测/设定'])}</td><td>{html.escape(r['说明'])}</td></tr>"
                   for r in rows)
    n = {k: sum(r["结论"] == k for r in rows) for k in "✓⚠✗"}
    return (f"<h2>塑胶设计规范检查（合格 {n['✓']}、提醒 {n['⚠']}、不合格 {n['✗']}）</h2>"
            "<table><tr><td><b>结论</b></td><td><b>项目</b></td><td><b>要求（经验值）</b></td><td><b>实测/设定</b></td><td><b>说明</b></td></tr>"
            f"{body}</table>")


def stage2(out: Path, p: dict, a) -> int:
    s1 = out / STAGE_DIR[1]
    if not read_mark(s1) or read_mark(s1) == "未通过":
        print(f"{STAGE_NAME[1]}还没做或没通过，先跑 --stage 1", file=sys.stderr)
        return 2
    synced = ""
    if read_mark(s1) != fp(p, "geom"):  # 几何改过：工程图同步重出，保证 2D 和 3D 一致
        print("几何参数改过，先同步重出环节一的工程图")
        if stage1(out, p, argparse.Namespace(chosen=None)) != 0:
            return 1
        synced = "几何参数有改动，工程图已同步重出（见环节一报告）。"
    st = Stage(2, out, p)
    d = st.dir
    if build_and_draw(st, out / "产品.json", d, plain=True):
        st.step("塑胶设计规范检查", [str(HERE / "part_check.py"), str(out / "产品.json"), "--dir", str(d)])
        from web_preview import load_meshes, write_3d
        write_3d(load_meshes(d / "装配_网页.glb", "#CCCCCC"), d / "3D预览.html", f"{p.get('name', '零件')}（白模）")
        if not a.no_render:
            rp.render_previews_part = None
            for title, glb, sub, elev, azim in (("白模渲染·装配", "装配.glb", "白模-装配", 16, 30),
                                                ("白模渲染·爆炸", "爆炸.glb", "白模-爆炸", 14, -30)):
                if st.step(title, [str(HERE / "render_showcase.py"), str(d / glb), "--out", str(d / sub), "--mode", "preview",
                                   "--elev", str(elev), "--azim", str(azim), "--aspect", "16:9"]
                           + (["--blender", a.blender] if a.blender else [])):
                    if "注意" in st.steps[-1]["log"]:
                        st.steps[-1]["ok"] = False
                st.images.append((title, d / sub / "渲染预览.png"))
    st.extra_html = (f"<p class='warn'>{synced}</p>" if synced else "") + dfm_table(d)
    st.links += [("3D 网页预览（可旋转，先看这个）", d / "3D预览.html"), ("设计检查表", d / "设计检查表.csv"),
                 ("上壳 STEP（给工程师/开模）", d / "上壳.step"), ("下壳 STEP", d / "下壳.step"), ("装配 STEP", d / "装配.step"),
                 ("上壳 STL（3D 打印样件）", d / "上壳.stl"), ("下壳 STL", d / "下壳.stl")]
    return st.finish(fp(p, "geom"))


def stage3(out: Path, p: dict, a) -> int:
    s2 = out / STAGE_DIR[2]
    if read_mark(s2) != fp(p, "geom"):
        print(f"{STAGE_NAME[2]}还没做、没通过或几何参数改过，先重跑 --stage 2", file=sys.stderr)
        return 2
    st = Stage(3, out, p)
    d = st.dir
    if build_and_draw(st, out / "产品.json", d, plain=False):
        from web_preview import load_meshes, write_3d
        write_3d(load_meshes(d / "装配_网页.glb", "#CCCCCC"), d / "3D预览.html", p.get("name", "零件"))
        if not a.no_render:
            shots = [("产品主图", "装配.glb", "主图", 16, 30), ("背面（看接口）", "装配.glb", "背面", 18, 150),
                     ("爆炸图", "爆炸.glb", "爆炸", 14, -30)]
            for title, glb, sub, elev, azim in shots:
                if st.step(f"渲染·{title}", [str(HERE / "render_showcase.py"), str(d / glb), "--out", str(d / sub), "--mode",
                                            "final" if a.final and sub == "主图" else "preview", "--elev", str(elev),
                                            "--azim", str(azim), "--aspect", "16:9"] + (["--blender", a.blender] if a.blender else [])):
                    if "注意" in st.steps[-1]["log"]:
                        st.steps[-1]["ok"] = False
                img = d / sub / ("展示图.png" if a.final and sub == "主图" else "渲染预览.png")
                st.images.append((title, img))
        else:
            st.steps.append({"title": "渲染", "ok": True, "seconds": 0, "log": "按 --no-render 跳过"})
    st.links += [("带配色的 3D 网页预览（可旋转，先看这个）", d / "3D预览.html"), ("产品主图", d / "主图" / "展示图.png"),
                 ("旋转视频", d / "主图" / "转台视频.mp4")]
    return st.finish(fp(p, "geom") + "+" + fp(p, "look"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("params")
    ap.add_argument("--out", required=True)
    ap.add_argument("--stage", type=int, choices=[1, 2, 3])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--chosen")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--blender")
    a = ap.parse_args()
    if not a.stage and not a.all:
        print("要指定 --stage 1/2/3 或 --all", file=sys.stderr)
        return 2
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        p = json.loads(Path(a.params).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"参数文件读不了：{e}", file=sys.stderr)
        return 2
    if Path(a.params).resolve() != out / "产品.json":
        (out / "产品.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.path.insert(0, str(HERE))
    from enclosure import load
    full = load(out / "产品.json")  # 补全默认值后再算指纹，用户没写的参数也算在内
    runners = {1: stage1, 2: stage2, 3: stage3}
    for n in ([1, 2, 3] if a.all else [a.stage]):
        code = runners[n](out, full, a)
        if code:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
