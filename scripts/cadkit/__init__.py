"""cadkit：AI 设计工坊的原子工具库（与具体零件、行业无关）。

模块按能力形态划分：io（读写）、measure（测量/查看）、check（按规则包检查）、
drawing（出图零件库）、drawing_check（制图合规检查）、preview（网页预览）、render（渲染）、image（生图）。
所有工具产出 cadkit.evidence/1 证据（见 evidence.py），报错只用 errors.py 的三类。
规则数据不写死在代码里，从 Skill 根目录的 standards/*.yaml 读取。
"""
from pathlib import Path

__version__ = "0.1.0"
SKILL_ROOT = Path(__file__).resolve().parents[2]
STANDARDS_DIR = SKILL_ROOT / "standards"
