"""cadkit.standards：读规则包 standards/<name>.yaml（通用，制图 / 注塑 / 钣金 / 机加工 / 打印规则包都用它）。

用法：
    from cadkit import standards
    pack = standards.load("gb-drawing")          # 或给 yaml 文件路径
    pack.value("text.heights")                   # → [1.8, 2.5, ...]
    pack.rule("sheet.frame.margins")["clause"]   # → "表1"
    pack.cite("text.heights")                    # → "GB/T 14691-1993 3.1 字号"
    pack.tol("length")                           # → 0.5（tolerances 里的容差）
    pack.auto("text.heights")                    # → 该规则是否 check: auto

格式见 standards/README.md。缺字段、id 重复、引用不存在的来源、取不存在的规则，都抛 InputError。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import STANDARDS_DIR
from .errors import DependencyError, InputError

RULE_REQUIRED = ("id", "title", "standard", "clause", "requirement", "value", "check", "severity", "verified", "sources")
CHECKS = ("auto", "manual", "planned")
SEVERITIES = ("error", "warning", "info")
BASES = ("standard", "derived", "convention", "practice")  # practice：厂商设计指南 / 手册经验值，不是标准条文
SOURCE_REQUIRED = ("title", "url", "accessed", "reliability")

_cache: dict[Path, "Pack"] = {}


class Pack:
    def __init__(self, data: dict, path: Path):
        self.path = path
        self.data = data
        self.info: dict = data["pack"]
        self.id: str = self.info["id"]
        self.sources: dict = data["sources"]
        self.tolerances: dict = data.get("tolerances") or {}
        self.rules: dict[str, dict] = {r["id"]: r for r in data["rules"]}

    def __contains__(self, rid: str) -> bool:
        return rid in self.rules

    def rule(self, rid: str) -> dict:
        try:
            return self.rules[rid]
        except KeyError:
            raise InputError(f"规则包 {self.id} 里没有规则 {rid}",
                             f"在 {self.path.name} 的 rules 里补上 id: {rid}，或换用含此规则的规则包") from None

    def value(self, rid: str) -> Any:
        return self.rule(rid)["value"]

    def auto(self, rid: str) -> bool:
        return rid in self.rules and self.rules[rid]["check"] == "auto"

    def severity(self, rid: str) -> str:
        return self.rule(rid)["severity"]

    def cite(self, rid: str) -> str:
        r = self.rule(rid)
        clause = str(r.get("clause") or "").strip()
        return f"{r['standard']} {clause}".strip() if clause not in ("", "-") else str(r["standard"])

    def next_step(self, rid: str, default: str = "") -> str:
        return str(self.rule(rid).get("next_step") or default)

    def tol(self, key: str) -> float:
        t = self.tolerances.get(key)
        if t is None:
            raise InputError(f"规则包 {self.id} 的 tolerances 里没有 {key}",
                             f"在 {self.path.name} 的 tolerances 里补上 {key}: {{value: ..., unit: ..., note: ...}}")
        return float(t["value"]) if isinstance(t, dict) else float(t)

    def by_check(self, check: str) -> list[dict]:
        return [r for r in self.rules.values() if r["check"] == check]

    def unverified(self) -> list[dict]:
        return [r for r in self.rules.values() if not r["verified"]]


def _fail(path: Path, msg: str) -> InputError:
    return InputError(f"规则包 {path.name} 格式不对：{msg}", "按 standards/README.md 的格式改规则包后重试")


def validate(data: Any, path: Path) -> None:
    if not isinstance(data, dict):
        raise _fail(path, "顶层应是映射（pack / sources / rules）")
    for key in ("pack", "sources", "rules"):
        if key not in data:
            raise _fail(path, f"缺顶层字段 {key}")
    info = data["pack"]
    if not isinstance(info, dict) or not info.get("id") or not info.get("title"):
        raise _fail(path, "pack 需要 id 和 title")
    sources = data["sources"]
    if not isinstance(sources, dict):
        raise _fail(path, "sources 应是 编号→来源 的映射")
    for sid, s in sources.items():
        if not isinstance(s, dict):
            raise _fail(path, f"来源 {sid} 应是映射")
        miss = [k for k in SOURCE_REQUIRED if not s.get(k)]
        if miss:
            raise _fail(path, f"来源 {sid} 缺字段 {', '.join(miss)}")
    tols = data.get("tolerances") or {}
    if not isinstance(tols, dict):
        raise _fail(path, "tolerances 应是映射")
    for k, t in tols.items():
        v = t.get("value") if isinstance(t, dict) else t
        if not isinstance(v, (int, float)):
            raise _fail(path, f"容差 {k} 的 value 应是数字")
    rules = data["rules"]
    if not isinstance(rules, list) or not rules:
        raise _fail(path, "rules 应是非空列表")
    seen: set[str] = set()
    for i, r in enumerate(rules):
        if not isinstance(r, dict):
            raise _fail(path, f"第 {i + 1} 条规则应是映射")
        rid = r.get("id") or f"第 {i + 1} 条"
        miss = [k for k in RULE_REQUIRED if k not in r]
        if miss:
            raise _fail(path, f"规则 {rid} 缺字段 {', '.join(miss)}")
        if rid in seen:
            raise _fail(path, f"规则 id {rid} 重复")
        seen.add(rid)
        if r["check"] not in CHECKS:
            raise _fail(path, f"规则 {rid} 的 check 只能是 {'/'.join(CHECKS)}，现在是 {r['check']!r}")
        if r["severity"] not in SEVERITIES:
            raise _fail(path, f"规则 {rid} 的 severity 只能是 {'/'.join(SEVERITIES)}，现在是 {r['severity']!r}")
        if not isinstance(r["verified"], bool):
            raise _fail(path, f"规则 {rid} 的 verified 应是 true/false")
        if "basis" in r and r["basis"] not in BASES:
            raise _fail(path, f"规则 {rid} 的 basis 只能是 {'/'.join(BASES)}")
        if not isinstance(r["sources"], list):
            raise _fail(path, f"规则 {rid} 的 sources 应是列表")
        bad = [s for s in r["sources"] if s not in sources]
        if bad:
            raise _fail(path, f"规则 {rid} 引用了不存在的来源 {', '.join(map(str, bad))}")
        if r["verified"] and not r["sources"]:
            raise _fail(path, f"规则 {rid} 标了 verified: true 却没有来源")


def resolve(name: str | Path) -> Path:
    p = Path(name)
    if p.suffix.lower() in (".yaml", ".yml") or p.is_file():
        return p
    return STANDARDS_DIR / f"{name}.yaml"


def available() -> list[str]:
    return sorted(p.stem for p in STANDARDS_DIR.glob("*.yaml")) if STANDARDS_DIR.is_dir() else []


def load(name: str | Path, *, reload: bool = False) -> Pack:
    """读规则包：name 是包名（standards/<name>.yaml）或 yaml 文件路径。"""
    path = resolve(name).resolve()
    if not reload and path in _cache:
        return _cache[path]
    if not path.is_file():
        have = "、".join(available()) or "（standards 目录为空）"
        raise InputError(f"找不到规则包 {name}（{path}）", f"可用的规则包：{have}")
    try:
        import yaml
    except ImportError as e:
        raise DependencyError("读规则包需要 pyyaml", "运行 python scripts/setup_env.py，或 <venv python> -m pip install pyyaml") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise InputError(f"规则包 {path.name} 不是合法 YAML：{e}", "修正 YAML 语法（缩进、冒号、引号）后重试") from e
    validate(data, path)
    pack = Pack(data, path)
    if pack.id != path.stem:
        raise _fail(path, f"pack.id={pack.id} 与文件名 {path.stem} 不一致")
    _cache[path] = pack
    return pack
