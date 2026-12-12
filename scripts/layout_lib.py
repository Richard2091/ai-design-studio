"""布局数据的共用解析：家具款式、默认高度、配色和自动配椅子。floor_plan.py 和 shop_3d.py 都用它，保证平面图和 3D 一致。

布局 JSON 里每件家具可写：
  "type"  款式，见 TYPES；不写就按名称关键词猜（名称含"圆桌"→ table_round 等），都猜不到用 box
  "h"     高度（毫米），不写用 DEFAULT_H
  "color" 主色（#RRGGBB），不写按款式取 palette
  "seats" 只对桌子：2 或 4，自动在桌边配椅子（椅子也进平面图和 3D）
  "front" 只对吧台、沙发：正面朝向 south/north/west/east，不写就朝向房间中心
顶层 "palette" 可覆盖配色：floor 地面、wall 墙、wood 木色、dark 深色（桌腿、框）、top 台面、fabric 布艺、green 绿植、pot 花盆。
"""
from __future__ import annotations

TYPES = {
    "table_square": "方桌（桌面 + 四条腿）",
    "table_round": "圆桌（圆桌面 + 中柱 + 底盘）",
    "chair": "椅子（座面 + 四条腿 + 靠背）",
    "stool": "高脚凳（圆座面 + 中柱）",
    "bar_counter": "吧台/收银台（柜体 + 挑檐台面 + 踢脚凹槽）",
    "display_cabinet": "展示柜（底柜 + 四根立柱 + 层板 + 顶板）",
    "shelf": "货架/书架（两侧板 + 背板 + 多层隔板）",
    "sofa": "沙发（座 + 靠背 + 扶手）",
    "plant": "绿植（花盆 + 树干 + 两团树冠）",
    "pendant_lamp": "吊灯（吊线 + 灯罩，挂在 h 高度；墙剖低的展示版不显示）",
    "wall_shelf": "墙面置物架（隔板 + 托架 + 杯具摆件，贴墙，z 为离地高度）",
    "partition": "隔断墙",
    "sign": "门头招牌（挂外墙）",
    "box": "方块（其他）",
}
TYPE_BY_NAME = [("吧台", "bar_counter"), ("收银", "bar_counter"), ("柜台", "bar_counter"), ("展示柜", "display_cabinet"),
                ("冷柜", "display_cabinet"), ("蛋糕柜", "display_cabinet"), ("货架", "shelf"), ("书架", "shelf"),
                ("圆桌", "table_round"), ("桌", "table_square"), ("椅", "chair"), ("凳", "stool"), ("沙发", "sofa"),
                ("绿植", "plant"), ("盆栽", "plant"), ("吊灯", "pendant_lamp"), ("置物架", "wall_shelf"),
                ("隔断", "partition"), ("招牌", "sign")]
DEFAULT_H = {"bar_counter": 1100, "display_cabinet": 1200, "shelf": 1800, "table_square": 750, "table_round": 750,
             "chair": 850, "stool": 650, "sofa": 800, "plant": 1200, "partition": 2000, "sign": 500, "box": 900,
             "pendant_lamp": 1900, "wall_shelf": 40}
PALETTE = {"floor": "#CDAA7D", "wall": "#DEDAD2", "wood": "#B98A5A", "dark": "#3A3633", "top": "#E9E4DC",
           "fabric": "#E8E0D0", "green": "#5E8C4A", "pot": "#D9D4CC", "partition": "#C8C8C3", "sign": "#3C3C3C",
           "lamp": "#F4E6CC", "accent": "#C9A27A", "glass": "#DCEBEE"}
# 材质类型：建模时给每个部件标上，Blender 和网页预览按同一套类型出质感（颜色仍来自 palette）
MATERIALS = {"paint": "乳胶漆墙面", "floor": "木地板", "wood": "木", "stone": "石材台面", "metal": "金属",
             "glass": "玻璃（半透明）", "fabric": "布艺", "plant": "植物", "ceramic": "陶瓷", "lamp": "发光灯罩"}
CHAIR = 420  # 自动配椅子的边长（毫米）
ELEVATED = ("pendant_lamp", "wall_shelf")  # 挂在高处的款式：平面图用细线表示，不参与地面重叠和挡门检查


def item_type(f: dict) -> str:
    if f.get("type") in TYPES:
        return f["type"]
    if f.get("kind") in ("partition", "sign"):
        return f["kind"]
    for key, t in TYPE_BY_NAME:
        if key in f["name"]:
            return t
    return "box"


def palette(lay: dict) -> dict:
    return {**PALETTE, **lay.get("palette", {})}


def facing_center(f: dict, room: dict) -> str:
    """家具中心指向房间中心的主方向：south/north/west/east。"""
    dx = room["w"] / 2 - (f["x"] + f["w"] / 2)
    dy = room["d"] / 2 - (f["y"] + f["d"] / 2)
    if abs(dy) >= abs(dx):
        return "north" if dy > 0 else "south"
    return "east" if dx > 0 else "west"


def expand(lay: dict) -> list[dict]:
    """补全 type、h，并按 seats 给桌子配椅子。返回新列表，原 JSON 不改。"""
    out = []
    for f in lay["furniture"]:
        g = dict(f)
        g["type"] = item_type(f)
        g.setdefault("h", DEFAULT_H[g["type"]])
        out.append(g)
        seats = int(f.get("seats", 0))
        if g["type"] in ("table_square", "table_round") and seats:
            cx, cy = f["x"] + f["w"] / 2, f["y"] + f["d"] / 2
            sides = ["south", "north"] if seats <= 2 else ["south", "north", "west", "east"]
            for i, side in enumerate(sides, 1):
                # 椅子塞进桌下 60 毫米，正面朝向桌子
                if side in ("south", "north"):
                    sy = 1 if side == "north" else -1
                    ccy = cy + sy * (f["d"] / 2 + CHAIR / 2 - 60)
                    ccx = cx
                else:
                    sx = 1 if side == "east" else -1
                    ccx = cx + sx * (f["w"] / 2 + CHAIR / 2 - 60)
                    ccy = cy
                face = {"south": "north", "north": "south", "west": "east", "east": "west"}[side]
                out.append({"name": f"{f['name']}椅{i}", "type": "chair", "x": ccx - CHAIR / 2, "y": ccy - CHAIR / 2,
                            "w": CHAIR, "d": CHAIR, "h": DEFAULT_H["chair"], "facing": face, "parent": f["name"],
                            "color": f.get("chair_color")})
    return out


# ---- 三个环节的数据指纹：上游一改，下游成品就过期 ----
# 环节一（2D）只看会改变平面图的字段；环节二（3D）再加高度、款式等；环节三（材质渲染）看全部
FIELDS_2D = ("name", "type", "kind", "x", "y", "w", "d", "seats", "dim")
FIELDS_3D = FIELDS_2D + ("h", "z", "legs", "front", "facing")


def fingerprint(lay: dict, stage: int) -> str:
    import hashlib
    import json as _json
    if stage == 1:
        keep = {"room": lay.get("room"), "door": lay.get("door"),
                "furniture": [{k: f.get(k) for k in FIELDS_2D if k in f} for f in lay.get("furniture", [])]}
    elif stage == 2:
        keep = {"room": lay.get("room"), "door": lay.get("door"), "build": lay.get("build", {}),
                "furniture": [{k: f.get(k) for k in FIELDS_3D if k in f} for f in lay.get("furniture", [])]}
    else:
        keep = lay
    return hashlib.sha1(_json.dumps(keep, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
