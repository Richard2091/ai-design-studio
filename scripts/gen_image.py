"""生成参考图（OpenAI 兼容图片接口）。提示词模板固定在本脚本里，学员只填"想做什么"。

用法：
  python gen_image.py concept   --desc "可爱的猫咪造型手机支架" --n 3 --out 参考图/
  python gen_image.py product   --desc "桌面蓝牙音箱，简约北欧风" --n 3 --size 1536x1024 --out 参考图/
  python gen_image.py threeview --image 参考图/概念图_2.png --desc "猫咪手机支架" --out 参考图/
  python gen_image.py interior  --desc "日式原木风奶茶店，吧台、3 张桌子、展示柜" --n 3 --out 参考图/
  python gen_image.py topview   --image 参考图/效果图_1.png --desc "奶茶店" --out 参考图/
  python gen_image.py furniture --image 参考图/效果图_1.png --desc "日式原木风奶茶店" --out 参考图/
  python gen_image.py scene     --image 展示/展示图.png --desc "咖啡店木质吧台上" --out 展示/
  python gen_image.py styleup   --image 展示/展示图.png --desc "日式原木风奶茶店" --out 展示/
需要环境变量：IMAGE_API_BASE（接口根地址）、IMAGE_API_KEY（密钥）；可选 IMAGE_MODEL（默认 gpt-image-2.5）。
地址和密钥不会打印。没有接口时，按 references/reference-image.md 用 Codex 自带生图或网页生图，提示词用 --print-prompt 取得。
退出码：0 成功；1 接口返回错误；2 参数或配置有误。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

TEMPLATES = {
    # 3D 物件概念图：为后面"看图拆零件、能建模、能打印"服务
    "concept": ("概念图",
                "{desc}，适合 3D 打印的实物产品。简洁几何造型，由少数几个规整部件组成（方块、圆角板、圆柱、三角形等），"
                "部件之间牢固连接，没有悬空和过细的部分，壁厚明显。正面偏 45 度视角，能看出各部分厚度，"
                "单一颜色哑光材质，纯浅灰色背景，柔和影棚光，产品渲染风格，画面只有这一个物体，无文字，无水印，无标志。"),
    # 塑胶产品外观概念图：限定在外壳建模模板能做出来的造型族里，选中的哪一张都能准确建模
    "product": ("概念图",
                "{desc}的工业设计外观概念图。注塑塑胶外壳，圆角长方体造型，侧壁略带拔模斜度，上下两件分模、分模线水平，"
                "上壳和下壳可以是不同颜色；正面有圆形喇叭网孔区域（由六角排布的小圆孔组成，一个或两个），"
                "顶面有一排圆形按键，背面下部有一个 USB-C 接口（看不到也可以）。正面偏 30 度视角，柔和影棚光，"
                "纯浅灰背景，真实的产品渲染，比例真实，无文字，无标志，无水印，画面里只有这一个产品。"),
    # 三视图：在选中的概念图基础上生成，用于读比例
    "threeview": ("三视图",
                  "把参考图里的这个{desc}画成一张工程三视图，造型和各部分比例与参考图完全一致。"
                  "三个正交投影视图，没有透视，三个视图使用同一比例并互相对齐：左上是正视图（从正前方看），"
                  "右上是侧视图（从右侧看，能看出倾斜角度和各部分厚度），左下是俯视图（从正上方看）。"
                  "白色背景，铺浅灰色等距方格网作为比例参考，物体用深灰色轮廓线加浅色填充。"
                  "每个视图下方只写一个英文标签：FRONT、SIDE、TOP。不要写任何尺寸数字，不要其他文字，无水印。"),
    # 装修效果图：定风格和要摆的东西
    "interior": ("效果图",
                 "{desc}的室内效果图。人站在门口高度的视角，能看清每件家具和门的位置，家具数量与描述一致，"
                 "真实摄影风格，明亮自然光，无人物，无文字，无水印，无标志。"),
    # 俯视布局草图：在选中的效果图基础上生成，用于列家具清单和摆位
    "topview": ("俯视布局草图",
                "根据参考图里的{desc}，画一张从正上方往下看的平面布局草图，家具种类、数量和相对位置与参考图一致。"
                "白色背景，浅灰方格网，墙用粗黑线，门画成一段缺口加四分之一圆弧，家具画成浅色矩形并在矩形里写中文名称。"
                "不要写任何尺寸数字，不要透视，无水印。"),
    # 家具款式表：从选中的效果图里把每种家具拆出来，给 3D 店铺建细节用（款式、颜色、材质）
    "furniture": ("家具款式表",
                  "参考图是{desc}的效果图。把图中出现的每一种家具单独拿出来，做成一张家具款式表："
                  "白色背景，浅灰方格网，每种家具画一个正视图和一个侧视图（正交投影，没有透视），"
                  "造型、颜色、材质与参考图一致，同一种家具只画一次，每种下方用中文写名称（如吧台、餐桌、椅子、展示柜、绿植）。"
                  "同时在表的最下方画一排色块，分别是参考图里的地面、墙面、主要木色、深色金属、台面的颜色，色块下写中文名称。"
                  "不要写任何尺寸数字，无水印。"),
    # 产品场景图：Blender 白底展示图换背景
    "scene": ("场景图",
              "保持参考图中的产品主体形状、颜色、比例和角度完全不变，只替换背景：把它放在{desc}，"
              "光线方向与产品上的明暗一致，产品底部有自然的接触阴影，真实摄影风格，无文字，无水印，无标志。"),
    # 白模上色：3D 店铺渲染图 → 真实装修效果，布局不能变（CAD 管准、生图管好看）
    "styleup": ("宣传效果图",
                "参考图是一间店铺的 3D 白模。保持墙体、门洞、每件家具的位置、数量、大小和相机角度完全不变，"
                "只把它渲染成{desc}的真实装修效果：给地面、墙面、家具加上真实材质和细节，加入柔和的室内灯光和少量装饰，"
                "不要增加或删除家具，不要改变房间形状，真实摄影风格，无文字，无水印，无标志。"),
}
EDIT_MODES = {"threeview", "topview", "furniture", "scene", "styleup"}


def post(url: str, key: str, body: bytes, ctype: str, timeout: int) -> dict:
    """网络偶尔断开（SSL EOF、连接重置、超时），自动重试 3 次，间隔 5、15、30 秒；接口明确报错（4xx）不重试。"""
    last = None
    for wait in (0, 5, 15, 30):
        if wait:
            print(f"网络不稳，{wait} 秒后重试……", file=sys.stderr)
            time.sleep(wait)
        try:
            return _post_once(url, key, body, ctype, timeout)
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
    raise last


def _post_once(url: str, key: str, body: bytes, ctype: str, timeout: int) -> dict:
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": ctype,
                                          # Python 默认的 User-Agent 会被部分接口前面的 Cloudflare 拦截（403 / 1010）
                                          "User-Agent": "ai-design-studio/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def multipart(fields: dict, files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for name, path in files:
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="ref{path.suffix}"\r\n'
                     f"Content-Type: {mime}\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def save_images(resp: dict, out: Path, stem: str) -> list[Path]:
    saved = []
    for i, d in enumerate(resp.get("data", []), 1):
        path = out / f"{stem}_{i}.png"
        if d.get("b64_json"):
            path.write_bytes(base64.b64decode(d["b64_json"]))
        elif d.get("url"):
            with urllib.request.urlopen(d["url"], timeout=120) as r:
                path.write_bytes(r.read())
        else:
            continue
        saved.append(path)
    return saved


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=list(TEMPLATES))
    ap.add_argument("--desc", required=True, help="学员的一句话描述")
    ap.add_argument("--image", help="参考图（threeview/topview/scene 必填）")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--size", default="1024x1024")
    ap.add_argument("--quality", default="medium", choices=["low", "medium", "high", "auto"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--print-prompt", action="store_true", help="只打印提示词（给 Codex 自带生图或网页生图用）")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()

    stem, tpl = TEMPLATES[a.mode]
    prompt = tpl.format(desc=a.desc)
    if a.print_prompt:
        print(prompt)
        return 0
    base, key = os.environ.get("IMAGE_API_BASE", "").rstrip("/"), os.environ.get("IMAGE_API_KEY", "")
    if not base or not key:
        print("没有配置生图接口（IMAGE_API_BASE / IMAGE_API_KEY）。改用 Codex 自带生图或网页生图，"
              "提示词用 --print-prompt 取得；或用 assets/samples/ 里的样例图继续。", file=sys.stderr)
        return 2
    if base.endswith("/v1"):
        base = base[:-3]
    if a.mode in EDIT_MODES and not (a.image and Path(a.image).is_file()):
        print(f"{a.mode} 需要 --image 指定一张已有的参考图", file=sys.stderr)
        return 2
    model = os.environ.get("IMAGE_MODEL", "gpt-image-2.5")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    try:
        if a.mode in EDIT_MODES:
            fields = {"model": model, "prompt": prompt, "n": a.n, "size": a.size, "quality": a.quality,
                      "input_fidelity": "high"}
            body, ctype = multipart(fields, [("image", Path(a.image))])
            resp = post(f"{base}/v1/images/edits", key, body, ctype, a.timeout)
        else:
            body = json.dumps({"model": model, "prompt": prompt, "n": a.n, "size": a.size,
                               "quality": a.quality}).encode("utf-8")
            resp = post(f"{base}/v1/images/generations", key, body, "application/json", a.timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        print(f"生图接口返回 {e.code}：{detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"连不上生图接口：{e}。检查网络，或改用 Codex 自带生图 / 网页生图。", file=sys.stderr)
        return 1
    saved = save_images(resp, out, stem)
    if not saved:
        print("接口没有返回图片，换个说法再试，或改用样例图。", file=sys.stderr)
        return 1
    meta = {"mode": a.mode, "model": model, "prompt": prompt, "image": a.image, "n": a.n, "size": a.size,
            "quality": a.quality, "seconds": round(time.perf_counter() - t0, 1), "files": [p.name for p in saved],
            "date": time.strftime("%Y-%m-%d %H:%M")}
    (out / f"{stem}_记录.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for p in saved:
        print(f"已保存：{p}")
    print(f"用时 {meta['seconds']} 秒，模型 {model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
