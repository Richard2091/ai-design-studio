"""分环节运行：每个环节交出成品并写报告，停下来等用户确认或提修改，满意了再进下一环节。

用法：
  python run_pipeline.py 布局.json --out <作品文件夹> --stage 1 [--chosen 参考图/效果图_2.png]
  python run_pipeline.py 布局.json --out <作品文件夹> --stage 2 [--sandbox 50]
  python run_pipeline.py 布局.json --out <作品文件夹> --stage 3 [--final] [--no-render]
  python run_pipeline.py 布局.json --out <作品文件夹> --all      （一口气跑完三个环节，只给讲师自检和回归测试用）

环节一 平面图：  选定的效果图 + 2D 平面图（网页预览、PNG、DXF）+ 复核表   → 环节一_平面图/环节一报告.html
环节二 3D 模型： 白模（不上材质）+ 网页 3D 预览 + 三视图 + STEP/STL [+ 沙盘] → 环节二_3D模型/环节二报告.html
环节三 材质渲染：带材质的网页 3D 预览 + 俯视/入口渲染 [+ 展示图与旋转视频]   → 环节三_材质渲染/环节三报告.html

用户提修改：改 布局.json 后重跑当前环节。上游改了，下游成品会被标为过期，必须按顺序重跑，不会拿旧模型配新平面图。
退出码：0 本环节通过；1 有检查没通过（报告里写明）；2 输入有误或上游环节过期/没做。
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from layout_lib import fingerprint  # noqa: E402

STAGE_DIR = {1: "环节一_平面图", 2: "环节二_3D模型", 3: "环节三_材质渲染"}
STAGE_SHORT = {1: "环节一", 2: "环节二", 3: "环节三"}
STAGE_NAME = {1: "环节一 · 平面图", 2: "环节二 · 3D 模型", 3: "环节三 · 材质与渲染"}
ENTRANCE_AZIM = {"south": 0, "east": 90, "north": 180, "west": -90}  # 入口视角：相机站在门外往里看
NEXT_HINT = {
    1: "满意请回复「确认平面图」进入环节二（3D 建模）。想改就直接说，例如「吧台挪到左边」「门改到东墙」「加一张桌子」「换一张效果图」，改完只重跑环节一。",
    2: "满意请回复「确认 3D」进入环节三（材质与渲染）。想改就直接说，例如「桌子换圆桌」「吧台再高 10 厘米」「墙高改 3 米」「做个 1:50 沙盘」，改完只重跑环节二。",
    3: "满意就完成了。想改就直接说，例如「地板深一点」「换竖屏视频」「从入口角度再出一张」「出一张宣传效果图」，改完只重跑环节三。",
}


def run(args: list[str]) -> tuple[int, str]:
    p = subprocess.run([sys.executable, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout + p.stderr).strip()


def embed(path: Path) -> str:
    """图片压成 JPEG 内嵌进报告：报告单独发给别人、或在预览窗口里打开也能看到图（相对路径会失效）。"""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((960, 960))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class Stage:
    def __init__(self, n: int, out: Path, lay: dict):
        self.n, self.out, self.lay = n, out, lay
        self.dir = out / STAGE_DIR[n]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps, self.images, self.links = [], [], []
        self.t0 = time.perf_counter()
        self.report_path = self.dir / f"{STAGE_SHORT[n]}报告.html"

    def step(self, title, args):
        t = time.perf_counter()
        code, text = run(args)
        ok = code == 0
        self.steps.append({"title": title, "ok": ok, "seconds": round(time.perf_counter() - t, 1), "log": text[-1500:]})
        print(f"{'通过' if ok else '不通过'} | {title} | {self.steps[-1]['seconds']} 秒")
        if not ok:
            print(text[-800:])
        return ok

    def finish(self) -> int:
        ok = all(s["ok"] for s in self.steps)
        (self.dir / "指纹.txt").write_text(fingerprint(self.lay, self.n) if ok else "未通过", encoding="utf-8")
        self.report(ok)
        print(f"{STAGE_NAME[self.n]}报告：{self.report_path}")
        print(f"{STAGE_NAME[self.n]}{'通过，等用户确认或提修改' if ok else '没通过，先修再给用户看'}")
        return 0 if ok else 1

    def report(self, ok: bool):
        name = self.lay.get("name", "店铺").replace("平面布置图", "") or "店铺"
        rows = "".join(
            f"<tr class='{'ok' if s['ok'] else 'bad'}'><td>{'✓' if s['ok'] else '✗'}</td><td>{html.escape(s['title'])}</td>"
            f"<td>{s['seconds']} 秒</td><td><details><summary>输出</summary><pre>{html.escape(s['log'])}</pre></details></td></tr>"
            for s in self.steps)
        gallery = "".join(f"<figure><img src='{embed(p)}' alt='{html.escape(t)}'><figcaption>{html.escape(t)}</figcaption></figure>"
                          for t, p in self.images if p.exists())
        links = "".join(f"<li><a href='{html.escape(p.relative_to(self.dir).as_posix())}'>{html.escape(t)}</a></li>"
                        for t, p in self.links if p.exists())
        stale = [STAGE_NAME[k] for k in range(self.n + 1, 4)
                 if (self.out / STAGE_DIR[k] / "指纹.txt").exists()
                 and (self.out / STAGE_DIR[k] / "指纹.txt").read_text(encoding="utf-8") != fingerprint(self.lay, k)]
        stale_html = (f"<p class='warn'>生成本报告时：{'、'.join(stale)} 的成品还是按旧数据做的，已过期，"
                      f"确认本环节后要按顺序重跑。</p>" if stale else "")
        page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(name)} · {STAGE_NAME[self.n]}</title>
<style>body{{font-family:"Microsoft YaHei","PingFang SC",sans-serif;margin:24px;color:#2b2b2b;background:#faf9f7;max-width:1000px}}
h1{{font-size:22px}} .tag{{display:inline-block;padding:4px 12px;border-radius:12px;color:#fff;background:{'#2e7d4f' if ok else '#b3402a'}}}
.next{{background:#fff;border-left:4px solid #2e7d4f;padding:12px 16px;margin:16px 0}} .warn{{color:#b3402a}}
table{{border-collapse:collapse;width:100%;background:#fff}} td{{border-bottom:1px solid #eee;padding:8px;vertical-align:top}}
tr.bad td{{background:#fdecea}} pre{{white-space:pre-wrap;font-size:12px;max-height:240px;overflow:auto}}
figure{{display:inline-block;margin:8px;vertical-align:top}} img{{max-width:460px;width:100%;border:1px solid #ddd;border-radius:6px}}
figcaption{{text-align:center;font-size:13px;color:#666}} li{{margin:4px 0}}</style></head><body>
<h1>{html.escape(name)} · {STAGE_NAME[self.n]} <span class="tag">{'本环节通过' if ok else '有检查没通过'}</span></h1>
<p>用时 {round(time.perf_counter() - self.t0, 1)} 秒 · 生成于 {time.strftime('%Y-%m-%d %H:%M')}</p>{stale_html}
<div class="next">{html.escape(NEXT_HINT[self.n]) if ok else '先按下面没通过的那一步修改，再重跑本环节。'}</div>
<h2>本环节成品</h2><ul>{links}</ul>
<h2>图片</h2>{gallery}
<h2>检查结果</h2><table>{rows}</table></body></html>"""
        self.report_path.write_text(page, encoding="utf-8")


def upstream_ok(out: Path, lay: dict, n: int) -> bool:
    """下游开工前确认上游环节做过、通过、且和当前布局一致。"""
    for k in range(1, n):
        f = out / STAGE_DIR[k] / "指纹.txt"
        if not f.exists():
            print(f"{STAGE_NAME[k]}还没做，先跑 --stage {k}", file=sys.stderr)
            return False
        if f.read_text(encoding="utf-8") != fingerprint(lay, k):
            print(f"{STAGE_NAME[k]}的成品和当前布局不一致（布局改过或上次没通过），先重跑 --stage {k}", file=sys.stderr)
            return False
    return True


def render_previews(st: "Stage", lay: dict, a, glb: Path, prefix: str) -> None:
    """俯视 + 入口两张渲染预览（带画面检查）。环节二出白模，环节三出材质版。"""
    common = [str(HERE / "render_showcase.py"), str(glb), "--aspect", a.aspect] + (["--blender", a.blender] if a.blender else [])
    door_azim = ENTRANCE_AZIM[lay["door"]["wall"]]
    for view, elev, azim in (("俯视", 50, door_azim - 30), ("入口", 24, door_azim)):
        sub = st.dir / f"{prefix}-{view}"
        if st.step(f"{prefix}渲染·{view}", common + ["--out", str(sub), "--mode", "preview", "--elev", str(elev), "--azim", str(azim)]):
            if "注意" in st.steps[-1]["log"]:  # 画面检查报警：过曝、太暗或看不到主体
                st.steps[-1]["ok"] = False
                print("不通过 | 画面检查报警，见报告")
        st.images.append((f"{prefix}·{view}", sub / "渲染预览.png"))


def stage1(out: Path, lay: dict, a) -> int:
    st = Stage(1, out, lay)
    d = st.dir
    if a.chosen and Path(a.chosen).is_file():
        src = Path(a.chosen)
        for old in d.glob("选定效果图.*"):
            old.unlink()
        shutil.copy(src, d / f"选定效果图{src.suffix}")
    chosen = next(iter(sorted(d.glob("选定效果图.*"))), None)
    st.step("平面图与复核", [str(HERE / "floor_plan.py"), str(out / "布局.json"), "--out", str(d)])
    if chosen:
        st.images.append(("选定效果图", chosen))
    else:
        st.steps.append({"title": "选定效果图", "ok": True, "seconds": 0,
                         "log": "没有提供选定的效果图（--chosen）。正式给用户做时应先出候选效果图让用户挑。"})
    st.images.append(("平面图", d / "平面图.png"))
    st.links += [("平面图网页预览（可缩放，先看这个）", d / "平面图预览.html"), ("平面图 PNG（发微信）", d / "平面图.png"),
                 ("平面图 DXF（给装修师傅/设计师）", d / "平面图.dxf"), ("复核表", d / "复核表.csv")]
    return st.finish()


def stage2(out: Path, lay: dict, a) -> int:
    if not upstream_ok(out, lay, 2):
        return 2
    st = Stage(2, out, lay)
    d = st.dir
    args = [str(HERE / "shop_3d.py"), str(out / "布局.json"), "--out", str(d), "--plain"]
    if a.sandbox:
        args += ["--sandbox", str(a.sandbox)]
    if st.step("3D 建模（白模）", args):
        W, D, T = lay["room"]["w"], lay["room"]["d"], lay["room"].get("wall", 120)
        fs = [f for f in lay["furniture"] if f.get("type") != "pendant_lamp"]  # 吊灯悬空，不并进实体
        x0 = min([-T] + [f["x"] for f in fs]); x1 = max([W + T] + [f["x"] + f["w"] for f in fs])
        y0 = min([-T] + [f["y"] for f in fs]); y1 = max([D + T] + [f["y"] + f["d"] for f in fs])
        wall_h = float(lay.get("build", {}).get("wall_h", 2800))
        st.step("尺寸与闭合检查", [str(HERE / "check_model.py"), str(d / "店铺.stl"), "--out", str(d), "--kind", "room",
                                 "--expect", f"{x1 - x0:g}x{y1 - y0:g}x{wall_h + 100:g}", "--title", "3D 白模"])
        if a.sandbox:
            st.step("沙盘能否打印", [str(HERE / "check_model.py"), str(d / f"沙盘_1比{a.sandbox:g}.stl"),
                                   "--out", str(d / "沙盘检查"), "--title", "沙盘"])
    if all(s["ok"] for s in st.steps) and not a.no_render:
        render_previews(st, lay, a, d / "店铺_展示_墙高1200.glb", "白模")
    st.links += [("3D 网页预览（可旋转，先看这个）", d / "店铺预览.html"), ("STEP（给设计师/工厂）", d / "店铺.step"),
                 ("STL（3D 打印/其他软件）", d / "店铺.stl"), ("家具款式与尺寸表", d / "部件尺寸.csv")]
    if a.sandbox:
        st.links.append((f"1:{a.sandbox:g} 沙盘 STL（3D 打印）", d / f"沙盘_1比{a.sandbox:g}.stl"))
    return st.finish()


def stage3(out: Path, lay: dict, a) -> int:
    if not upstream_ok(out, lay, 3):
        return 2
    st = Stage(3, out, lay)
    d = st.dir
    if st.step("上材质（网页预览）", [str(HERE / "shop_3d.py"), str(out / "布局.json"), "--out", str(d), "--glb-only"]):
        if not a.no_render:
            render_previews(st, lay, a, d / "店铺_展示_墙高1200.glb", "材质")
            door_azim = ENTRANCE_AZIM[lay["door"]["wall"]]
            common = [str(HERE / "render_showcase.py"), str(d / "店铺_展示_墙高1200.glb"), "--aspect", a.aspect] +                 (["--blender", a.blender] if a.blender else [])
            if a.final and all(s["ok"] for s in st.steps):
                st.step("正式展示图与旋转视频", common + ["--out", str(d / "展示"), "--mode", "final",
                                                       "--elev", "50", "--azim", str(door_azim - 30)])
                st.images.append(("正式展示图", d / "展示" / "展示图.png"))
        else:
            st.steps.append({"title": "渲染", "ok": True, "seconds": 0, "log": "按 --no-render 跳过；装好 Blender 后重跑本环节即可"})
    for f in sorted(d.glob("宣传图/*.png")):
        st.images.append(("宣传效果图（生图上色，请与渲染图核对布局）", f))
    st.links += [("带材质的 3D 网页预览（可旋转，先看这个）", d / "店铺预览.html"), ("展示图", d / "展示" / "展示图.png"),
                 ("旋转视频", d / "展示" / "转台视频.mp4"), ("GLB（其他 3D 软件）", d / "店铺.glb")]
    return st.finish()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("layout")
    ap.add_argument("--out", required=True)
    ap.add_argument("--stage", type=int, choices=[1, 2, 3])
    ap.add_argument("--all", action="store_true", help="三个环节一口气跑完（讲师自检用）")
    ap.add_argument("--chosen", help="环节一：用户选定的效果图")
    ap.add_argument("--sandbox", type=float, help="环节二：另出 1:N 桌面沙盘")
    ap.add_argument("--final", action="store_true", help="环节三：另出正式展示图和旋转视频")
    ap.add_argument("--aspect", default="16:9", choices=["16:9", "9:16", "1:1"])
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--blender")
    a = ap.parse_args()
    if not a.stage and not a.all:
        print("要指定 --stage 1/2/3（正常给用户做）或 --all（自检）", file=sys.stderr)
        return 2
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        lay = json.loads(Path(a.layout).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"布局文件读不了：{e}", file=sys.stderr)
        return 2
    if Path(a.layout).resolve() != (out / "布局.json"):
        (out / "布局.json").write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding="utf-8")
    runners = {1: stage1, 2: stage2, 3: stage3}
    for n in ([1, 2, 3] if a.all else [a.stage]):
        code = runners[n](out, lay, a)
        if code:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
