"""环境准备与体检：建独立 Python 环境，装好建模库，检查 Blender 和生图接口。

用法：python setup_env.py            第一次运行会建环境并安装（约 300 MB，几分钟）
      python setup_env.py --check    只检查，不安装
完成后打印"以后运行脚本用这个 Python"的路径，Skill 里所有脚本都用它运行。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

HOME = Path.home() / ".ai-design-studio"
VENV = HOME / "venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
# build123d 与 CadQuery 依赖不同版本的几何内核，装在同一环境会互相破坏（2026-12-11 实测），只装 build123d
PACKAGES = ["build123d", "ezdxf", "trimesh", "matplotlib", "pillow", "pyyaml"]  # pyyaml：读 standards/*.yaml 规则包
OK_VERSIONS = [(3, 12), (3, 11), (3, 10)]
# ISO 工程字体：本机没有 isocpeur 时，PNG / PDF 用 osifont 渲染（LGPL-3.0 with font exception，见 README"致谢与第三方"）
FONT_DIR = HOME / "fonts"
OSIFONT = ("osifont-lgpl3fe.ttf",
           "https://raw.githubusercontent.com/hikikomori82/osifont/master/osifont-lgpl3fe.ttf")


def install_fonts() -> tuple[bool, str]:
    """下载 osifont 到 ~/.ai-design-studio/fonts/。失败只返回提示，不影响其他安装。"""
    import urllib.request
    dest = FONT_DIR / OSIFONT[0]
    if dest.is_file() and dest.stat().st_size > 50000:
        return True, f"已有 {dest}"
    try:
        FONT_DIR.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(OSIFONT[1], timeout=60) as r:
            data = r.read()
        if len(data) < 50000 or data[:4] not in (bytes([0, 1, 0, 0]), b"true", b"OTTO"):
            return False, "下载内容不是字体文件"
        dest.write_bytes(data)
        return True, f"已下载 {dest}（{len(data)} 字节）"
    except Exception as ex:  # 网络、权限等任何原因：只提示，不中断安装
        return False, f"{type(ex).__name__}: {ex}"


def find_base_python() -> list[str] | None:
    if sys.version_info[:2] in OK_VERSIONS:
        return [sys.executable]
    if os.name == "nt" and shutil.which("py"):
        for major, minor in OK_VERSIONS:
            if subprocess.run(["py", f"-{major}.{minor}", "-c", "1"], capture_output=True).returncode == 0:
                return ["py", f"-{major}.{minor}"]
    for name in ("python3.12", "python3.11", "python3.10"):
        if shutil.which(name):
            return [name]
    return None


def check() -> list[tuple[str, bool, str]]:
    rows = []
    if PY.exists():
        r = subprocess.run([str(PY), "-c", "import build123d, ezdxf, trimesh, matplotlib, PIL, yaml;"
                            "print(build123d.__version__, ezdxf.__version__)"], capture_output=True, text=True)
        rows.append(("建模库", r.returncode == 0,
                     f"build123d / ezdxf {r.stdout.strip()}" if r.returncode == 0 else r.stderr.strip()[-200:]))
    else:
        rows.append(("建模库", False, "还没安装，运行 python setup_env.py"))
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    from render_showcase import find_blender  # noqa: E402
    b = find_blender(None)
    rows.append(("Blender（3D 展示视频才需要）", bool(b),
                 b or "没找到：到 https://www.blender.org/download/ 下载，或设置环境变量 BLENDER_PATH"))
    fp = FONT_DIR / OSIFONT[0]
    rows.append(("ISO 工程字体 osifont（可选）", True,
                 str(fp) if fp.is_file() else "没有：运行 python setup_env.py 下载；缺它时 PNG/PDF 用 Arial"))
    has_api = bool(os.environ.get("IMAGE_API_BASE") and os.environ.get("IMAGE_API_KEY"))
    rows.append(("生图接口（可选）", True, "已配置" if has_api else "未配置：用 Codex 自带生图或网页生图即可"))
    non_ascii = any(ord(c) > 127 for c in str(Path.cwd()))
    rows.append(("工作目录", True, f"{Path.cwd()}" + ("（含中文，脚本已处理）" if non_ascii else "")))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if not a.check and not PY.exists():
        base = find_base_python()
        if not base:
            print("需要 Python 3.10~3.12。请到 https://www.python.org/downloads/ 安装 3.12，装时勾选 Add to PATH，然后重跑。")
            return 2
        HOME.mkdir(parents=True, exist_ok=True)
        print(f"正在建环境：{VENV}")
        subprocess.run(base + ["-m", "venv", str(VENV)], check=True)
        subprocess.run([str(PY), "-m", "pip", "install", "-q", "--upgrade", "pip"], check=True)
        print("正在安装建模库（约 300 MB，几分钟）……")
        r = subprocess.run([str(PY), "-m", "pip", "install", "-q", *PACKAGES])
        if r.returncode:
            print("安装失败：检查网络后重跑；国内网络可加镜像：pip 的 -i 参数")
            return 1
    if not a.check:
        ok_f, msg_f = install_fonts()
        print(("字体 osifont：" + msg_f) if ok_f else f"提示：osifont 没下载成功（{msg_f}），PNG/PDF 数字字母将用 Arial 代替，不影响出图。")
    rows = check()
    for name, ok, detail in rows:
        print(f"{'通过' if ok else '缺少'} | {name} | {detail}")
    print(f"以后运行脚本用这个 Python：{PY}")
    return 0 if rows[0][1] else 1


if __name__ == "__main__":
    sys.exit(main())
