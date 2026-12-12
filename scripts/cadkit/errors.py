"""统一报错分类（接口契约）。工具出错只抛这三类之一，CLI 统一转成证据 JSON 的 error 字段并给出下一步。

- InputError：输入不对（文件不存在、格式坏、参数越界、单位不明）→ 让用户/Agent 改输入
- UnsupportedError：目标不支持（DWG、多实体装配、自由曲面雕塑等超出本工具能力）→ 说明边界和替代办法
- DependencyError：缺依赖（build123d / ezdxf / Blender / 字体没装）→ 给安装命令
"""
from __future__ import annotations


class CadkitError(Exception):
    category = "input"

    def __init__(self, message: str, next_step: str = ""):
        super().__init__(message)
        self.message = message
        self.next_step = next_step

    def to_dict(self) -> dict:
        return {"category": self.category, "message": self.message, "next_step": self.next_step}


class InputError(CadkitError):
    category = "input"


class UnsupportedError(CadkitError):
    category = "unsupported"


class DependencyError(CadkitError):
    category = "dependency"


EXIT_CODES = {"ok": 0, "issues": 1, "input": 2, "unsupported": 3, "dependency": 4}
