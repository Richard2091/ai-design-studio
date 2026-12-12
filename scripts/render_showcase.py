"""3D 展示渲染：白底展示图 + 竖屏 360° 转台视频（Blender 后台渲染）。

用法（普通 Python 运行即可，会自动找到 Blender 并在后台调用）：
  python render_showcase.py <model.stl> --out <目录> --mode preview|final
         [--color "#E8D5B5"] [--rough 0.55] [--seconds 7] [--blender <blender.exe 路径>]
preview：一张 540×960 的快速预览图（约 1 秒），先给学员看
final：白底展示图 + H.264 转台视频（30 fps），画幅用 --aspect 选，默认竖屏 1080×1920
找 Blender 的顺序：--blender 参数 → 环境变量 BLENDER_PATH → PATH 里的 blender → 常见安装位置。
"""
from __future__ import annotations

import sys

try:
    import bpy  # noqa: F401
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


def find_blender(explicit: str | None) -> str | None:
    import glob
    import os
    import shutil
    cands = [explicit, os.environ.get("BLENDER_PATH"), shutil.which("blender")]
    home = os.path.expanduser("~")
    cands += sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"), reverse=True)
    cands += sorted(glob.glob(os.path.join(home, "**", "blender-*-windows-x64", "blender.exe"), recursive=False), reverse=True)
    cands += sorted(glob.glob(os.path.join(home, "Downloads", "blender-*", "blender.exe")), reverse=True)
    cands += ["/Applications/Blender.app/Contents/MacOS/Blender"]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def launcher() -> int:
    import argparse
    import subprocess
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stl")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["preview", "final"], default="preview")
    ap.add_argument("--color", default="#E8D5B5")
    ap.add_argument("--rough", type=float, default=0.55)
    ap.add_argument("--seconds", type=float, default=7.0)
    ap.add_argument("--elev", type=float, default=18, help="相机俯角（度）：小物件 15~25，店铺俯视 45~60")
    ap.add_argument("--azim", type=float, default=-35, help="静帧水平角（度）：0 为正前方（南侧），负数往左转")
    ap.add_argument("--aspect", choices=["9:16", "16:9", "1:1"], default="9:16", help="画幅：竖屏 9:16（短视频）、横屏 16:9（店铺更合适）、方形 1:1")
    ap.add_argument("--blender")
    a = ap.parse_args()
    exe = find_blender(a.blender)
    if not exe:
        print("没找到 Blender。请从 https://www.blender.org/download/ 下载安装（或解压便携版），"
              "再用 --blender 指定 blender.exe 的位置，或设置环境变量 BLENDER_PATH。")
        return 2
    import os
    # Blender 把相对路径当成相对盘符根目录（2026-12-11 实测写到了 C 盘根下），一律先转绝对路径
    stl, out = os.path.abspath(a.stl), os.path.abspath(a.out)
    if not os.path.isfile(stl):
        print(f"找不到模型文件：{stl}")
        return 2
    cmd = [exe, "-b", "--factory-startup", "-P", os.path.abspath(__file__), "--", stl, out, a.mode, a.color, str(a.rough), str(a.seconds), str(a.elev), str(a.azim), a.aspect]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [l for l in proc.stdout.splitlines() if l.startswith(("结果", "注意", "错误", "画面检查"))]
    print("\n".join(lines) or proc.stdout[-2000:])
    if proc.returncode or not any(l.startswith("结果") for l in lines):
        print(proc.stderr[-2000:], file=sys.stderr)
        return 1
    return 0


def in_blender() -> None:
    import math
    import time
    from pathlib import Path
    import bpy
    from mathutils import Vector

    def dress_material(m):
        """按 shop_3d.py 写的材质名前缀（wood_、stone_……）加程序化质感，颜色沿用 GLB 里的基础色。
        和网页预览是同一套材质类型。"""
        if m is None or not m.node_tree:
            return
        kind = m.name.split("_")[0]
        nt = m.node_tree
        bsdf = next((nd for nd in nt.nodes if nd.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            return
        base = tuple(bsdf.inputs["Base Color"].default_value)
        def textured(scale, detail, dark, kind_tex="noise", stretch=(1, 1, 1)):
            coord = nt.nodes.new("ShaderNodeTexCoord")
            mapping = nt.nodes.new("ShaderNodeMapping")
            mapping.inputs["Scale"].default_value = stretch
            nt.links.new(coord.outputs["Object"], mapping.inputs["Vector"])
            if kind_tex == "wave":
                tex = nt.nodes.new("ShaderNodeTexWave")
                tex.inputs["Scale"].default_value = scale
                tex.inputs["Distortion"].default_value = 6.0
                tex.inputs["Detail"].default_value = detail
            else:
                tex = nt.nodes.new("ShaderNodeTexNoise")
                tex.inputs["Scale"].default_value = scale
                tex.inputs["Detail"].default_value = detail
            nt.links.new(mapping.outputs["Vector"], tex.inputs["Vector"])
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].color = tuple(c * dark for c in base[:3]) + (1,)
            ramp.color_ramp.elements[1].color = base
            nt.links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        if kind in ("wood", "floor"):
            textured(25 if kind == "wood" else 8, 4, 0.78, "wave", (1, 6, 1) if kind == "floor" else (1, 1, 1))
            bsdf.inputs["Roughness"].default_value = 0.55
        elif kind == "stone":
            textured(60, 6, 0.85)
            bsdf.inputs["Roughness"].default_value = 0.3
        elif kind == "fabric":
            textured(200, 2, 0.9)
            bsdf.inputs["Roughness"].default_value = 0.95
        elif kind == "plant":
            textured(40, 5, 0.6)
            bsdf.inputs["Roughness"].default_value = 0.7
        elif kind == "metal":
            bsdf.inputs["Metallic"].default_value = 1.0
            bsdf.inputs["Roughness"].default_value = 0.35
        elif kind == "ceramic":
            bsdf.inputs["Roughness"].default_value = 0.25
        elif kind == "glass":
            bsdf.inputs["Roughness"].default_value = 0.05
            bsdf.inputs["Alpha"].default_value = 0.25
            if hasattr(m, "surface_render_method"):
                m.surface_render_method = "BLENDED"
            elif hasattr(m, "blend_method"):
                m.blend_method = "BLEND"
        elif kind == "lamp":
            bsdf.inputs["Emission Color"].default_value = (1.0, 0.85, 0.6, 1)
            bsdf.inputs["Emission Strength"].default_value = 3.0
        elif kind == "paint":
            bsdf.inputs["Roughness"].default_value = 0.9
        elif kind == "plastic":  # 注塑件：细磨砂、带一点高光
            bsdf.inputs["Roughness"].default_value = 0.38
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.15
        elif kind == "rubber":
            bsdf.inputs["Roughness"].default_value = 0.85

    stl, out, mode, color, rough, seconds, elev, azim, aspect = sys.argv[sys.argv.index("--") + 1:]
    res_x, res_y = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1440, 1440)}[aspect]
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rough, seconds, elev, azim = float(rough), float(seconds), float(elev), float(azim)
    is_glb = stl.lower().endswith((".glb", ".gltf"))
    t0 = time.perf_counter()

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    if is_glb:
        # GLB（如 3D 店铺）按 glTF 规范已是米，并自带各部件颜色：合并成一个物体，保留材质
        bpy.ops.import_scene.gltf(filepath=stl)
        meshes = [o for o in scene.objects if o.type == "MESH"]
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        if len(meshes) > 1:
            bpy.ops.object.join()
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        obj = bpy.context.view_layer.objects.active
    else:
        bpy.ops.wm.stl_import(filepath=stl, global_scale=0.001)  # 建模单位毫米，Blender 单位米
        obj = bpy.context.selected_objects[0]
    bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
    obj.location = (0, 0, obj.dimensions.z / 2)
    size = max(obj.dimensions)
    if not 0.005 < size < 200:
        print(f"注意：模型最长边 {size * 1000:.1f} 毫米，像是单位错了")

    # 材质：颜色用 sRGB 十六进制，转线性值
    def srgb_to_linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    rgb = [srgb_to_linear(int(color.lstrip("#")[i:i + 2], 16) / 255) for i in (0, 2, 4)]
    mat = bpy.data.materials.new("product")
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    if not is_glb:  # GLB 自带颜色，不覆盖
        obj.data.materials.append(mat)
    else:
        for m in obj.data.materials:
            dress_material(m)

    # 浅色地面 + 世界背景：相机直接看到的背景调亮接近白色，照到产品上的环境光保持很弱。
    # （2026-12-11 实测：整体改 Standard 色彩 + 世界光 1.0 会让产品过曝到看不见）
    bpy.ops.mesh.primitive_plane_add(size=size * 400, location=(0, 0, 0))
    ground = bpy.context.active_object
    gm = bpy.data.materials.new("ground")
    gm.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.9, 0.9, 0.9, 1)
    gm.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 1.0
    # 远处地面照不到灯会发灰，加一点白色自发光让它接近白色，近处阴影仍保留
    gm.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1, 1, 1, 1)
    gm.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 1.0
    ground.data.materials.append(gm)
    world = bpy.data.worlds.new("studio")
    nt = world.node_tree
    bg_light = nt.nodes["Background"]
    bg_light.inputs["Color"].default_value = (1, 1, 1, 1)
    bg_light.inputs["Strength"].default_value = 0.25
    bg_cam = nt.nodes.new("ShaderNodeBackground")
    bg_cam.inputs["Color"].default_value = (1, 1, 1, 1)
    bg_cam.inputs["Strength"].default_value = 3.0
    mix = nt.nodes.new("ShaderNodeMixShader")
    path = nt.nodes.new("ShaderNodeLightPath")
    nt.links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
    nt.links.new(bg_light.outputs[0], mix.inputs[1])
    nt.links.new(bg_cam.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], nt.nodes["World Output"].inputs["Surface"])
    scene.world = world
    if is_glb:
        # 店铺场景配色多为浅木色，默认曝光下整体发白、木纹看不出（2026-12-11 实测），降一点曝光、加对比
        scene.view_settings.exposure = -0.6
        looks = [i.identifier for i in bpy.types.ColorManagedViewSettings.bl_rna.properties["look"].enum_items]
        pick = next((lk for lk in looks if "Medium High Contrast" in lk), None)
        if pick:
            scene.view_settings.look = pick

    # 三盏面光（主光、补光、轮廓光），强度以 10 厘米物体为基准按距离平方缩放
    # 店铺这类有墙的场景，侧面的灯被墙挡住，店内会又暗又噪，所以 GLB 场景加一盏正上方的顶光
    lights = [("key", (1.2, -1.5, 1.8), 10), ("fill", (-1.6, -0.8, 1.0), 3), ("rim", (0.2, 1.8, 1.6), 6)]
    if is_glb:
        lights.append(("top", (0.0, 0.0, 1.4), 2.5))
    for name, loc, energy in lights:
        light = bpy.data.lights.new(name, "AREA")
        light.energy = energy * (size / 0.1) ** 2
        light.size = size * 2
        lo = bpy.data.objects.new(name, light)
        lo.location = Vector(loc) * size * 2.2
        lo.rotation_euler = (Vector((0, 0, size / 2)) - lo.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)

    # 相机挂在中心空物体上：转动空物体就是转台
    pivot = bpy.data.objects.new("pivot", None)
    pivot.location = (0, 0, obj.dimensions.z / 2)
    scene.collection.objects.link(pivot)
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = 60
    cam = bpy.data.objects.new("cam", cam_data)
    # 按竖屏画面自动算相机距离：转一圈时水平方向要放得下底面对角线，竖直方向放得下高度
    # 传感器按长边对齐：竖屏时 36 mm 对应高度，横屏时对应宽度
    long_tan = 18 / cam_data.lens
    tan_w = long_tan * min(1.0, res_x / res_y)
    tan_h = long_tan * min(1.0, res_y / res_x)
    diag = (obj.dimensions.x ** 2 + obj.dimensions.y ** 2) ** 0.5
    dist = max(diag / 2 / tan_w, (obj.dimensions.z / 2 + diag / 2 * math.sin(math.radians(elev))) / tan_h) * 1.12
    cam.location = (0, -dist * math.cos(math.radians(elev)), dist * math.sin(math.radians(elev)))
    cam.parent = pivot
    scene.collection.objects.link(cam)
    track = cam.constraints.new("TRACK_TO")
    track.target = pivot
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"
    scene.camera = cam
    pivot.rotation_euler = (0, 0, math.radians(azim))

    engines = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    scene.render.engine = next(e for e in engines if "EEVEE" in e)
    scene.render.resolution_x, scene.render.resolution_y = res_x, res_y
    scene.render.resolution_percentage = 50 if mode == "preview" else 100
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 8 if mode == "preview" else 64

    def still(path):
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        exposure_check(path)

    def exposure_check(path):
        """渲染正常退出不等于画面正常：统计亮度，主体太少（过曝/没拍到）或整体太暗都报出来。"""
        img = bpy.data.images.load(str(path))
        px = list(img.pixels)
        bpy.data.images.remove(img)
        lum = [0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2] for i in range(0, len(px), 16)]
        n = len(lum)
        mean = sum(lum) / n
        subject = sum(1 for v in lum if v < 0.85) / n  # 明显比白背景暗的像素，近似主体和阴影
        if subject < 0.03:
            print(f"注意：画面里几乎看不到主体（非白像素 {subject:.1%}），可能过曝或相机没对准，请看图确认")
        elif mean < 0.25:
            print(f"注意：画面整体偏暗（平均亮度 {mean:.2f}），请看图确认")
        else:
            print(f"画面检查：主体占比约 {subject:.0%}，平均亮度 {mean:.2f}")

    timing = {}
    if mode == "preview":
        t = time.perf_counter(); still(out / "渲染预览.png"); timing["预览图"] = time.perf_counter() - t
    else:
        t = time.perf_counter(); still(out / "展示图.png"); timing["展示图"] = time.perf_counter() - t
        scene.render.fps = 30
        scene.frame_start, scene.frame_end = 1, int(seconds * 30)
        drv = pivot.driver_add("rotation_euler", 2).driver  # 驱动表达式匀速转一圈，避开不同版本关键帧接口差异
        drv.type = "SCRIPTED"
        drv.expression = f"(frame - 1) / {scene.frame_end} * 2 * pi"
        s = scene.render.image_settings
        if hasattr(s, "media_type"):
            s.media_type = "VIDEO"
        s.file_format = "FFMPEG"
        scene.render.ffmpeg.format = "MPEG4"
        scene.render.ffmpeg.codec = "H264"
        scene.render.ffmpeg.constant_rate_factor = "HIGH"
        scene.render.filepath = str(out / "转台视频.mp4")
        t = time.perf_counter(); bpy.ops.render.render(animation=True); timing["转台视频"] = time.perf_counter() - t
    timing["合计"] = time.perf_counter() - t0
    print("结果", f"Blender {bpy.app.version_string}", scene.render.engine,
          "耗时(秒)", {k: round(v, 1) for k, v in timing.items()})


if __name__ == "__main__":
    if IN_BLENDER:
        in_blender()
    else:
        sys.exit(launcher())
