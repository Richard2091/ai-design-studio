"""一键自检：4 个店型按三个环节跑完，小物件示例，6 组坏输入要被拦住，修改流程（上游改了下游必须重跑）要符合预期。

用法：python self_test.py [--out 目录] [--no-render]
什么时候跑：改了任何脚本之后；开课前在学员电脑上确认环境；Agent 第一次在新电脑上用本 Skill 时。
通过标准：4 个正常店型全流程通过、小物件示例建模与检查通过，6 组坏输入全部在预期的那一步被拦下。退出码 0 = 全部达标。
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
CASES = HERE.parent / "assets" / "cases"


def pipeline(layout: Path, out: Path, render: bool) -> tuple[int, str]:
    args = [sys.executable, str(HERE / "run_pipeline.py"), str(layout), "--out", str(out), "--all"]
    args += ["--sandbox", "50"] if render else ["--no-render"]
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


def bad_cases(base: dict) -> list[tuple[str, dict, str]]:
    """(名称, 布局, 应该在哪一步被拦下的关键词)"""
    out = []
    lay = copy.deepcopy(base)
    lay["furniture"][3]["y"] = 900                          # 桌子挪到门口
    out.append(("门一开撞到家具", lay, "平面图与复核"))
    lay = copy.deepcopy(base)
    lay["furniture"][3]["x"] = lay["furniture"][2]["x"] + 300  # 两张桌子叠在一起
    out.append(("家具重叠", lay, "平面图与复核"))
    lay = copy.deepcopy(base)
    lay["furniture"][0]["x"] = 5000                          # 吧台伸出右墙
    out.append(("家具超出房间", lay, "平面图与复核"))
    lay = copy.deepcopy(base)
    lay["room"]["w"], lay["room"]["d"] = 6, 4                # 把米当成毫米
    out.append(("单位写成米", lay, "平面图与复核"))
    lay = copy.deepcopy(base)
    lay["furniture"].append({"name": "悬空箱", "type": "box", "x": 4500, "y": 3000, "w": 400, "d": 400, "h": 300, "z": 600})
    out.append(("悬空零件", lay, "3D 建模"))
    lay = copy.deepcopy(base)
    del lay["door"]
    out.append(("缺少门的信息", lay, "平面图与复核"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path.home() / ".ai-design-studio" / "self_test"))
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    rows, ok_all = [], True

    for case in sorted(CASES.glob("*.json")):
        code, log = pipeline(case, out / "正常" / case.stem, not a.no_render)
        ok = code == 0
        ok_all &= ok
        rows.append(("正常", case.stem, "全流程通过" if ok else "没通过", ok))
        print(f"{'达标' if ok else '不达标'} | 正常店型 {case.stem} | {log.strip().splitlines()[-1] if log.strip() else ''}")

    # 自由发挥：小物件示例建模 + 检查（闭合、尺寸、打印机、网页预览）
    obj_dir = out / "正常" / "猫咪手机支架"
    p1 = subprocess.run([sys.executable, str(HERE.parent / "assets" / "part_example_cat_stand.py"), "--out", str(obj_dir)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    p2 = subprocess.run([sys.executable, str(HERE / "check_model.py"), str(obj_dir / "模型.stl"), "--out", str(obj_dir),
                         "--expect", "90x75x105", "--title", "猫咪手机支架"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok = p1.returncode == 0 and p2.returncode == 0 and (obj_dir / "模型预览.html").exists()
    ok_all &= ok
    rows.append(("正常", "小物件·猫咪手机支架", "建模与检查通过" if ok else "没通过", ok))
    print(f"{'达标' if ok else '不达标'} | 小物件 猫咪手机支架 | {(p2.stdout or p1.stderr).strip().splitlines()[-1]}")

    base = json.loads((CASES / "奶茶店.json").read_text(encoding="utf-8"))
    bad_dir = out / "坏输入"
    bad_dir.mkdir(parents=True, exist_ok=True)
    for name, lay, where in bad_cases(base):
        f = bad_dir / f"{name}.json"
        f.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
        code, log = pipeline(f, bad_dir / name, render=False)
        caught = code != 0 and any(l.startswith("不通过") and where in l for l in log.splitlines())
        ok_all &= caught
        rows.append(("坏输入", name, f"在「{where}」被拦下" if caught else "没被拦下", caught))
        print(f"{'达标' if caught else '不达标'} | 坏输入 {name} | 预期在「{where}」拦下，{'已拦下' if caught else '没拦下'}")

    # 修改流程：上游改了，下游必须被拦下，按顺序重跑后恢复
    flow = out / "修改流程"
    lay = json.loads((CASES / "奶茶店.json").read_text(encoding="utf-8"))
    flow.mkdir(parents=True, exist_ok=True)
    j = flow / "布局.json"
    j.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    run = lambda *x: subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), str(j), "--out", str(flow), "--no-render", *x],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
    checks = [("环节一到三依次通过", run("--stage", "1") == 0 and run("--stage", "2") == 0 and run("--stage", "3") == 0)]
    lay["furniture"][2]["x"] = 1200  # 用户在环节一提修改：挪桌子
    j.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    checks.append(("改平面图后直接跑环节三被拦下", run("--stage", "3") == 2))
    checks.append(("按顺序重跑环节一到三后恢复", run("--stage", "1") == 0 and run("--stage", "2") == 0 and run("--stage", "3") == 0))
    lay["furniture"][0]["h"] = 1200  # 用户在环节二提修改：吧台加高
    j.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    checks.append(("改 3D 后环节一仍有效、环节三被拦下", run("--stage", "3") == 2 and run("--stage", "2") == 0))
    lay["palette"]["floor"] = "#B08C68"  # 用户在环节三提修改：换地板颜色
    j.write_text(json.dumps(lay, ensure_ascii=False), encoding="utf-8")
    checks.append(("改材质只重跑环节三即可", run("--stage", "3") == 0))
    for title, ok in checks:
        ok_all &= ok
        rows.append(("修改流程", title, "符合预期" if ok else "不符合", ok))
        print(f"{'达标' if ok else '不达标'} | 修改流程 {title}")

    # 塑胶件（主线）：三个环节跑通；改几何时工程图同步；只改颜色只需重跑环节三；工程图尺寸自检
    part_dir = out / "塑胶件"
    pj = part_dir / "产品.json"
    part_dir.mkdir(parents=True, exist_ok=True)
    base_p = json.loads((HERE.parent / "assets" / "parts" / "蓝牙音箱.json").read_text(encoding="utf-8"))
    pj.write_text(json.dumps(base_p, ensure_ascii=False), encoding="utf-8")
    runp = lambda *x: subprocess.run([sys.executable, str(HERE / "run_part.py"), str(pj), "--out", str(part_dir),
                                      *(["--no-render"] if a.no_render else []), *x],
                                     capture_output=True, text=True, encoding="utf-8", errors="replace")
    r = runp("--all")
    pchecks = [("塑胶件三个环节通过", r.returncode == 0), ("工程图尺寸自检通过", "尺寸自检通过" in (r.stdout + r.stderr) or r.returncode == 0)]
    base_p["wall"] = 2.4  # 在环节二改壁厚
    pj.write_text(json.dumps(base_p, ensure_ascii=False), encoding="utf-8")
    pchecks.append(("改几何后直接跑环节三被拦下", runp("--stage", "3").returncode == 2))
    r2 = runp("--stage", "2")
    pchecks.append(("重跑环节二时工程图自动同步", r2.returncode == 0 and "同步重出" in r2.stdout))
    base_p["colors"]["lower"] = "#8A6F5A"  # 在环节三换下壳颜色
    pj.write_text(json.dumps(base_p, ensure_ascii=False), encoding="utf-8")
    pchecks.append(("只改颜色直接重跑环节三即可", runp("--stage", "3").returncode == 0))
    for title, ok in pchecks:
        ok_all &= ok
        rows.append(("塑胶件", title, "符合预期" if ok else "不符合", ok))
        print(f"{'达标' if ok else '不达标'} | 塑胶件 {title}")

    total = round(time.perf_counter() - t0, 1)
    lines = ["# AI 设计工坊自检结果", "", f"时间：{time.strftime('%Y-%m-%d %H:%M')}，用时 {total} 秒", "",
             "| 类别 | 用例 | 结果 | 达标 |", "|---|---|---|---|"]
    lines += [f"| {k} | {n} | {r} | {'是' if o else '否'} |" for k, n, r, o in rows]
    (out / "自检结果.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"自检结果：{out / '自检结果.md'}，用时 {total} 秒")
    print("全部达标" if ok_all else "有用例不达标，先修再给学员用")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
