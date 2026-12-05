#!/usr/bin/env python3
"""
媒体骨架 - 语义键 → 稳定 id

全仓库**唯一**的 id 实现处：运行时不再重复实现（运行时只读 media_bind.json）。
规则：
- NFKC 归一 → 空白与不安全字符折叠为 `_` → 合并下划线 → 去首尾 `_`/`-` → ASCII 小写
- 中文默认保留（已实测 Godot 4.7.2 可正常 import/load 中文文件名）
- ascii_only=True 时非 ASCII 部分替换为 md5 短哈希
- 超长截断并追加哈希后缀；空串回退 `id_<hash>`
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Dict, Iterable, Optional

_UNSAFE = re.compile(r"[^\w\-]+", re.UNICODE)
_ASCII_UNSAFE = re.compile(r"[^0-9A-Za-z]+")
_UNDERSCORES = re.compile(r"_+")


def _short_hash(text: str, size: int = 8) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:size]


def safe_id(
    name: object,
    *,
    ascii_only: bool = False,
    max_len: int = 48,
    prefix: str = "",
) -> str:
    """把任意语义名（地点/角色/结局/mood）转成稳定且可作文件名的 id"""
    raw = unicodedata.normalize("NFKC", str(name or "")).strip()

    if ascii_only:
        ascii_part = _ASCII_UNSAFE.sub("_", raw).strip("_").lower()
        digest = _short_hash(raw)
        core = f"{ascii_part}_{digest}" if ascii_part else f"id_{digest}"
    else:
        core = _UNSAFE.sub("_", raw)
        core = _UNDERSCORES.sub("_", core).strip("_-").lower()
        if not core:
            core = f"id_{_short_hash(raw)}"

    if len(core) > max_len:
        core = core[: max_len - 7].rstrip("_-") + "_" + _short_hash(raw, 6)

    return f"{prefix}{core}" if prefix else core


def build_id_map(names: Iterable[object], **kwargs) -> Dict[str, str]:
    """批量生成 id 并处理冲突（同名不同写法 / 归一后撞车 → 追加 _2、_3）"""
    used: Dict[str, int] = {}
    mapping: Dict[str, str] = {}
    for name in names:
        key = str(name)
        if key in mapping:
            continue
        base = safe_id(key, **kwargs)
        count = used.get(base, 0) + 1
        used[base] = count
        mapping[key] = base if count == 1 else f"{base}_{count}"
    return mapping


def resolve_id(mapping: Dict[str, str], name: object, **kwargs) -> str:
    """从已有映射取 id；缺失时即时计算（不写回映射，避免顺序依赖）"""
    key = str(name)
    if key in mapping:
        return mapping[key]
    return safe_id(key, **kwargs)


def external_safe_id(module) -> Optional[object]:
    """若外部已实现 assets.safe_id，则复用它（存在即复用）"""
    fn = getattr(module, "safe_id", None)
    return fn if callable(fn) else None
