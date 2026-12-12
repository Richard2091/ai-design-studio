"""统一证据格式（所有 cadkit 工具共用的接口契约，改字段前先改这里的说明）。

每个工具调用产出一份证据 JSON：

{
  "schema": "cadkit.evidence/1",
  "tool": "measure.section",            # 工具名：<模块>.<动作>
  "tool_version": "0.1.0",
  "created": "2026-12-11T10:00:00+08:00",
  "inputs": [{"role": "model", "path": "原始.stp", "sha256": "..."}],
  "units": {"length": "mm", "angle": "deg"},
  "params": {...},                       # 调用参数（摆放、剖切面等），能据此复现
  "summary": "一句话结论（先摘要后细节）",
  "measurements": [                      # 图上每个数字都应能追溯到这里的某一条
    {"id": "M001", "name": "外径", "value": 12.0, "unit": "mm",
     "method": "回转面半径×2（face 3）",  # 测量方法：怎么量的，能复现
     "basis": "confirmed",               # confirmed 已确认 / derived 推导 / assumed 假设 / pending 待确认
     "source": {"face": 3}}              # 可选：面号、剖面、射线等定位信息
  ],
  "issues": [                            # 检查类工具的问题清单
    {"level": "error", "code": "GB14689.frame.margin",
     "message": "装订边 a=10，应为 25", "rule": "GB/T 14689-2008 表 1",
     "where": {"entity": "LWPOLYLINE", "layer": "..."}, "next_step": "..."}
  ],
  "outputs": [{"role": "drawing_dxf", "path": "...", "sha256": "..."}],   # 本次产出的文件
  "details": {...},                      # 可选：原始细节（完整测量表等），摘要之外的内容放这里
  "coverage": "检查范围说明：查了什么、没查什么（否定结论必须写搜索边界）",
  "status": "ok" | "issues" | "error",
  "error": null | {"category": "input" | "unsupported" | "dependency",
                   "message": "...", "next_step": "..."}
}

basis 四类与最终报告的四栏一一对应：已确认 / 推导 / 假设 / 待确认。
level：error 必须修；warning 要人判断；info 仅提示。status 由 issues 自动得出。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from pathlib import Path
from typing import Any

SCHEMA = "cadkit.evidence/1"
BASES = ("confirmed", "derived", "assumed", "pending")
BASIS_ZH = {"confirmed": "已确认", "derived": "推导", "assumed": "假设", "pending": "待确认"}
LEVELS = ("error", "warning", "info")


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(Path(path), "rb") as f:  # 用 Path 打开，中文路径安全
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Evidence:
    def __init__(self, tool: str, tool_version: str = "0.1.0", params: dict | None = None,
                 units: dict | None = None):
        self.d: dict[str, Any] = {
            "schema": SCHEMA, "tool": tool, "tool_version": tool_version,
            "created": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "inputs": [], "units": units or {"length": "mm", "angle": "deg"},
            "params": params or {}, "summary": "", "measurements": [], "issues": [],
            "outputs": [], "details": {}, "coverage": "", "status": "ok", "error": None,
        }

    def add_output(self, path: str | Path, role: str = "output") -> None:
        p = Path(path)
        self.d["outputs"].append({"role": role, "path": str(p),
                                  "sha256": file_sha256(p) if p.is_file() else None})

    # ---- 输入 ----
    def add_input(self, path: str | Path, role: str = "model") -> None:
        p = Path(path)
        self.d["inputs"].append({"role": role, "path": str(p),
                                 "sha256": file_sha256(p) if p.is_file() else None})

    # ---- 测量 ----
    def measure(self, name: str, value: Any, unit: str = "mm", method: str = "",
                basis: str = "confirmed", source: dict | None = None, id: str | None = None) -> str:
        if basis not in BASES:
            raise ValueError(f"basis 只能是 {BASES}，收到 {basis!r}")
        mid = id or f"M{len(self.d['measurements']) + 1:03d}"
        self.d["measurements"].append({"id": mid, "name": name, "value": value, "unit": unit,
                                       "method": method, "basis": basis, "source": source or {}})
        return mid

    # ---- 问题 ----
    def issue(self, level: str, code: str, message: str, rule: str = "",
              where: dict | None = None, next_step: str = "") -> None:
        if level not in LEVELS:
            raise ValueError(f"level 只能是 {LEVELS}，收到 {level!r}")
        self.d["issues"].append({"level": level, "code": code, "message": message, "rule": rule,
                                 "where": where or {}, "next_step": next_step})

    def fail(self, category: str, message: str, next_step: str) -> None:
        self.d["error"] = {"category": category, "message": message, "next_step": next_step}

    # ---- 输出 ----
    def to_dict(self) -> dict:
        d = self.d
        if d["error"]:
            d["status"] = "error"
        elif any(i["level"] == "error" for i in d["issues"]):
            d["status"] = "issues"
        else:
            d["status"] = "ok"
        return d

    def write(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return p


def load(path: str | Path) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("schema") != SCHEMA:
        raise ValueError(f"{path} 不是 {SCHEMA} 证据文件")
    return d
