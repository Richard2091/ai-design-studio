"""网页预览（观察类原子能力）：把 3D 模型或 2D 平面图做成一个离线单文件 HTML，双击用浏览器打开，不用装任何软件。

用法：
  python web_preview.py 3d <模型.stl | 店铺.glb> --out <预览.html> [--title 名称] [--color "#E6C9A0"]
  python web_preview.py 2d <平面图.dxf> --out <预览.html> [--title 名称]
  python cadkit_cli.py preview 3d|2d <文件> --out <预览.html> [--title 名称] [--json 证据.json]
3D：鼠标左键拖动旋转、滚轮缩放、右键（或按住 Shift）拖动平移、双击复位；手机单指旋转、双指缩放；
    按钮切换正面/侧面/俯视、外框尺寸、地面网格。查看器是本脚本自带的 WebGL 代码，不依赖 three.js 等外部库。
2D：滚轮缩放、拖动平移、双击复位；平面图转成 SVG 内嵌，中文文字已转成线条，离线也能正常显示。
页面里没有任何外部链接，断网也能打开；文件可以直接微信发给别人。

函数：load_meshes / write_3d / write_2d 与原 web_preview.py 完全一致；preview_3d / preview_2d 另外产出证据。
"""
from __future__ import annotations

import base64
import html
import json
from pathlib import Path

try:
    import numpy as np
except ImportError as _e:  # numpy 随 trimesh 安装
    from .errors import DependencyError
    from .io import SETUP_HINT
    raise DependencyError(f"缺少依赖库 numpy（{_e}）", SETUP_HINT) from _e

from .evidence import Evidence
from .errors import InputError
from .io import MESH_EXTS, check_file, read_dxf, require


def _linear_to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


MAT_IDS = {"default": 0, "paint": 1, "floor": 2, "wood": 3, "stone": 4, "metal": 5, "glass": 6, "fabric": 7,
           "plant": 8, "ceramic": 9, "lamp": 10, "plastic": 11, "rubber": 12}


def load_meshes(path: Path, color: str, material: str = "default"):
    """返回 [(顶点 mm, 三角面, 屏幕色, 材质类型), ...]。GLB 按 glTF 规范是米、Y 轴朝上，这里换回毫米、Z 轴朝上；
    材质类型取自 shop_3d.py 写的材质名前缀（如 wood_CD985D）。"""
    path = check_file(path, MESH_EXTS, "网格模型")
    trimesh = require("trimesh")
    if path.suffix.lower() in (".glb", ".gltf"):
        scene = trimesh.load(path, force="scene")
        out = []
        for node in scene.graph.nodes_geometry:
            tf, gname = scene.graph[node]
            g = scene.geometry[gname]
            v = trimesh.transform_points(g.vertices, tf) * 1000.0
            v = np.column_stack([v[:, 0], -v[:, 2], v[:, 1]])  # Y 朝上 → Z 朝上
            rgb, kind = (200, 200, 200), "default"
            mat = getattr(g.visual, "material", None)
            if mat is not None and getattr(mat, "baseColorFactor", None) is not None:
                lin = np.asarray(mat.baseColorFactor[:3], dtype=float) / 255.0
                rgb = tuple(int(round(255 * _linear_to_srgb(c))) for c in lin)
            if mat is not None and getattr(mat, "name", None):
                kind = str(mat.name).split("_")[0]
            out.append((v, np.asarray(g.faces), rgb, kind if kind in MAT_IDS else "default"))
        return out
    m = trimesh.load_mesh(path, force="mesh")
    if len(m.faces) == 0:
        raise InputError(f"网格文件里没有三角面：{path}", "文件可能损坏或是空的；用建模软件重新导出 STL（二进制）")
    return [(np.asarray(m.vertices), np.asarray(m.faces), _hex_rgb(color), material)]


def crease_normals(v: np.ndarray, f: np.ndarray, crease_deg: float = 35.0) -> np.ndarray:
    """每个三角形顶点的法线：只和法线夹角小于 crease_deg 的相邻面做面积加权平均。
    曲面（大圆角）平滑过渡，真正的棱角保持锐利；纯平面着色会让圆角看起来一棱一棱的（2026-12-11 实测）。"""
    import trimesh
    m = trimesh.Trimesh(vertices=v, faces=f, process=True)  # 合并重合顶点，算邻接
    fn, area = m.face_normals, m.area_faces
    vf = m.vertex_faces  # (顶点数, 最大邻面数)，空位为 -1
    corners = m.faces.reshape(-1)                # 每个三角形的 3 个顶点
    own = np.repeat(np.arange(len(m.faces)), 3)  # 这个角属于哪个面
    inc = vf[corners]                            # (角数, 最大邻面数)
    valid = inc >= 0
    inc_safe = np.where(valid, inc, 0)
    dots = np.einsum("ij,ikj->ik", fn[own], fn[inc_safe])
    w = np.where(valid & (dots > np.cos(np.radians(crease_deg))), area[inc_safe], 0.0)
    n = np.einsum("ik,ikj->ij", w, fn[inc_safe])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.where(ln > 1e-12, n / np.maximum(ln, 1e-12), fn[own])
    # 合并顶点后三角形顺序和输入一致（process 不删面时），按输入面数对齐
    if len(m.faces) != len(f):
        tri = v[f]
        fn0 = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        fn0 /= np.maximum(np.linalg.norm(fn0, axis=1, keepdims=True), 1e-12)
        return np.repeat(fn0, 3, axis=0)
    return n


def pack(meshes) -> dict:
    """展开成逐面顶点（平面着色），位置 float32、法线 int8、颜色 uint8，base64 内嵌。"""
    # 玻璃放在最后单独画（半透明要在不透明物体之后画）
    meshes = sorted(meshes, key=lambda m: m[3] == "glass")
    pos, nor, col, mid = [], [], [], []
    for v, f, rgb, kind in meshes:
        tri = v[f]  # (n, 3, 3)
        pos.append(tri.reshape(-1, 3))
        nor.append(crease_normals(v, f))
        col.append(np.tile(np.array(rgb, dtype=np.uint8), (len(f) * 3, 1)))
        mid.append(np.full(len(f) * 3, MAT_IDS[kind], dtype=np.uint8))
    pos = np.concatenate(pos).astype(np.float64)
    nor = np.clip(np.round(np.concatenate(nor) * 127), -127, 127).astype(np.int8)
    col = np.concatenate(col).astype(np.uint8)
    mid = np.concatenate(mid)
    lo, hi = pos.min(axis=0), pos.max(axis=0)
    # 坐标按外框量化成 0~65535（6 米的店误差约 0.1 毫米），体积减半，手机和微信打开更快
    span = np.maximum(hi - lo, 1e-6)
    q = np.round((pos - lo) / span * 65535).astype(np.uint16)
    # 四段数据拼起来 zlib 压缩：带网孔的零件三角面很多，不压缩 4 MB、预览窗口打不开（2026-12-11 实测），压缩后约三分之一
    import zlib
    blob = zlib.compress(q.tobytes() + nor.tobytes() + col.tobytes() + mid.tobytes(), 9)
    return {"z": base64.b64encode(blob).decode(), "span": span.round(4).tolist(),
            "count": int(len(pos)), "opaque": int((mid != MAT_IDS["glass"]).sum()),
            "min": lo.round(2).tolist(), "max": hi.round(2).tolist()}


PAGE_3D = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>__TITLE__ · 3D 预览</title>
<style>
html,body{margin:0;height:100%;background:#f4f2ee;user-select:none;-webkit-user-select:none;font-family:"Microsoft YaHei","PingFang SC",sans-serif;color:#2b2b2b;overflow:hidden}
canvas{display:block;width:100%;height:100%;touch-action:none}
#bar{position:fixed;left:12px;top:12px;right:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;pointer-events:none}
#bar>*{pointer-events:auto}
h1{font-size:16px;margin:0 8px 0 0;background:rgba(255,255,255,.85);padding:6px 10px;border-radius:8px}
button{font:inherit;font-size:14px;border:1px solid #c9c3b8;background:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
button.on{background:#2b2b2b;color:#fff;border-color:#2b2b2b}
#size{position:fixed;left:12px;bottom:12px;background:rgba(255,255,255,.9);padding:8px 12px;border-radius:8px;font-size:14px;line-height:1.6}
#tip{position:fixed;right:12px;bottom:12px;font-size:12px;color:#777;text-align:right}
@media(max-width:600px){#tip{display:none}h1{font-size:14px}}
#err{display:none;position:fixed;inset:0;align-items:center;justify-content:center;font-size:16px;padding:24px;text-align:center}
</style></head><body>
<canvas id="c"></canvas>
<div id="bar"><h1>__TITLE__</h1>
<button data-v="iso">斜看</button><button data-v="front">正面</button><button data-v="side">侧面</button><button data-v="top">俯视</button>
<button id="bbox" class="on">外框尺寸</button><button id="grid" class="on">地面网格</button></div>
<div id="size"></div>
<div id="tip">左键拖动旋转 · 滚轮缩放 · 右键或 Shift 拖动平移 · 双击复位<br>手机：单指旋转 · 双指缩放</div>
<div id="err">这个浏览器打不开 3D（WebGL 被关闭）。请换用 Chrome、Edge 或 Safari 打开。</div>
<script>
const M=__DATA__;
const cv=document.getElementById('c');
const gl=cv.getContext('webgl',{antialias:true});
if(!gl){document.getElementById('err').style.display='flex';throw new Error('no webgl');}
function b64u8(s){const b=atob(s),u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u;}
(async()=>{let raw;
try{raw=new Uint8Array(await new Response(new Blob([b64u8(M.z)]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer());}
catch(e){const er=document.getElementById('err');er.textContent='这个浏览器版本太旧，打不开 3D 预览。请换用最新的 Chrome、Edge 或 Safari。';er.style.display='flex';return;}
let o=0;const take=(n,T)=>{const s=raw.slice(o,o+n);o+=n;return new T(s.buffer);};
const Q=take(M.count*6,Uint16Array),N=take(M.count*3,Int8Array),C=take(M.count*3,Uint8Array),MT=take(M.count,Uint8Array);
const P=new Float32Array(Q.length);for(let i=0;i<Q.length;i++)P[i]=M.min[i%3]+Q[i]/65535*M.span[i%3];
start(P,N,C,MT);})();
function start(P,N,C,MT){
const lo=M.min,hi=M.max,ctr=[(lo[0]+hi[0])/2,(lo[1]+hi[1])/2,(lo[2]+hi[2])/2];
const ext=[hi[0]-lo[0],hi[1]-lo[1],hi[2]-lo[2]],R=Math.hypot(...ext)/2||1;
const fmt=v=>v>=1000?(v/1000).toFixed(2)+' 米':v.toFixed(1)+' 毫米';
document.getElementById('size').innerHTML='外形尺寸<br>宽 '+fmt(ext[0])+' × 深 '+fmt(ext[1])+' × 高 '+fmt(ext[2]);
function sh(t,s){const o=gl.createShader(t);gl.shaderSource(o,s);gl.compileShader(o);return o;}
function prog(vs,fs){const p=gl.createProgram();gl.attachShader(p,sh(gl.VERTEX_SHADER,vs));gl.attachShader(p,sh(gl.FRAGMENT_SHADER,fs));gl.linkProgram(p);return p;}
// 材质：0 默认 1 墙漆 2 木地板 3 木 4 石材 5 金属 6 玻璃 7 布艺 8 植物 9 陶瓷 10 灯罩（与 Blender 渲染同一套类型）
const meshP=prog(`attribute vec3 p;attribute vec3 n;attribute vec3 c;attribute float m;uniform mat4 mvp;
varying vec3 vn;varying vec3 vc;varying vec3 vp;varying float vm;
void main(){gl_Position=mvp*vec4(p,1.);vn=n/127.;vc=c/255.;vp=p;vm=m;}`,
`precision highp float;varying vec3 vn;varying vec3 vc;varying vec3 vp;varying float vm;uniform vec3 l1;uniform vec3 l2;uniform vec3 eye;
float h3(vec3 q){return fract(sin(dot(q,vec3(12.9898,78.233,37.719)))*43758.5453);}
float vnoise(vec3 q){vec3 i=floor(q),f=fract(q);f=f*f*(3.-2.*f);
return mix(mix(mix(h3(i),h3(i+vec3(1,0,0)),f.x),mix(h3(i+vec3(0,1,0)),h3(i+vec3(1,1,0)),f.x),f.y),
mix(mix(h3(i+vec3(0,0,1)),h3(i+vec3(1,0,1)),f.x),mix(h3(i+vec3(0,1,1)),h3(i+vec3(1,1,1)),f.x),f.y),f.z);}
void main(){vec3 n=normalize(vn);vec3 col=vc;float spec=0.;float a=1.;int m=int(vm+.5);
if(m==3){float g=vnoise(vp*.01);float r=sin((vp.x*.7+vp.y*.3)*.22+g*9.)*.5+.5;float f=vnoise(vp*.08);col*=.93+.06*r+.04*f;}
else if(m==2){float plank=floor(vp.x/180.);float g=vnoise(vec3(plank*3.1,vp.y*.003,0.));col*=.88+.14*g;
if(fract(vp.x/180.)<.012)col*=.75;if(fract((vp.y+plank*417.)/1200.)<.004)col*=.8;}
else if(m==4){float g=vnoise(vp*.03);col*=.92+.1*g;spec=.35;}
else if(m==5){spec=.7;}
else if(m==6){a=.28;spec=.6;}
else if(m==7){float g=vnoise(vp*.2);col*=.94+.08*g;}
else if(m==8){float g=vnoise(vp*.02);col*=.8+.35*g;}
else if(m==9){spec=.4;}
else if(m==11){spec=.45;}
else if(m==12){col*=.95;}
float d=.62+.3*max(dot(n,l1),0.)+.12*max(dot(n,l2),0.)+.06*max(n.z,0.);
if(m==10){d=1.25;}
vec3 v=normalize(eye-vp);vec3 hv=normalize(l1+v);float sp=spec*pow(max(dot(n,hv),0.),40.);
gl_FragColor=vec4(pow(col*d,vec3(.95))+sp,a);}`);
const lineP=prog(`attribute vec3 p;uniform mat4 mvp;void main(){gl_Position=mvp*vec4(p,1.);}`,
`precision mediump float;uniform vec4 col;void main(){gl_FragColor=col;}`);
function buf(a){const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,a,gl.STATIC_DRAW);return b;}
const bp=buf(P),bn=buf(N),bc=buf(C),bm=buf(new Float32Array(MT));
// 外框线
const [x0,y0,z0]=lo,[x1,y1,z1]=hi;
const box=new Float32Array([x0,y0,z0,x1,y0,z0,x1,y0,z0,x1,y1,z0,x1,y1,z0,x0,y1,z0,x0,y1,z0,x0,y0,z0,
x0,y0,z1,x1,y0,z1,x1,y0,z1,x1,y1,z1,x1,y1,z1,x0,y1,z1,x0,y1,z1,x0,y0,z1,
x0,y0,z0,x0,y0,z1,x1,y0,z0,x1,y0,z1,x1,y1,z0,x1,y1,z1,x0,y1,z0,x0,y1,z1]);
const bb=buf(box);
// 地面网格：按尺寸选 10 毫米 / 100 毫米 / 1 米一格
const step=R>3000?1000:R>300?100:10,half=Math.ceil(R*1.6/step)*step,g=[];
for(let v=-half;v<=half;v+=step){g.push(ctr[0]+v,ctr[1]-half,z0,ctr[0]+v,ctr[1]+half,z0,ctr[0]-half,ctr[1]+v,z0,ctr[0]+half,ctr[1]+v,z0);}
const gridA=new Float32Array(g),bg=buf(gridA);
let showBox=true,showGrid=true;
let yaw=-0.6,pitch=0.5,dist=R*2.8,pan=[0,0,0];
const views={iso:[-0.6,0.5],front:[0,0.02],side:[Math.PI/2,0.02],top:[0,1.55]};
// 页面在后台或窗口还没显示时画布宽度是 0，会算出无穷远的相机（2026-12-11 实测空白），这时先按 1:1 算
function fitDist(){let asp=cv.clientWidth/cv.clientHeight;if(!isFinite(asp)||asp<=0)asp=1;return R*2.8*Math.max(1,1.45/asp);}
function reset(v){[yaw,pitch]=views[v||'iso'];dist=fitDist();pan=[0,0,0];draw();}
function mul(a,b){const r=new Float32Array(16);for(let i=0;i<4;i++)for(let j=0;j<4;j++){let s=0;for(let k=0;k<4;k++)s+=a[k*4+j]*b[i*4+k];r[i*4+j]=s;}return r;}
function camera(){const cp=Math.cos(pitch),e=[Math.sin(yaw)*cp,-Math.cos(yaw)*cp,Math.sin(pitch)];
const t=[ctr[0]+pan[0],ctr[1]+pan[1],ctr[2]+pan[2]],eye=[t[0]+e[0]*dist,t[1]+e[1]*dist,t[2]+e[2]*dist];
let f=[t[0]-eye[0],t[1]-eye[1],t[2]-eye[2]];const fl=Math.hypot(...f);f=f.map(x=>x/fl);
let up=[0,0,1];if(Math.abs(f[2])>0.999)up=[Math.sin(yaw),-Math.cos(yaw),0].map(x=>-x);
let s=[f[1]*up[2]-f[2]*up[1],f[2]*up[0]-f[0]*up[2],f[0]*up[1]-f[1]*up[0]];const sl=Math.hypot(...s);s=s.map(x=>x/sl);
const u=[s[1]*f[2]-s[2]*f[1],s[2]*f[0]-s[0]*f[2],s[0]*f[1]-s[1]*f[0]];
const view=new Float32Array([s[0],u[0],-f[0],0,s[1],u[1],-f[1],0,s[2],u[2],-f[2],0,
-(s[0]*eye[0]+s[1]*eye[1]+s[2]*eye[2]),-(u[0]*eye[0]+u[1]*eye[1]+u[2]*eye[2]),f[0]*eye[0]+f[1]*eye[1]+f[2]*eye[2],1]);
const asp=cv.width/cv.height,fov=0.75,n=dist*0.01,fa=dist*10,q=1/Math.tan(fov/2);
const proj=new Float32Array([q/asp,0,0,0,0,q,0,0,0,0,(fa+n)/(n-fa),-1,0,0,2*fa*n/(n-fa),0]);
return {mvp:mul(proj,view),s,u,eye};}
function attr(p,name,b,size,type,norm){const l=gl.getAttribLocation(p,name);gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.enableVertexAttribArray(l);gl.vertexAttribPointer(l,size,type,norm,0,0);return l;}
function draw(){const w=cv.clientWidth*devicePixelRatio,h=cv.clientHeight*devicePixelRatio;if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h;}
gl.viewport(0,0,cv.width,cv.height);gl.clearColor(.957,.949,.933,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.enable(gl.DEPTH_TEST);
const {mvp,eye}=camera();
gl.useProgram(meshP);gl.uniformMatrix4fv(gl.getUniformLocation(meshP,'mvp'),false,mvp);gl.uniform3fv(gl.getUniformLocation(meshP,'eye'),eye);
const L1=[Math.sin(yaw-0.6)*0.6,-Math.cos(yaw-0.6)*0.6,0.75],L2=[-L1[0],-L1[1],0.3];
gl.uniform3fv(gl.getUniformLocation(meshP,'l1'),L1.map(x=>x/Math.hypot(...L1)));gl.uniform3fv(gl.getUniformLocation(meshP,'l2'),L2.map(x=>x/Math.hypot(...L2)));
const a1=attr(meshP,'p',bp,3,gl.FLOAT,false),a2=attr(meshP,'n',bn,3,gl.BYTE,false),a3=attr(meshP,'c',bc,3,gl.UNSIGNED_BYTE,false),a4=attr(meshP,'m',bm,1,gl.FLOAT,false);
gl.drawArrays(gl.TRIANGLES,0,M.opaque);
if(M.count>M.opaque){gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);gl.depthMask(false);
gl.drawArrays(gl.TRIANGLES,M.opaque,M.count-M.opaque);gl.depthMask(true);gl.disable(gl.BLEND);}
[a1,a2,a3,a4].forEach(l=>gl.disableVertexAttribArray(l));
gl.useProgram(lineP);gl.uniformMatrix4fv(gl.getUniformLocation(lineP,'mvp'),false,mvp);
if(showGrid){gl.uniform4fv(gl.getUniformLocation(lineP,'col'),[.78,.76,.72,1]);const l=attr(lineP,'p',bg,3,gl.FLOAT,false);gl.drawArrays(gl.LINES,0,gridA.length/3);gl.disableVertexAttribArray(l);}
if(showBox){gl.uniform4fv(gl.getUniformLocation(lineP,'col'),[.85,.35,.2,1]);const l=attr(lineP,'p',bb,3,gl.FLOAT,false);gl.drawArrays(gl.LINES,0,24);gl.disableVertexAttribArray(l);}}
// 交互
let drag=null,last=[0,0],touches={};
cv.addEventListener('contextmenu',e=>e.preventDefault());
cv.addEventListener('pointerdown',e=>{cv.setPointerCapture(e.pointerId);touches[e.pointerId]=[e.clientX,e.clientY];
drag=(e.button===2||e.shiftKey)?'pan':'rot';last=[e.clientX,e.clientY];});
cv.addEventListener('pointerup',e=>{delete touches[e.pointerId];drag=null;});
cv.addEventListener('pointermove',e=>{if(!drag)return;const ids=Object.keys(touches);
if(ids.length===2){const a=touches[ids[0]],b=touches[ids[1]],d0=Math.hypot(a[0]-b[0],a[1]-b[1]);touches[e.pointerId]=[e.clientX,e.clientY];
const c=touches[ids[0]],d=touches[ids[1]],d1=Math.hypot(c[0]-d[0],c[1]-d[1]);if(d0>0)dist=Math.min(R*20,Math.max(R*0.3,dist*d0/d1));draw();return;}
touches[e.pointerId]=[e.clientX,e.clientY];const dx=e.clientX-last[0],dy=e.clientY-last[1];last=[e.clientX,e.clientY];
if(drag==='rot'){yaw-=dx*0.008;pitch=Math.max(-0.2,Math.min(1.55,pitch+dy*0.008));}
else{const {s,u}=camera(),k=dist*0.0015;for(let i=0;i<3;i++)pan[i]+=-s[i]*dx*k+u[i]*dy*k;}draw();});
cv.addEventListener('wheel',e=>{e.preventDefault();dist=Math.min(R*20,Math.max(R*0.3,dist*Math.exp(e.deltaY*0.001)));draw();},{passive:false});
cv.addEventListener('dblclick',()=>reset());
document.querySelectorAll('button[data-v]').forEach(b=>b.onclick=()=>reset(b.dataset.v));
document.getElementById('bbox').onclick=e=>{showBox=!showBox;e.target.classList.toggle('on',showBox);draw();};
document.getElementById('grid').onclick=e=>{showGrid=!showGrid;e.target.classList.toggle('on',showGrid);draw();};
let fitted=cv.clientWidth>0;addEventListener('resize',()=>{if(!fitted&&cv.clientWidth>0){fitted=true;dist=fitDist();}draw();});reset();
}
</script></body></html>"""

PAGE_2D = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>__TITLE__ · 图纸预览</title>
<style>
html,body{margin:0;height:100%;background:#fff;user-select:none;-webkit-user-select:none;font-family:"Microsoft YaHei","PingFang SC",sans-serif;overflow:hidden}
#wrap{position:fixed;inset:0;touch-action:none;cursor:grab}
#wrap svg{width:100%;height:100%}
#bar{position:fixed;left:12px;top:12px;display:flex;gap:8px;align-items:center}
h1{font-size:16px;margin:0;background:rgba(255,255,255,.9);padding:6px 10px;border-radius:8px;border:1px solid #e3ded5}
button{font:inherit;font-size:14px;border:1px solid #c9c3b8;background:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
#tip{position:fixed;right:12px;bottom:12px;font-size:12px;color:#777;text-align:right}
</style></head><body>
<div id="wrap">__SVG__</div>
<div id="bar"><h1>__TITLE__</h1><button id="fit">适应窗口</button><button id="in">放大</button><button id="out">缩小</button></div>
<div id="tip">滚轮缩放 · 拖动平移 · 双击复位<br>手机：单指拖动 · 双指缩放 · 单位：毫米</div>
<script>
const svg=document.querySelector('#wrap svg'),wrap=document.getElementById('wrap');
svg.removeAttribute('width');svg.removeAttribute('height');svg.setAttribute('preserveAspectRatio','xMidYMid meet');
const vb0=svg.getAttribute('viewBox').split(/[ ,]+/).map(Number);let vb=vb0.slice();
const set=()=>svg.setAttribute('viewBox',vb.join(' '));
function zoom(k,cx,cy){const r=wrap.getBoundingClientRect();const px=vb[0]+(cx-r.left)/r.width*vb[2],py=vb[1]+(cy-r.top)/r.height*vb[3];
vb[2]*=k;vb[3]*=k;vb[0]=px-(cx-r.left)/r.width*vb[2];vb[1]=py-(cy-r.top)/r.height*vb[3];set();}
wrap.addEventListener('wheel',e=>{e.preventDefault();zoom(Math.exp(e.deltaY*0.0015),e.clientX,e.clientY);},{passive:false});
let pts={},last=null;
wrap.addEventListener('pointerdown',e=>{wrap.setPointerCapture(e.pointerId);pts[e.pointerId]=[e.clientX,e.clientY];last=[e.clientX,e.clientY];});
wrap.addEventListener('pointerup',e=>{delete pts[e.pointerId];last=null;});
wrap.addEventListener('pointermove',e=>{if(!last)return;const ids=Object.keys(pts);
if(ids.length===2){const a=pts[ids[0]],b=pts[ids[1]],d0=Math.hypot(a[0]-b[0],a[1]-b[1]);pts[e.pointerId]=[e.clientX,e.clientY];
const c=pts[ids[0]],d=pts[ids[1]],d1=Math.hypot(c[0]-d[0],c[1]-d[1]);if(d1>0)zoom(d0/d1,(c[0]+d[0])/2,(c[1]+d[1])/2);return;}
pts[e.pointerId]=[e.clientX,e.clientY];const r=wrap.getBoundingClientRect();
vb[0]-=(e.clientX-last[0])/r.width*vb[2];vb[1]-=(e.clientY-last[1])/r.height*vb[3];last=[e.clientX,e.clientY];set();});
wrap.addEventListener('dblclick',()=>{vb=vb0.slice();set();});
document.getElementById('fit').onclick=()=>{vb=vb0.slice();set();};
document.getElementById('in').onclick=()=>{const r=wrap.getBoundingClientRect();zoom(0.7,r.left+r.width/2,r.top+r.height/2);};
document.getElementById('out').onclick=()=>{const r=wrap.getBoundingClientRect();zoom(1/0.7,r.left+r.width/2,r.top+r.height/2);};
</script></body></html>"""


def write_3d(meshes, out: Path, title: str) -> Path:
    data = pack(meshes)
    page = PAGE_3D.replace("__TITLE__", html.escape(title)).replace("__DATA__", json.dumps(data))
    out.write_text(page, encoding="utf-8")
    return out


def write_2d(dxf: Path, out: Path, title: str) -> Path:
    doc = read_dxf(dxf)
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg
    msp = doc.modelspace()
    backend = svg.SVGBackend()
    # 白底：CAD 默认深色背景在网页里线条看不清（2026-12-11 实测）；7 号色在白底上自动变黑
    cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE)
    Frontend(RenderContext(doc), backend, config=cfg).draw_layout(msp)
    # 内容按 A3 横版留边排好，线宽给个下限，缩小看全图时线条也清楚
    page = layout.Page(420, 297, layout.Units.mm, margins=layout.Margins.all(10))
    page_svg = backend.get_string(page, settings=layout.Settings(fit_page=True, min_stroke_width=0.25, fixed_stroke_width=0.35))
    page = PAGE_2D.replace("__TITLE__", html.escape(title)).replace("__SVG__", page_svg)
    out.write_text(page, encoding="utf-8")
    return out


def _page_evidence(tool: str, src: Path, out: Path, params: dict) -> Evidence:
    ev = Evidence(tool, params=params)
    ev.add_input(src, "model" if tool.endswith("3d") else "drawing")
    ev.add_output(out, "preview_html")
    return ev


def preview_3d(src: str | Path, out: str | Path, title: str = "", color: str = "#E6C9A0") -> Evidence:
    """STL / GLB → 离线 3D 网页预览，返回证据（网页登记在 outputs）。"""
    src, out = Path(src), Path(out)
    meshes = load_meshes(src, color)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_3d(meshes, out, title or src.stem)
    ev = _page_evidence("preview.3d", src, out, {"title": title or src.stem, "color": color})
    n = sum(len(m[1]) for m in meshes)
    ev.measure("三角面数", n, "个", "预览里画的三角面总数（全部部件之和）")
    ev.measure("部件数", len(meshes), "个", "GLB 节点数（STL 为 1）")
    ev.measure("网页大小", round(out.stat().st_size / 1024, 1), "KB", "生成的 HTML 文件大小")
    ev.d["summary"] = f"已生成网页预览：{out}（{out.stat().st_size / 1024:.0f} KB），双击用浏览器打开，不需要联网"
    ev.d["coverage"] = "只做可视化，不做任何检查；坐标按外框量化成 16 位整数（6 米误差约 0.1 毫米），量尺寸请用 measure"
    return ev


def preview_2d(src: str | Path, out: str | Path, title: str = "") -> Evidence:
    """DXF → 离线 SVG 网页预览，返回证据（网页登记在 outputs）。"""
    src, out = Path(src), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_2d(src, out, title or src.stem)
    ev = _page_evidence("preview.2d", src, out, {"title": title or src.stem})
    ev.measure("网页大小", round(out.stat().st_size / 1024, 1), "KB", "生成的 HTML 文件大小")
    ev.d["summary"] = f"已生成网页预览：{out}（{out.stat().st_size / 1024:.0f} KB），双击用浏览器打开，不需要联网"
    ev.d["coverage"] = "只画模型空间（modelspace），按 A3 横版适配；不检查图纸内容，查图用 check-drawing"
    return ev
