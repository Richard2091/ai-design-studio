"""一键回归：改了 cadkit、规则包或自检脚本之后跑一遍，全绿才给用户做。

用法：python scripts/regress.py [--quick] [--out 输出目录]
  1 pytest scripts/cadkit/tests
  2 self_test.py --no-render（店铺全流程自检；--quick 跳过）
  3 合规：现场用 cadkit.drawing 画一张小零件图，drawing_check 必须 0 error
  4 规则包格式：standards/*.yaml 逐个 cadkit.standards.load
退出码 0 全部通过，1 有失败。不引用用户私有文件，不依赖 build/ 下的案例。
"""
from __future__ import annotations

import argparse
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
    """现场画一张小零件图（带孔的矩形块），按 gb-drawing 合规检查，要求 0 error。"""
    from build123d import Box, Cylinder, Pos

    from cadkit.drawing import Drawing
    from cadkit.drawing_check import check
    from cadkit.evidence import Evidence  # noqa: F401

    part = Box(40, 30, 20) - Pos(0, 0, 0) * Cylinder(5, 20)
    d = out / "compliance"
    d.mkdir(parents=True, exist_ok=True)
    dw = Drawing("回归小块", d, standard="gb-drawing", model=None, 图号="R-01", 材料="待确认", 设计="AI 出图", 审核="待设计确认")
    pg = dw.page()
    F = pg.view(part, "front", (110, 150), 2)
    F.no_label = True
    F.dim((-20, 0, 10), (20, 0, 10), offset=10, expect=40, src="回归脚本参数 L")
    F.dim((20, 0, -10), (20, 0, 10), offset=12, expect=20, src="回归脚本参数 H")
    T = pg.view(part, "top", (110, 70), 2)
    T.no_label = True
    T.dim((-20, -15, 10), (-20, 15, 10), offset=-10, expect=30, src="回归脚本参数 W")
    T.dim((-5, 0, 10), (5, 0, 10), offset=-14, text="%%c<>", expect=10, src="回归脚本参数 孔径")
    must = dw.save(pdf=False)
    dxf = next(d.glob("*.dxf"), None)
    if dxf is None:
        return 1, "没有产出 DXF"
    ev = check(str(dxf), "gb-drawing")
    errs = [i for i in ev.d["issues"] if i["level"] == "error"]
    msg = f"DXF {dxf.name}；save 必须改 {len(must or [])} 条；drawing_check error {len(errs)} 条"
    for i in errs[:5]:
        msg += f"\n  {i['code']}: {i['message']}"
    return (0 if not errs else 1), msg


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


def main():
    ap = argparse.ArgumentParser(description="一键回归")
    ap.add_argument("--quick", action="store_true", help="跳过店铺全流程自检")
    ap.add_argument("--out", default=None, help="输出目录（默认临时目录）")
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="regress_"))
    out.mkdir(parents=True, exist_ok=True)
    steps = [("1 pytest cadkit 单元测试", step_pytest), ("2 self_test 店铺全流程", step_selftest),
             ("3 制图合规（现场画图 + drawing_check）", step_compliance), ("4 规则包格式校验", step_packs)]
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
