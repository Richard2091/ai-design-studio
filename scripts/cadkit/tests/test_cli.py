"""cadkit 命令行与预览：摘要先行、证据格式字段齐全且 sha256 正确、三类报错的退出码、check-drawing 转调、不吞错。"""
from __future__ import annotations

import hashlib
import importlib.machinery
import json
import subprocess
import sys
import types

import pytest
from cadkit_test_parts import SCRIPTS, block_step, cup, cup_step, make_block, zh_dir  # noqa: F401

from cadkit import evidence
from cadkit.__main__ import main
from cadkit.errors import EXIT_CODES

TOP_KEYS = {"schema", "tool", "tool_version", "created", "inputs", "units", "params", "summary",
            "measurements", "issues", "outputs", "details", "coverage", "status", "error"}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_inspect_summary_evidence(cup_step, zh_dir, capsys):
    out = zh_dir / "证据" / "总览.json"
    assert main(["inspect", "summary", str(cup_step), "--json", str(out)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("外形 20.0×20.0×12.0 mm")  # 第一行是一句话摘要
    assert lines[1].startswith("证据已写入")
    detail = json.loads("\n".join(lines[2:]))
    d = evidence.load(out)
    assert set(d) == TOP_KEYS
    assert d["tool"] == "measure.summary" and d["status"] == "ok" and d["error"] is None
    assert d["inputs"] == [{"role": "model", "path": str(cup_step), "sha256": sha(cup_step)}]
    assert d["params"]["flip"] is False and "placement" in d["params"]
    assert d["units"] == {"length": "mm", "angle": "deg"}
    for m in d["measurements"]:
        assert m["basis"] in evidence.BASES and m["method"] and m["unit"]
    assert detail["外形"]["Z"] == 12.0
    assert d["details"] == detail and d["outputs"] == []  # 完整结果放 details


@pytest.mark.parametrize("what,extra,tool", [
    ("faces", [], "measure.faces"),
    ("section", ["--origin", "0,0,3", "--normal", "0,0,1"], "measure.section"),
    ("ray", ["--point", "0,0,5", "--dir", "0,1,0"], "measure.ray"),
])
def test_inspect_other_commands(cup_step, zh_dir, capsys, what, extra, tool):
    out = zh_dir / f"{what}.json"
    assert main(["inspect", what, str(cup_step), "--flip", "--brief", "--json", str(out), *extra]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == 2  # --brief：只有摘要和证据路径
    d = evidence.load(out)
    assert d["tool"] == tool and d["measurements"] and d["params"]["flip"] is True


def test_ray_method_text(cup_step, zh_dir):
    out = zh_dir / "ray2.json"
    main(["inspect", "ray", str(cup_step), "--point", "0,0,5", "--dir", "0,1,0", "--brief", "--json", str(out)])
    m = evidence.load(out)["measurements"][0]
    assert m["method"] == "射线 (0,0,5)→(0,1,0) 第 1 次穿入到穿出实体的距离" and m["value"] == 4.0


def test_mesh_check_and_hash(zh_dir, capsys):
    from cadkit.io import export_stl
    stl = export_stl(make_block(), zh_dir / "体检.stl")
    out = zh_dir / "体检.json"
    assert main(["mesh-check", str(stl), "--json", str(out)]) == 0
    assert capsys.readouterr().out.startswith("闭合，破边 0、连通块 1")
    d = evidence.load(out)
    assert d["inputs"][0]["sha256"] == sha(stl)
    assert main(["hash", str(stl), "--brief"]) == 0
    assert capsys.readouterr().out.split()[1] == sha(stl)


def test_preview_3d_2d(zh_dir, capsys):
    import ezdxf
    from cadkit.io import export_glb, export_stl
    stl = export_stl(make_block(), zh_dir / "预览.stl")
    glb = export_glb([(make_block(), "#E6C9A0", "wood", "块")], zh_dir / "预览.glb")
    for src in (stl, glb):
        out = zh_dir / f"{src.stem}{src.suffix}.html"
        assert main(["preview", "3d", str(src), "--out", str(out), "--brief", "--json", str(out) + ".json"]) == 0
        page = out.read_text(encoding="utf-8")
        assert "const M={" in page and "http://" not in page and "https://" not in page
        d = evidence.load(str(out) + ".json")
        assert d["tool"] == "preview.3d" and "out" not in d["params"]
        assert d["outputs"] == [{"role": "preview_html", "path": str(out), "sha256": sha(out)}]
    doc = ezdxf.new()
    doc.modelspace().add_circle((0, 0), 50)
    dxf = zh_dir / "预览图.dxf"
    doc.saveas(dxf)
    out = zh_dir / "预览图.html"
    assert main(["preview", "2d", str(dxf), "--out", str(out), "--brief"]) == 0
    assert "<svg" in out.read_text(encoding="utf-8")
    assert capsys.readouterr().out.startswith("已生成网页预览")


def test_preview_glb_colors_back_to_srgb(zh_dir):
    from cadkit.io import export_glb
    from cadkit.preview import load_meshes
    glb = export_glb([(make_block(), "#E6C9A0", "wood", "块")], zh_dir / "颜色.glb")
    ((v, f, rgb, kind),) = load_meshes(glb, "#000000")
    assert kind == "wood"
    assert all(abs(a - b) <= 1 for a, b in zip(rgb, (0xE6, 0xC9, 0xA0)))
    assert v[:, 2].min() == pytest.approx(0, abs=1e-6) and v[:, 2].max() == pytest.approx(8, abs=1e-6)


# ---------- 三类报错与退出码 ----------
def test_exit_input_error_writes_evidence(zh_dir, capsys):
    out = zh_dir / "错.json"
    code = main(["inspect", "summary", str(zh_dir / "不存在.stp"), "--json", str(out)])
    assert code == EXIT_CODES["input"] == 2
    err = capsys.readouterr().err
    assert "错误（输入不对）" in err and "下一步" in err
    d = evidence.load(out)
    assert d["status"] == "error" and d["error"]["category"] == "input" and d["error"]["next_step"]
    assert d["inputs"][0]["sha256"] is None


def test_exit_input_error_bad_vector(cup_step):
    assert main(["inspect", "ray", str(cup_step), "--dir", "0,0"]) == 2
    assert main(["inspect", "ray", str(cup_step), "--dir", "0,0,0"]) == 2


def test_exit_broken_mesh(zh_dir):
    p = zh_dir / "坏网格.stl"
    p.write_text("garbage", encoding="utf-8")
    assert main(["mesh-check", str(p)]) == 2


def test_exit_unsupported(zh_dir):
    p = zh_dir / "图纸.dwg"
    p.write_bytes(b"AC1027")
    assert main(["preview", "2d", str(p), "--out", str(zh_dir / "x.html")]) == EXIT_CODES["unsupported"] == 3
    assert main(["inspect", "summary", str(p)]) == 3


def test_exit_dependency(monkeypatch, zh_dir):
    from cadkit.io import export_stl
    stl = export_stl(make_block(), zh_dir / "缺依赖.stl")
    monkeypatch.setitem(sys.modules, "trimesh", None)  # 模拟没装 trimesh
    out = zh_dir / "缺依赖.json"
    assert main(["mesh-check", str(stl), "--json", str(out)]) == EXIT_CODES["dependency"] == 4
    assert "setup_env.py" in evidence.load(out)["error"]["next_step"]


def test_check_drawing_missing(monkeypatch, capsys):
    import cadkit.__main__ as cli
    monkeypatch.delitem(sys.modules, "cadkit.drawing_check", raising=False)
    monkeypatch.setattr(cli.importlib.util, "find_spec", lambda name: None)
    assert main(["check-drawing", "图.dxf"]) == 4
    assert "drawing_check" in capsys.readouterr().err


def test_check_drawing_forwards(monkeypatch):
    got = {}
    mod = types.ModuleType("cadkit.drawing_check")
    mod.__spec__ = importlib.machinery.ModuleSpec("cadkit.drawing_check", None)
    mod.main = lambda argv: got.setdefault("argv", argv) and 7
    monkeypatch.setitem(sys.modules, "cadkit.drawing_check", mod)
    assert main(["check-drawing", "图.dxf", "--std", "GB"]) == 7
    assert got["argv"] == ["图.dxf", "--std", "GB"]


def test_other_exceptions_are_not_swallowed(monkeypatch, cup_step):
    import cadkit.measure as m

    def boom(*a, **k):
        raise RuntimeError("内部错误")
    monkeypatch.setattr(m, "summary", boom)
    with pytest.raises(RuntimeError, match="内部错误"):
        main(["inspect", "summary", str(cup_step)])


# ---------- 子进程：两种入口、中文输出、退出码 ----------
@pytest.mark.parametrize("entry", [["cadkit_cli.py"], ["-m", "cadkit"]])
def test_subprocess_entries(entry, cup_step, zh_dir):
    args = [sys.executable, *([str(SCRIPTS / entry[0])] if entry[0].endswith(".py") else entry)]
    p = subprocess.run([*args, "inspect", "summary", str(cup_step), "--brief"], cwd=SCRIPTS,
                       capture_output=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("外形 20.0×20.0×12.0 mm")
    p = subprocess.run([*args, "hash", str(zh_dir / "没有这个文件.stp")], cwd=SCRIPTS, capture_output=True, encoding="utf-8")
    assert p.returncode == 2 and "找不到文件" in p.stderr


def test_step_inspect_cli_unchanged(cup_step, zh_dir):
    """兼容入口：原命令行用法和输出格式不变（--json 写原始结果，不是证据）。"""
    out = zh_dir / "旧入口.json"
    p = subprocess.run([sys.executable, str(SCRIPTS / "step_inspect.py"), str(cup_step), "summary", "--json", str(out)],
                       capture_output=True, encoding="utf-8")
    assert p.returncode == 0 and p.stdout.strip() == f"已写入 {out}"
    from cadkit.io import load_step
    from cadkit.measure import summary
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(json.dumps(summary(load_step(cup_step)), ensure_ascii=False))
