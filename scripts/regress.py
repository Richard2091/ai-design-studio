"""一键回归：改了 cadkit、规则包或自检脚本之后跑一遍，全绿才给用户做。

用法：python scripts/regress.py [--quick] [--out 输出目录]
  1 pytest scripts/cadkit/tests
  2 self_test.py --no-render（店铺全流程 + 小物件 + 塑胶件自检；--quick 跳过）
  3 制图合规：现场用 cadkit.drawing 分别按 gb-drawing 与 iso-drawing 画图，drawing_check 必须 0 error
  4 规则包格式：standards/*.yaml 逐个 cadkit.standards.load
  5 全领域案例回归：钣金（U 形支架含展开与出图）、机加工（阶梯轴含剖视与公差出图）、注塑、3D 打印、室内布局通道
退出码 0 全部通过，1 有失败。不引用用户私有文件，不依赖 build/ 下的案例。
"""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def run(cmd, tail=15):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    out = (p.stdout + p.stderr).strip().splitlines()
    return p.returncode, "\n".join(out[-tail:])


def step_pytest(_out):
    return run([sys.executable, "-m", "pytest", str(HERE / "cadkit" / "tests"), "-q"])


def step_selftest(out):
    return run([sys.executable, str(HERE / "self_test.py"), "--no-render", "--out", str(out / "self_test")])


def step_compliance(out):
    """现场画小零件图，分别按 gb-drawing 和 iso-drawing（ISO 7200 版式）合规检查，均要求 0 error。"""
    from build123d import Box, Cylinder, Pos

    from cadkit.drawing import Drawing
    from cadkit.drawing_check import check

    part = Box(40, 30, 20) - Pos(0, 0, 0) * Cylinder(5, 20)
    msgs = []
    rc = 0
    for std in ("gb-drawing", "iso-drawing"):
        d = out / f"compliance_{std}"
        d.mkdir(parents=True, exist_ok=True)
        dw = Drawing(
            "回归小块", d, standard=std, model=None,
            图号="R-01", 材料="待确认", 设计="AI 出图", 审核="待设计确认", 单位="AI 设计工坊",
        )
        pg = dw.page()
        F = pg.view(part, "front", (110, 150), 2)
        F.no_label = True
        F.dim((-20, 0, 10), (20, 0, 10), offset=10, expect=40, src="回归脚本参数 L")
        F.dim((20, 0, -10), (20, 0, 10), offset=12, expect=20, src="回归脚本参数 H")
        T = pg.view(part, "top", (110, 70), 2)
        T.no_label = True
        T.dim((-20, -15, 10), (-20, 15, 10), offset=-10, expect=30, src="回归脚本参数 W")
        T.dim((-5, 0, 10), (5, 0, 10), offset=-40, text="%%c<>", expect=10, src="回归脚本参数 孔径")
        must = dw.save(pdf=False)
        dxf = next(d.glob("*.dxf"), None)
        if dxf is None:
            return 1, f"{std}: 没有产出 DXF"
        ev = check(str(dxf), std)
        errs = [i for i in ev.d["issues"] if i["level"] == "error"]
        msgs.append(f"{std}: save必须改 {len(must or [])} 条, error {len(errs)} 条")
        if errs or must:
            rc = 1
            for i in errs[:3]:
                msgs.append(f"  [{std}] {i['code']}: {i['message']}")
    return rc, "\n".join(msgs)


def step_packs(_out):
    from cadkit import STANDARDS_DIR, standards

    bad, n = [], 0
    for y in sorted(Path(STANDARDS_DIR).glob("*.yaml")):
        n += 1
        try:
            p = standards.load(y.stem, reload=True)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{y.name}: {e}")
        else:
            print(f"  {y.stem}: {len(p.rules) if hasattr(p, 'rules') else '?'} 条规则", file=sys.stderr)
    return (1 if bad or n == 0 else 0), (f"{n} 个规则包" if not bad else "\n".join(bad))


def _load_example(rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def step_domain_cases(out):
    """全领域案例回归：钣金支架 + 机加工阶梯轴 + 注塑壳体 + 3D 打印 + 室内布局通道。"""
    from build123d import Box, Pos
    from cadkit import check as ck

    failures = []
    summary = []

    # 1. 钣金示范案例（U 形支架：建模 + 展开 + 工艺检查 + 出图合规）
    sm_mod = _load_example("assets/examples/sheet_metal_bracket_example.py")
    sm_res = sm_mod.build_case(out / "domain_sheet_metal", pdf=False)
    sm_ok = not sm_res["sheet_metal_errors"] and not sm_res["drawing_errors"] and not sm_res["save_must_fix"]
    summary.append(f"钣金支架: {'通过' if sm_ok else '失败'} (展开 {sm_res['flat_length']:.2f} mm)")
    if not sm_ok:
        failures.append(f"钣金支架失败: {sm_res}")

    # 2. 机加工示范案例（阶梯传动轴：建模 + 内圆角检查 + 出图含剖视/公差/粗糙度合规）
    mc_mod = _load_example("assets/examples/machined_shaft_example.py")
    mc_res = mc_mod.build_case(out / "domain_machined_shaft", pdf=False)
    mc_ok = not mc_res["cnc_errors"] and not mc_res["drawing_errors"] and not mc_res["save_must_fix"]
    summary.append(f"机加工阶梯轴: {'通过' if mc_ok else '失败'}")
    if not mc_ok:
        failures.append(f"机加工阶梯轴失败: {mc_res}")

    # 3. 注塑塑胶工艺检查（壁厚 2.5 mm ABS 壳体）
    shell = Box(60, 40, 20) - Pos(0, 0, 2.5) * Box(55, 35, 20)
    ev_wall = ck.wall_thickness(shell, "injection-molding", material="ABS", samples=300)
    w_errs = [i for i in ev_wall.d["issues"] if i["level"] == "error"]
    summary.append(f"注塑壁厚: {'通过' if not w_errs else '失败'} (error {len(w_errs)})")
    if w_errs:
        failures.append(f"注塑壁厚失败: {w_errs}")

    # 4. 3D 打印可行性检查（FDM 盒体）
    ev_pr = ck.printability(shell, "additive-print", process="fdm", samples=300)
    p_errs = [i for i in ev_pr.d["issues"] if i["level"] == "error"]
    summary.append(f"3D打印可行性: {'通过' if not p_errs else '失败'} (error {len(p_errs)})")
    if p_errs:
        failures.append(f"3D打印失败: {p_errs}")

    # 5. 室内布局通道检查（宽通道合规店铺）
    sample_layout = {
        "room": {"w": 6000, "d": 5000, "h": 3000},
        "door": {"wall": "south", "offset": 2400, "width": 1200},
        "furniture": [
            {"name": "吧台", "type": "bar_counter", "x": 1800, "y": 4000, "w": 2400, "d": 800, "h": 1000},
            {"name": "展示柜", "type": "shelf", "x": 100, "y": 2000, "w": 500, "d": 1400, "h": 1600},
            {"name": "客桌1", "type": "table", "x": 4500, "y": 1600, "w": 800, "d": 800, "h": 750},
        ],
    }
    ev_aisle = ck.layout_aisles(sample_layout, "interior-layout")
    a_errs = [i for i in ev_aisle.d["issues"] if i["level"] == "error"]
    summary.append(f"室内布局通道: {'通过' if not a_errs else '失败'} (error {len(a_errs)})")
    if a_errs:
        failures.append(f"室内布局通道失败: {a_errs}")

    return (0 if not failures else 1), "\n".join(summary + failures)


def main():
    ap = argparse.ArgumentParser(description="一键回归")
    ap.add_argument("--quick", action="store_true", help="跳过店铺全流程自检")
    ap.add_argument("--out", default=None, help="输出目录（默认临时目录）")
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="regress_"))
    out.mkdir(parents=True, exist_ok=True)
    steps = [
        ("1 pytest cadkit 单元测试", step_pytest),
        ("2 self_test 店铺全流程", step_selftest),
        ("3 制图合规（GB + ISO 现场画图 + drawing_check）", step_compliance),
        ("4 规则包格式校验", step_packs),
        ("5 全领域案例回归（钣金/机加工/注塑/3D打印/布局）", step_domain_cases),
    ]
    rows = []
    for name, fn in steps:
        if a.quick and fn is step_selftest:
            rows.append((name, "跳过", 0.0, ""))
            continue
        t0 = time.time()
        try:
            rc, detail = fn(out)
        except Exception as e:  # noqa: BLE001
            rc, detail = 1, f"{type(e).__name__}: {e}"
        rows.append((name, "通过" if rc == 0 else "失败", time.time() - t0, detail))
    print("\n== 一键回归汇总 ==")
    for name, st, t, _ in rows:
        print(f"  [{st}] {name}  ({t:.1f}s)")
    failed = [r for r in rows if r[1] == "失败"]
    for name, _, _, detail in failed:
        print(f"\n-- {name} 失败详情（末尾）--\n{detail}")
    print(f"\n输出目录：{out}\n结果：{'全部通过' if not failed else f'{len(failed)} 项失败'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
