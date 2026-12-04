#!/usr/bin/env python3
"""
故事状态契约（Story State Schema）

解决问题：LLM 自由命名 flag / 虚构关系 key，导致运行时只能"计数"、
无法真正判断条件（见 docs/IMPROVEMENTS.md §1.3 问题 3、§2.1）。

核心规则：
1. 状态变量先声明后使用（flags / stats / relations）。
2. 选择的 consequences 只能引用已声明的变量；未知 flag 丢弃并告警，
   关系 key 规范化为 relationships.json 中的方向，未知端点丢弃并告警。
3. 条件表达式（condition）只能是受支持的类型，且只引用已声明变量。

本模块是纯 Python、无第三方依赖，VN 生成器 / Twine 生成器 / 音频计划共用。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

FLAG_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
STAT_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

# 常见"伪角色"端点：LLM 喜欢把抽象概念当成关系对象
ABSTRACT_ENDPOINTS = {
    "narrator", "society", "world", "self", "himself", "herself", "everyone",
    "all", "others", "public", "fate", "god", "author", "reader",
    "willpower", "moral", "reputation", "love", "money", "hope", "despair",
}

SUPPORTED_CONDITION_TYPES = {
    "flag", "flag_count", "stat", "relation", "hint_count", "min_chapters",
}
SUPPORTED_OPS = {">=", "<=", ">", "<", "==", "!="}


def _slug(name: str) -> str:
    """把任意字符串规整成合法 flag 名（英文蛇形）。"""
    s = re.sub(r"[^a-zA-Z0-9]+", "_", str(name)).strip("_").lower()
    if not s:
        return ""
    if not s[0].isalpha():
        s = "f_" + s
    return s[:40]


class StoryState:
    """状态变量表 + 校验/归一工具。"""

    def __init__(self) -> None:
        self.flags: Dict[str, str] = {}                 # name -> description
        self.stats: Dict[str, Dict[str, Any]] = {}      # name -> {label, initial, min, max, description}
        self.relations: Dict[str, Dict[str, Any]] = {}  # key -> {from, to, type, initial}
        self.warnings: List[str] = []
        self.strict: bool = True                        # 有声明时严格校验

        self._pair_index: Dict[frozenset, str] = {}
        self._char_names: set = set()

    # ── 构建 ──────────────────────────────────────────────────

    @classmethod
    def from_analysis(cls, analysis: Dict, outline: Optional[Dict] = None) -> "StoryState":
        """从分析结果（+可选大纲的 state_vars）构建状态表。"""
        state = cls()

        for char in analysis.get("characters", []) or []:
            name = (char.get("name") or "").strip()
            if name:
                state._char_names.add(name)

        for rel in analysis.get("relationships", []) or []:
            a = (rel.get("from") or "").strip()
            b = (rel.get("to") or "").strip()
            if not a or not b or a == b:
                continue
            key = f"{a}_{b}"
            state.relations[key] = {
                "from": a,
                "to": b,
                "type": rel.get("type", ""),
                "initial": 0,
            }
            state._pair_index[frozenset((a, b))] = key

        state._load_declared(outline)

        # 没有任何声明（无 LLM 大纲）→ 退化为宽松模式：允许自动登记 flag
        state.strict = bool(state.flags or state.stats)
        return state

    def _load_declared(self, outline: Optional[Dict]) -> None:
        if not isinstance(outline, dict):
            return
        block = outline.get("state_vars")
        if not isinstance(block, dict):
            return

        for item in block.get("flags", []) or []:
            if not isinstance(item, dict):
                continue
            name = _slug(item.get("name", ""))
            if not FLAG_RE.match(name):
                self.warnings.append(f"丢弃非法 flag 声明: {item.get('name')!r}")
                continue
            self.flags[name] = str(item.get("description", ""))[:80]

        for item in block.get("stats", []) or []:
            if not isinstance(item, dict):
                continue
            name = _slug(item.get("name", ""))
            if not STAT_RE.match(name):
                self.warnings.append(f"丢弃非法 stat 声明: {item.get('name')!r}")
                continue
            try:
                initial = int(item.get("initial", 0))
            except (TypeError, ValueError):
                initial = 0
            self.stats[name] = {
                "label": str(item.get("label", name))[:12],
                "description": str(item.get("description", ""))[:80],
                "initial": initial,
                "min": _int_or(item.get("min"), -5),
                "max": _int_or(item.get("max"), 5),
            }

    # ── 声明 ──────────────────────────────────────────────────

    def declare_flag(self, name: str, description: str = "") -> Optional[str]:
        slug = _slug(name)
        if not FLAG_RE.match(slug):
            self.warnings.append(f"非法 flag 名，已丢弃: {name!r}")
            return None
        self.flags.setdefault(slug, description)
        return slug

    # ── 归一 ──────────────────────────────────────────────────

    def normalize_flag(self, name: str, context: str = "") -> Optional[str]:
        slug = _slug(name)
        if not FLAG_RE.match(slug):
            self.warnings.append(f"[{context}] 非法 flag 名，已丢弃: {name!r}")
            return None
        if slug in self.flags:
            return slug
        if self.strict:
            self.warnings.append(f"[{context}] 未声明的 flag，已丢弃: {slug}")
            return None
        self.flags[slug] = ""
        return slug

    def normalize_relation(self, key: str, context: str = "") -> Optional[str]:
        if not isinstance(key, str) or "_" not in key:
            self.warnings.append(f"[{context}] 非法关系 key，已丢弃: {key!r}")
            return None
        if key in self.relations:
            return key

        # 尝试拆分端点（角色名本身可能含下划线，优先匹配已知角色）
        pair = self._split_pair(key)
        if not pair:
            self.warnings.append(f"[{context}] 无法解析关系 key，已丢弃: {key!r}")
            return None
        a, b = pair
        if a.lower() in ABSTRACT_ENDPOINTS or b.lower() in ABSTRACT_ENDPOINTS:
            self.warnings.append(f"[{context}] 关系端点是抽象概念，已丢弃: {key!r}")
            return None
        if self._char_names and (a not in self._char_names or b not in self._char_names):
            self.warnings.append(f"[{context}] 关系端点不是已知角色，已丢弃: {key!r}")
            return None

        canonical = self._pair_index.get(frozenset((a, b)))
        if canonical:
            if canonical != key:
                self.warnings.append(f"[{context}] 关系 key 方向已归一: {key} -> {canonical}")
            return canonical

        # 两个端点都是已知角色，但关系未在分析中出现：登记为新关系（保留数据）
        new_key = f"{a}_{b}"
        self.relations[new_key] = {"from": a, "to": b, "type": "", "initial": 0}
        self._pair_index[frozenset((a, b))] = new_key
        self.warnings.append(f"[{context}] 关系未在分析中出现，已自动登记: {new_key}")
        return new_key

    def _split_pair(self, key: str) -> Optional[Tuple[str, str]]:
        if self._char_names:
            for a in self._char_names:
                prefix = a + "_"
                if key.startswith(prefix):
                    b = key[len(prefix):]
                    if b:
                        return a, b
        parts = key.split("_", 1)
        if len(parts) == 2 and parts[0] and parts[1]:
            return parts[0], parts[1]
        return None

    # ── 校验 ──────────────────────────────────────────────────

    def clean_consequences(self, consequences: Any, context: str = "") -> Dict[str, Any]:
        """校验并归一选择后果。返回 {flags, stats, relationship_changes}。"""
        out: Dict[str, Any] = {"flags": {}, "stats": {}, "relationship_changes": {}}
        if not isinstance(consequences, dict):
            return out

        for name, value in (consequences.get("flags") or {}).items():
            slug = self.normalize_flag(name, context)
            if slug:
                out["flags"][slug] = bool(value)

        for name, delta in (consequences.get("stats") or {}).items():
            slug = _slug(name)
            if slug in self.stats:
                d = _int_or(delta, 0)
                if d:
                    out["stats"][slug] = out["stats"].get(slug, 0) + d
            else:
                self.warnings.append(f"[{context}] 未声明的 stat，已丢弃: {name!r}")

        for key, delta in (consequences.get("relationship_changes") or {}).items():
            canonical = self.normalize_relation(key, context)
            d = _int_or(delta, 0)
            if canonical and d:
                out["relationship_changes"][canonical] = out["relationship_changes"].get(canonical, 0) + d

        return out

    def clean_condition(self, cond: Any, context: str = "") -> Optional[Dict[str, Any]]:
        """校验条件表达式；非法或引用未声明变量时返回 None。"""
        if not isinstance(cond, dict):
            return None
        ctype = cond.get("type")

        if ctype in ("and", "or"):
            children = []
            for child in cond.get("conditions", []) or []:
                cleaned = self.clean_condition(child, context)
                if cleaned:
                    children.append(cleaned)
            if not children:
                return None
            return {"type": ctype, "conditions": children}

        if ctype not in SUPPORTED_CONDITION_TYPES:
            self.warnings.append(f"[{context}] 不支持的条件类型，已丢弃: {ctype!r}")
            return None

        if ctype == "flag":
            key = self.normalize_flag(cond.get("key", ""), context)
            if not key:
                return None
            return {"type": "flag", "key": key, "value": bool(cond.get("value", True))}

        if ctype == "flag_count":
            prefix = _slug(cond.get("prefix", ""))
            if not prefix:
                return None
            if self.strict and not any(f.startswith(prefix) for f in self.flags):
                self.warnings.append(f"[{context}] flag_count 前缀无对应声明: {prefix}")
                return None
            return {"type": "flag_count", "prefix": prefix, "min": _int_or(cond.get("min"), 1)}

        if ctype in ("stat", "relation"):
            key = cond.get("key", "")
            if ctype == "stat":
                key = _slug(key)
                if key not in self.stats:
                    self.warnings.append(f"[{context}] 条件引用未声明 stat: {key!r}")
                    return None
            else:
                key = self.normalize_relation(key, context)
                if not key:
                    return None
            op = cond.get("op", ">=")
            if op not in SUPPORTED_OPS:
                op = ">="
            return {"type": ctype, "key": key, "op": op, "value": _int_or(cond.get("value"), 0)}

        if ctype == "hint_count":
            hint = cond.get("hint", "good")
            if hint not in ("good", "bad", "normal"):
                hint = "good"
            return {"type": "hint_count", "hint": hint, "min": _int_or(cond.get("min"), 1)}

        if ctype == "min_chapters":
            return {"type": "min_chapters", "value": _int_or(cond.get("value"), 0)}

        return None

    # ── 导出 ──────────────────────────────────────────────────

    def to_json(self) -> Dict[str, Any]:
        return {
            "flags": [{"name": k, "description": v} for k, v in self.flags.items()],
            "stats": [dict(name=k, **v) for k, v in self.stats.items()],
            "relations": [dict(key=k, **v) for k, v in self.relations.items()],
        }

    def prompt_block(self) -> str:
        """给 LLM 的"可用状态变量清单"。"""
        if not self.flags and not self.stats and not self.relations:
            return "（无）"

        lines: List[str] = []
        if self.flags:
            lines.append("flags（布尔标志，只能用这些名字）:")
            for name, desc in self.flags.items():
                lines.append(f"  - {name}: {desc or '（无描述）'}")
        if self.stats:
            lines.append("stats（数值，只能用这些名字）:")
            for name, meta in self.stats.items():
                lines.append(
                    f"  - {name}（{meta['label']}，初值 {meta['initial']}，"
                    f"范围 {meta['min']}..{meta['max']}）: {meta['description'] or '（无描述）'}"
                )
        if self.relations:
            lines.append("relations（关系 key，只能用这些 key）:")
            for key, meta in self.relations.items():
                lines.append(f"  - {key}（{meta['from']} → {meta['to']}，{meta.get('type', '')}）")
        return "\n".join(lines)

    def all_flag_names(self) -> List[str]:
        return sorted(self.flags)


def _int_or(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def merge_state_changes(target: Dict[str, Any], consequences: Dict[str, Any]) -> None:
    """把一份后果并入"已引入状态"集合（用于 game_state 累积）。"""
    for key, value in (consequences.get("flags") or {}).items():
        target.setdefault("flags", {})[key] = value
    for key, delta in (consequences.get("stats") or {}).items():
        stats = target.setdefault("stats", {})
        stats[key] = stats.get(key, 0) + delta
    for key, delta in (consequences.get("relationship_changes") or {}).items():
        rels = target.setdefault("relationship_changes", {})
        rels[key] = rels.get(key, 0) + delta


def format_game_state(state: Dict[str, Any], pending_payoffs: Iterable[Dict[str, Any]]) -> str:
    """把累积状态格式化成提示词片段。"""
    parts: List[str] = []
    flags = state.get("flags") or {}
    if flags:
        parts.append("已引入的 flags（可能被玩家触发）: " + ", ".join(sorted(flags)))
    stats = state.get("stats") or {}
    if stats:
        parts.append("已引入的 stats 变化: " + ", ".join(f"{k}{v:+d}" for k, v in sorted(stats.items())))
    rels = state.get("relationship_changes") or {}
    if rels:
        parts.append("已引入的关系变化: " + ", ".join(f"{k}{v:+d}" for k, v in sorted(rels.items())))

    payoffs = list(pending_payoffs)
    if payoffs:
        parts.append("待回响的早期选择（如果本章节适合回应，请规划/写入 conditional_lines）:")
        for p in payoffs:
            parts.append(f"  - [{p.get('chapter', '')}] 选择「{p.get('choice', '')}」→ {p.get('payoff', '')}")

    return "\n".join(parts) if parts else "无（刚开始游戏）"


# ── 条件求值（与运行时语义一致，供 QA / 试玩使用）────────────────

def evaluate_condition(cond: Optional[Dict[str, Any]], ctx: Dict[str, Any]) -> bool:
    """在给定上下文里求值条件表达式。

    ctx = {"flags": {...}, "stats": {...}, "relations": {...},
           "hints": [...], "chapters": int}
    与生成的 GDScript / JS 运行时保持同一套语义。
    """
    if not isinstance(cond, dict):
        return False
    ctype = cond.get("type", "")

    if ctype == "and":
        return all(evaluate_condition(c, ctx) for c in cond.get("conditions", []) or [])
    if ctype == "or":
        return any(evaluate_condition(c, ctx) for c in cond.get("conditions", []) or [])

    flags = ctx.get("flags") or {}
    stats = ctx.get("stats") or {}
    relations = ctx.get("relations") or {}
    hints = ctx.get("hints") or []
    chapters = int(ctx.get("chapters") or 0)

    if ctype == "flag":
        return bool(flags.get(cond.get("key", ""), False)) == bool(cond.get("value", True))
    if ctype == "flag_count":
        prefix = cond.get("prefix", "")
        n = sum(1 for k, v in flags.items() if k.startswith(prefix) and v)
        return n >= int(cond.get("min", 1))
    if ctype == "stat":
        return _cmp(int(stats.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
    if ctype == "relation":
        return _cmp(int(relations.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
    if ctype == "hint_count":
        hint = cond.get("hint", "good")
        return sum(1 for h in hints if h == hint) >= int(cond.get("min", 1))
    if ctype == "min_chapters":
        return chapters >= int(cond.get("value", 0))
    return False


def _cmp(left: int, op: str, right: int) -> bool:
    return {
        ">=": left >= right,
        "<=": left <= right,
        ">": left > right,
        "<": left < right,
        "==": left == right,
        "!=": left != right,
    }.get(op, left >= right)


def apply_consequences(consequences: Dict[str, Any], ctx: Dict[str, Any],
                        state: Optional[StoryState] = None) -> None:
    """把一份后果应用到上下文（含 stat 的 min/max 夹取）。"""
    for key, value in (consequences.get("flags") or {}).items():
        ctx.setdefault("flags", {})[key] = bool(value)
    for key, delta in (consequences.get("stats") or {}).items():
        stats = ctx.setdefault("stats", {})
        value = int(stats.get(key, 0)) + int(delta)
        if state is not None and key in state.stats:
            meta = state.stats[key]
            value = max(value, int(meta.get("min", value)))
            value = min(value, int(meta.get("max", value)))
        stats[key] = value
    for key, delta in (consequences.get("relationship_changes") or {}).items():
        rels = ctx.setdefault("relations", {})
        rels[key] = int(rels.get(key, 0)) + int(delta)


def pick_ending(endings: Dict[str, Any], ctx: Dict[str, Any]) -> str:
    """按 priority 从高到低求值，返回命中的结局 id（镜像运行时逻辑）。"""
    ordered = sorted(endings.values(), key=lambda e: int(e.get("priority", 0)), reverse=True)
    fallback = "normal"
    for ending in ordered:
        if ending.get("default", False):
            fallback = ending.get("id", "normal")
        trigger = ending.get("trigger")
        if trigger and evaluate_condition(trigger, ctx):
            return ending.get("id", "")
    return fallback
