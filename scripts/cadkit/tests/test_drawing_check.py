"""cadkit.drawing_check + cadkit.standards：现场造一张全合规的最小 A3 图（零 error、零 warning），
再造若干张各违反一条的图，每张必须报出对应 code、且不多报别的 error——证明既不漏报也不误报。"""
from __future__ import annotations

import json

import ezdxf
import pytest
from ezdxf import units

from cadkit import STANDARDS_DIR, standards
from cadkit.drawing_check import check, main
from cadkit.errors import InputError, UnsupportedError

A3 = (420.0, 297.0)


def build(path, *, sheet=A3, a=25.0, c=5.0, tb_h=56.0, thick=50, thin=25, thin_color=3, cjk_font="simfang.ttf",
          cjk_width=0.7, frame_layer="01粗实线", center_layer=("05细点画线", 1, None), drop_mark=None,
          drop_field=None, scale="1:1", angle_horizontal=True, insunits=units.MM, cjk_small=None,
          label_width=None, scale_below=False, body_h=5.0, side_view=True, extra=None):
    """最小 A3 零件图：边界、留装订边图框、对中符号、180×56 标题栏（四个区的栏目）、两个视图、线性和角度标注。
    side_view=False 去掉右侧视图，图面全挤在左边（版面均衡 layout.balance 的反例）。"""
    doc = ezdxf.new("R2018", setup=True)
    doc.units = insunits
    doc.header["$INSUNITS"] = insunits
    for name, color, lw, lt in (("01粗实线", 7, thick, "CONTINUOUS"), ("02细实线", thin_color, thin, "CONTINUOUS"),
                                ("08尺寸线", 3, thin, "CONTINUOUS"), ("11文本细实线", 3, thin, "CONTINUOUS")):
        doc.layers.add(name, color=color, lineweight=lw, linetype=lt)
    cl_name, cl_color, cl_lw = center_layer
    if not doc.layers.has_entry(cl_name):
        doc.layers.add(cl_name, color=cl_color, lineweight=cl_lw if cl_lw is not None else thin, linetype="CENTER")
    doc.styles.add("长仿宋", font=cjk_font).dxf.width = cjk_width
    doc.styles.add("数字", font="gbenor.shx")
    m = doc.modelspace()
    W, H = sheet
    fx0, fy0, fx1, fy1 = a, c, W - c, H - c
    m.add_lwpolyline([(0, 0), (W, 0), (W, H), (0, H)], close=True, dxfattribs={"layer": "02细实线"})
    m.add_lwpolyline([(fx0, fy0), (fx1, fy0), (fx1, fy1), (fx0, fy1)], close=True, dxfattribs={"layer": frame_layer})
    mx, my = W / 2, H / 2
    marks = {"下": ((mx, 0), (mx, fy0 + 5)), "上": ((mx, H), (mx, fy1 - 5)),
             "左": ((0, my), (fx0 + 5, my)), "右": ((W, my), (fx1 - 5, my))}
    for k, (p, q) in marks.items():
        if k != drop_mark:
            m.add_line(p, q, dxfattribs={"layer": "01粗实线"})

    def cn(s, x, y, h=3.5, w=None):
        m.add_text(s, height=h, dxfattribs={"layer": "11文本细实线", "style": "长仿宋",
                                            "width": w or cjk_width}).set_placement((x, y))

    def num(s, x, y, h=3.5):
        m.add_text(s, height=h, dxfattribs={"layer": "11文本细实线", "style": "数字"}).set_placement((x, y))

    # 标题栏：外框粗实线；左 80 为更改区（上）/签字区（下），中 50 其他区，右 50 名称及代号区
    tx, ty = fx1 - 180, fy0
    m.add_lwpolyline([(tx, ty), (fx1, ty), (fx1, ty + tb_h), (tx, ty + tb_h)], close=True, dxfattribs={"layer": "01粗实线"})
    for x in (tx + 80, tx + 130):
        m.add_line((x, ty), (x, ty + tb_h), dxfattribs={"layer": "02细实线"})
    m.add_line((tx, ty + 28), (tx + 80, ty + 28), dxfattribs={"layer": "02细实线"})
    labels = [("标记", 2, 30), ("处数", 14, 30), ("分区", 26, 30), ("更改文件号", 38, 30), ("签名", 57, 30), ("年月日", 67, 30),
              ("设计", 2, 16), ("标准化", 40, 16), ("审核", 2, 9), ("工艺", 2, 2), ("批准", 40, 2),
              ("材料", 82, 30), ("阶段标记", 82, 23), ("重量", 82, 16), ("比例", 82, 9), ("共1张 第1张", 82, 2),
              ("图号", 132, 9)]
    if scale_below:  # GB/T 10609.1 图A.1：比例标签在上格、值在下格
        labels = [(s, dx, dy) if s != "比例" else (s, 110, 16) for s, dx, dy in labels]
    for s, dx, dy in labels:
        if s != drop_field:
            cn(s, tx + dx, ty + dy, cjk_small if (cjk_small and s == "工艺") else 3.5,
               label_width if s == "更改文件号" else None)
    num(scale, tx + (110 if scale_below else 100), ty + 9)
    num("ZJ-01", tx + 145, ty + 9)
    cn("支架", tx + 140, ty + 30, 5)
    # 正文（技术要求）：A3 汉字按 GB/T 14665 表3 为 5
    cn("技术要求", 60, 80, body_h)
    cn("未注圆角半径为2", 60, 70, body_h)
    num("A–A", 100, 225, 5)   # 视图名称：字母数字值大一号
    num("A", 50, 160)         # 剖切字母：字母数字值
    # 视图与标注
    m.add_lwpolyline([(60, 120), (160, 120), (160, 200), (60, 200)], close=True, dxfattribs={"layer": "01粗实线"})
    m.add_line((110, 110), (110, 210), dxfattribs={"layer": cl_name})
    if side_view:  # 右侧第二个视图，让图面在图框可用区内大致居中
        m.add_lwpolyline([(280, 140), (380, 140), (380, 270), (280, 270)], close=True, dxfattribs={"layer": "01粗实线"})
    ov = {"dimtxt": 3.5, "dimasz": 3.0, "dimtxsty": "数字", "dimtih": 1, "dimtoh": 1}
    m.add_linear_dim(base=(60, 215), p1=(60, 200), p2=(160, 200), dimstyle="EZDXF", override=ov,
                     dxfattribs={"layer": "08尺寸线"}).render()
    if not angle_horizontal:
        ov = {**ov, "dimtih": 0, "dimtoh": 0}
    dim = m.add_angular_dim_3p(base=(215, 175), center=(180, 140), p1=(230, 140), p2=(205, 180), dimstyle="EZDXF",
                               override=ov, dxfattribs={"layer": "08尺寸线"})
    dim.render()
    if angle_horizontal:  # ezdxf 渲染角度标注时不理会 dimtih，这里模拟 CAD 按 dimtih=1 重生成：块内数字转水平
        for t in doc.blocks.get(dim.dimension.dxf.geometry).query("MTEXT"):
            t.dxf.discard("text_direction")
            t.dxf.rotation = 0
    if extra:
        extra(doc, m)
    doc.saveas(path)
    return path


def run(tmp_path, name="合规图.dxf", **kw):
    p = build(tmp_path / name, **kw)
    d = check(p).to_dict()
    return d, {i["code"] for i in d["issues"] if i["level"] == "error"}, {i["code"] for i in d["issues"] if i["level"] == "warning"}


def test_compliant_a3_has_no_errors_or_warnings(tmp_path):
    d, errors, warnings = run(tmp_path)
    assert d["status"] == "ok", d["issues"]
    assert errors == set() and warnings == set(), [i["message"] for i in d["issues"]]
    det = d["details"]
    assert det["sheet"]["name"] == "A3"
    assert det["title_block"] == [235.0, 5.0, 415.0, 61.0]
    assert det["lineweights"]["thick_mm"] == 0.5 and det["lineweights"]["thin_mm"] == 0.25
    assert "1:1" in det["scales"]
    for rid in ("sheet.frame.margins", "sheet.centering_marks", "title_block.fields", "text.heights", "dimension.angle_text",
                "lines.weights.ratio", "layers.color", "layout.text_clear_of_lines", "dimension.text_clear_of_lines",
                "layout.balance"):
        assert rid in det["auto_checked"], rid
    assert det["manual_checklist"] and all(m["check"] in ("manual", "planned") for m in det["manual_checklist"])
    assert "人工审图" in d["coverage"]


@pytest.mark.parametrize("kw, code", [
    ({"c": 10.0}, "sheet.frame.margins"),
    ({"tb_h": 60.0}, "title_block.size"),
    ({"body_h": 3.5}, "text.heights_by_sheet"),
    ({"angle_horizontal": False}, "dimension.angle_text"),
    ({"thin": 18}, "lines.weights.ratio"),
    ({"thin_color": 7}, "layers.color"),
    ({"drop_mark": "右"}, "sheet.centering_marks"),
    ({"drop_field": "批准"}, "title_block.fields"),
    ({"cjk_font": "simhei.ttf"}, "text.cjk_font"),
    ({"scale": "1:7"}, "scale.series"),
    ({"thick": 60, "thin": 30}, "lines.weights.series"),
    ({"center_layer": ("05细点画线", 1, 35)}, "lines.weights.count"),
    ({"frame_layer": "02细实线"}, "sheet.frame.line"),
    ({"insunits": units.IN}, "drawing.units"),
    ({"sheet": (400.0, 297.0)}, "sheet.sizes"),
    ({"cjk_small": 2.5}, "text.cjk_min_height"),
    ({"extra": lambda doc, m: m.add_text("技术要求", height=5, dxfattribs={
        "layer": "11文本细实线", "style": "长仿宋", "width": 0.7}).set_placement((405, 200))}, "layout.text_inside_frame"),
    # 中心线穿过线性尺寸数字"100"（SD03 导管 Ø4.5 被轴线穿过的情形）
    ({"extra": lambda doc, m: m.add_line((110, 205), (110, 225), dxfattribs={"layer": "05细点画线"})},
     "dimension.text_clear_of_lines"),
])
def test_each_violation_reports_its_code_only(tmp_path, kw, code):
    d, errors, _ = run(tmp_path, "违规图.dxf", **kw)
    assert errors == {code}, [(i["code"], i["message"]) for i in d["issues"] if i["level"] == "error"]
    iss = next(i for i in d["issues"] if i["code"] == code)
    assert iss["rule"] and iss["next_step"] and iss["where"]


def _block_text(doc, m):
    blk = doc.blocks.new("零件号")
    blk.add_text("R5", height=3.2, dxfattribs={"layer": "11文本细实线", "style": "数字"}).set_placement((0, 0))
    m.add_blockref("零件号", (80, 150))


def test_text_height_inside_block_is_checked(tmp_path):
    d, errors, _ = run(tmp_path, extra=_block_text)
    assert errors == {"text.heights", "text.heights_by_sheet"}  # 3.2 既不在系列里，也不是 A3 字母数字的 3.5
    iss = next(i for i in d["issues"] if i["code"] == "text.heights")
    assert iss["where"]["height"] == 3.2 and iss["where"]["examples"][0]["entity"] == "TEXT"


def test_dimension_text_height_from_dimtxt_times_dimscale(tmp_path):
    def big_dim(doc, m):
        m.add_linear_dim(base=(60, 100), p1=(60, 120), p2=(160, 120), dimstyle="EZDXF",  # 数字放在中心线下端之外
                         override={"dimtxt": 2.0, "dimscale": 1.6, "dimasz": 3.0, "dimtxsty": "数字"},
                         dxfattribs={"layer": "08尺寸线"}).render()
    d, errors, _ = run(tmp_path, extra=big_dim)
    assert errors == {"text.heights", "text.heights_by_sheet"}
    assert any(i["where"].get("height") == 3.2 and i["where"]["examples"][0]["entity"] == "DIMENSION" for i in d["issues"])


@pytest.mark.parametrize("kw, code", [
    ({"center_layer": ("杂项", 1, None)}, "layers.known"),
    ({"cjk_width": 1.0}, "text.cjk_width_factor"),
    ({"extra": lambda doc, m: m.add_text("备注", height=3.5, dxfattribs={
        "layer": "11文本细实线", "style": "长仿宋", "width": 0.7}).set_placement((312, 28))}, "layout.text_clear_of_lines"),
    ({"center_layer": ("中心线", 1, None)}, "layers.id"),
    ({"side_view": False}, "layout.balance"),
    ({"extra": lambda doc, m: m.add_text("未注倒角", height=5, dxfattribs={
        "layer": "11文本细实线", "style": "长仿宋", "width": 0.6}).set_placement((60, 60))}, "text.cjk_width_factor"),
])
def test_warning_level_rules(tmp_path, kw, code):
    d, errors, warnings = run(tmp_path, "提醒图.dxf", **kw)
    assert errors == set(), [(i["code"], i["message"]) for i in d["issues"] if i["level"] == "error"]
    assert code in warnings


def test_binding_option_switches_margin_table(tmp_path):
    p = build(tmp_path / "无装订边.dxf", a=10.0, c=10.0)  # A3 不留装订边 e=10
    assert {i["code"] for i in check(p).to_dict()["issues"] if i["level"] == "error"} == set()
    forced = check(p, options={"binding": True}).to_dict()
    assert any(i["code"] == "sheet.frame.margins" for i in forced["issues"])


def test_exploded_angle_text_must_be_horizontal(tmp_path):
    def rotated(doc, m):
        m.add_text("30°", height=3.5, rotation=30, dxfattribs={"layer": "08尺寸线", "style": "数字"}).set_placement((120, 160))
    d, errors, _ = run(tmp_path, extra=rotated)
    assert errors == {"dimension.angle_text"}


def test_bad_inputs(tmp_path):
    with pytest.raises(InputError):
        check(tmp_path / "不存在.dxf")
    bad = tmp_path / "坏文件.dxf"
    bad.write_bytes(b"\x00\x01 not a dxf")
    with pytest.raises(InputError):
        check(bad)
    dwg = tmp_path / "图.dwg"
    dwg.write_bytes(b"AC1032")
    with pytest.raises(UnsupportedError):
        check(dwg)
    empty = tmp_path / "空图.dxf"
    ezdxf.new().saveas(empty)
    with pytest.raises(InputError):
        check(empty)


def test_cli_writes_evidence_and_exit_codes(tmp_path, capsys):
    good = build(tmp_path / "合规图.dxf")
    out = tmp_path / "证据" / "合规.json"
    assert main([str(good), "--json", str(out)]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["schema"] == "cadkit.evidence/1" and d["status"] == "ok" and d["inputs"][0]["sha256"]
    bad = build(tmp_path / "违规图.dxf", c=10.0)
    assert main([str(bad), "--json", str(tmp_path / "违规.json")]) == 1
    assert main([str(tmp_path / "不存在.dxf"), "--json", str(tmp_path / "错.json")]) == 2
    err = json.loads((tmp_path / "错.json").read_text(encoding="utf-8"))
    assert err["status"] == "error" and err["error"]["category"] == "input"
    assert "sheet.frame.margins" in capsys.readouterr().out


# ---------------- 规则包 ----------------
def test_gb_pack_loads_and_every_rule_is_traceable():
    pack = standards.load("gb-drawing")
    assert pack.value("text.heights") == [1.8, 2.5, 3.5, 5, 7, 10, 14, 20]
    assert pack.value("sheet.frame.margins")["binding"]["c"]["A3"] == 5
    assert pack.value("title_block.size")["height_max"] == 56 and pack.value("title_block.size")["width"] == 180
    for r in pack.rules.values():
        assert r["verified"] is False or r["sources"], r["id"]
    for rid in ("gdt.frame", "gdt.datum", "surface.symbol", "tolerance.notation", "tolerance.fit_codes"):
        assert pack.rule(rid)["check"] == "auto"  # 公差类已由 check_symbols 自动查（只查带 CADKIT XDATA 的）
    assert pack.rule("tolerance.general_linear")["check"] == "planned"
    with pytest.raises(InputError):
        pack.rule("不存在的规则")


def test_pack_validation_errors(tmp_path):
    src = (STANDARDS_DIR / "gb-drawing.yaml").read_text(encoding="utf-8")
    p = tmp_path / "gb-drawing.yaml"
    p.write_text(src.replace("    requirement: 字体高度 h 只能取", "    requirements: 字体高度 h 只能取", 1), encoding="utf-8")
    with pytest.raises(InputError, match="缺字段 requirement"):
        standards.load(p, reload=True)
    p.write_text(src.replace("  - id: text.cjk_min_height", "  - id: text.heights", 1), encoding="utf-8")
    with pytest.raises(InputError, match="重复"):
        standards.load(p, reload=True)
    p.write_text(src.replace("sources: [S06, S13, S08]", "sources: [S99]", 1), encoding="utf-8")
    with pytest.raises(InputError, match="S99"):
        standards.load(p, reload=True)
    with pytest.raises(InputError, match="找不到规则包"):
        standards.load("没有这个包")


def test_other_pack_with_same_keys_switches_without_code_change(tmp_path):
    """换包：同名键可切换；包里没有的自动规则跳过并写进 coverage。"""
    import yaml
    data = yaml.safe_load((STANDARDS_DIR / "gb-drawing.yaml").read_text(encoding="utf-8"))
    data["pack"]["id"] = "mini-drawing"
    data["rules"] = [r for r in data["rules"] if not r["id"].startswith("layers.")]
    for r in data["rules"]:
        if r["id"] == "lines.weights.ratio":
            r["value"] = 2.78  # 假想标准：粗细比 2.78
    pk = tmp_path / "mini-drawing.yaml"
    pk.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    dxf = build(tmp_path / "图.dxf", thin=18, thin_color=7)
    d = check(dxf, standard=pk).to_dict()
    codes = {i["code"] for i in d["issues"]}
    assert "lines.weights.ratio" not in codes and not any(c.startswith("layers.") for c in codes)
    assert "layers.color" in d["details"]["auto_skipped"] and "layers.color" in d["coverage"]


# ---------------- 第二轮裁决补充 ----------------
def test_title_block_height_below_56_is_allowed(tmp_path):
    """GB/T 10609.1 图2/图3 标注 56max：高 40 的标题栏不报尺寸错。"""
    d, errors, _ = run(tmp_path, tb_h=40.0)
    assert errors == set() and d["details"]["title_block"][3] == 45.0


def test_scale_value_in_cell_below_label(tmp_path):
    d, errors, _ = run(tmp_path, scale_below=True, scale="1:1")
    assert errors == set() and "1:1" in d["details"]["scales"]
    d, errors, _ = run(tmp_path, "下格错比例.dxf", scale_below=True, scale="1:7")
    assert errors == {"scale.series"}


def test_view_centerline_on_sheet_midline_is_not_a_centering_mark(tmp_path):
    def cl(doc, m):  # 视图中心线恰好过纸边中线（音箱 A–A 螺丝柱 x=210.33 的情形），与右侧缺失的对中符号无关
        m.add_line((210.33, 8), (210.33, 280), dxfattribs={"layer": "05细点画线"})
        m.add_line((30.2, 148.7), (400, 148.7), dxfattribs={"layer": "05细点画线"})
    d, errors, _ = run(tmp_path, extra=cl)
    assert errors == set(), [i["message"] for i in d["issues"]]


def test_label_width_factor_exempt_in_title_block(tmp_path):
    d, errors, warnings = run(tmp_path, label_width=0.6)
    assert errors == set() and warnings == set()
    info = [i for i in d["issues"] if i["code"] == "title_block.label_text"]
    assert info and info[0]["level"] == "info" and info[0]["where"]["examples"][0]["text"] == "更改文件号"
    d, _, warnings = run(tmp_path, "过窄.dxf", label_width=0.5)
    assert "text.cjk_width_factor" in warnings


def test_body_text_in_table_cell_is_exempt_from_sheet_heights(tmp_path):
    def table(doc, m):  # 孔表：3.5 字高写在格子里，不按正文 5 查
        for y in (90, 97, 104):
            m.add_line((200, y), (260, y), dxfattribs={"layer": "02细实线"})
        for x in (200, 230, 260):
            m.add_line((x, 90), (x, 104), dxfattribs={"layer": "02细实线"})
        m.add_text("孔号", height=3.5, dxfattribs={"layer": "11文本细实线", "style": "长仿宋", "width": 0.7}).set_placement((202, 99))
    d, errors, _ = run(tmp_path, extra=table)
    assert errors == set(), [i["message"] for i in d["issues"]]


def _hatch(category=None, layer="10剖面符号", pattern="ANSI31", angle=0.0):
    def add(doc, m):
        if not doc.layers.has_entry(layer):
            doc.layers.add(layer, color=3, lineweight=25)
        h = m.add_hatch(color=256, dxfattribs={"layer": layer})
        h.paths.add_polyline_path([(60, 120), (100, 120), (100, 160), (60, 160)], is_closed=True)
        h.set_pattern_fill(pattern, scale=1.0, angle=angle)
        if category:
            if "CADKIT" not in doc.appids:
                doc.appids.new("CADKIT")
            h.set_xdata("CADKIT", [(1000, f"material={category}")])
    return add


@pytest.mark.parametrize("kw, bad", [
    ({"category": "metal"}, False),
    ({"category": "nonmetal", "pattern": "ANSI37"}, False),
    ({"category": "nonmetal"}, True),                        # 塑料零件画成金属剖面线
    ({"layer": "10剖面符号塑料"}, True),                       # 材料类别来自图层名
    ({"category": "metal", "angle": 45.0}, True),           # ANSI31 再转 45° → 90° 竖线
])
def test_hatch_pattern_matches_material(tmp_path, kw, bad):
    d, errors, warnings = run(tmp_path, extra=_hatch(**kw))
    assert errors == set()
    assert ("hatch.material" in warnings) is bad, [i["message"] for i in d["issues"]]


def test_untagged_hatch_is_reported_in_coverage(tmp_path):
    d, errors, warnings = run(tmp_path, extra=_hatch())
    assert errors == set() and "hatch.material" not in warnings
    assert d["details"]["hatches"]["untagged"] == 1 and "没标材料类别" in d["coverage"]


# ---------------- 第三轮裁决：按文字类别的图幅字高 ----------------
def _num(m, s, x, y, h):
    from ezdxf.enums import TextEntityAlignment
    m.add_text(s, height=h, dxfattribs={"layer": "11文本细实线", "style": "数字"}).set_placement(
        (x, y), align=TextEntityAlignment.MIDDLE_CENTER)


def _balloon(h, r=4.0):
    def add(doc, m):  # 圆内序号（GB/T 4458.2 4.1.2）
        m.add_circle((180, 100), r, dxfattribs={"layer": "02细实线"})
        m.add_line((177.2, 97.2), (165, 85), dxfattribs={"layer": "02细实线"})
        _num(m, "1", 180, 100, h)
    return add


def _base_line_number(h):
    def add(doc, m):  # 水平基准线上的序号 + 斜指引线（GB/T 4458.2 4.1.1）
        m.add_line((175, 100), (185, 100), dxfattribs={"layer": "02细实线"})
        m.add_line((175, 100), (165, 88), dxfattribs={"layer": "02细实线"})
        m.add_text("12", height=h, dxfattribs={"layer": "11文本细实线", "style": "数字"}).set_placement((177, 100.8))
    return add


@pytest.mark.parametrize("extra, ok", [
    (_balloon(5), True), (_balloon(7, r=5), True), (_balloon(3.5), False),
    (_base_line_number(5), True), (_base_line_number(3.5), False),
])
def test_item_number_one_or_two_sizes_above_dimension(tmp_path, extra, ok):
    d, errors, _ = run(tmp_path, extra=extra)
    assert errors == (set() if ok else {"text.heights_by_sheet"}), [i["message"] for i in d["issues"]]
    if not ok:
        iss = next(i for i in d["issues"] if i["code"] == "text.heights_by_sheet")
        assert iss["where"]["category"] == "item_number" and iss["where"]["expected"] == "5或7"


def test_view_label_too_big_is_warning_only(tmp_path):
    d, errors, warnings = run(tmp_path, extra=lambda doc, m: _num(m, "B–B  2:1", 300, 230, 7))
    assert errors == set() and "text.heights_by_sheet" in warnings
    iss = next(i for i in d["issues"] if i["code"] == "text.heights_by_sheet")
    assert iss["where"]["category"] == "view_label" and iss["level"] == "warning"


def test_body_text_larger_than_table_value_is_fine(tmp_path):
    d, errors, warnings = run(tmp_path, body_h=7.0,
                              extra=lambda doc, m: m.add_text("R5", height=5, dxfattribs={
                                  "layer": "11文本细实线", "style": "数字"}).set_placement((130, 100)))
    assert errors == set() and warnings == set(), [i["message"] for i in d["issues"]]
