#!/usr/bin/env python3
"""
设计中间层（design.json）

解决问题：分析结果只描述「文本里有什么」，不描述「玩家能做什么」，于是选项只能
是通用的「直面/回避」（docs/IMPROVEMENTS.md §3.1、§4.3）。

本模块从 analysis（+ 可选 outline）推导出可玩性要素：
  protagonist / pov / agency   谁在玩、能改变什么
  verbs                        玩家动词集（决定选项空间，而不只是语气）
  resources                    可数值化的筹码（对应 stats）
  secrets                      信息差（决定线索/解锁机制）
  pivots                       原文中的可改变点
  mechanisms                   这套文本能支撑的机制组合

纯启发式（关键词 + 结构特征），不依赖 LLM，保证无 LLM 时也有可用的设计层。

用法：
    python -m pi_mode.design analysis.json -o design.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent.parent))


# ── 动词库：关键词 → 动词（gain / cost 让选择有代价而非善恶）──────
VERB_LIBRARY: Dict[str, Dict[str, Any]] = {
    "argue": {
        "label": "辩白",
        "keywords": ["辩", "说法", "清白", "体面", "争", "道理", "分明"],
        "gain": "争回一点脸面",
        "cost": "把对方得罪到底",
        "tags": ["voice"],
    },
    "endure": {
        "label": "隐忍",
        "keywords": ["忍", "沉默", "低头", "顺从", "规矩", "不敢"],
        "gain": "把眼前的场面维持住",
        "cost": "亏下自己那一份",
        "tags": ["silence"],
    },
    "bargain": {
        "label": "讨价",
        "keywords": ["钱", "赊", "账", "价", "交易", "生意", "银"],
        "gain": "省下一点现钱",
        "cost": "欠下新的人情",
        "tags": ["resource"],
    },
    "beg": {
        "label": "求人",
        "keywords": ["求", "帮", "托", "借", "请"],
        "gain": "换来一次机会",
        "cost": "把短处交到别人手里",
        "tags": ["relationship"],
    },
    "reveal": {
        "label": "说破",
        "keywords": ["揭", "真相", "说破", "隐瞒", "骗", "偷偷"],
        "gain": "把话挑明",
        "cost": "再没有转圜余地",
        "tags": ["clue"],
    },
    "leave": {
        "label": "走开",
        "keywords": ["走", "离", "逃", "散", "消失"],
        "gain": "把这一场躲过去",
        "cost": "欠下的东西还在原地",
        "tags": ["exit"],
    },
    "probe": {
        "label": "打听",
        "keywords": ["问", "打听", "察", "看", "探", "听说"],
        "gain": "知道一点内情",
        "cost": "让人看出你在意",
        "tags": ["clue"],
    },
    "cover": {
        "label": "遮掩",
        "keywords": ["面子", "装作", "掩饰", "体统", "身份"],
        "gain": "暂时保住体面",
        "cost": "事情本身没有解决",
        "tags": ["face"],
    },
}

DEFAULT_VERBS = ["endure", "argue", "leave"]

# ── 资源：关键词 → stat 建议 ──────────────────────────────────
RESOURCE_LIBRARY: Dict[str, Dict[str, Any]] = {
    "face": {"label": "体面", "keywords": ["体面", "面子", "脸", "身份", "尊"], "initial": 0, "min": -3, "max": 3},
    "money": {"label": "钱", "keywords": ["钱", "银", "账", "赊", "价"], "initial": 0, "min": -5, "max": 5},
    "health": {"label": "身体", "keywords": ["病", "伤", "腿", "咳", "累"], "initial": 0, "min": -3, "max": 3},
    "trust": {"label": "信任", "keywords": ["信任", "信", "交情", "托付"], "initial": 0, "min": -3, "max": 3},
    "hope": {"label": "心气", "keywords": ["希望", "心气", "盼", "念想"], "initial": 0, "min": -3, "max": 3},
}


def _all_text(analysis: Dict) -> str:
    parts: List[str] = []
    world = analysis.get("world", {}) or {}
    for key in ("name", "era", "location", "rules", "description"):
        parts.append(str(world.get(key, "")))
    parts.append(str(analysis.get("atmosphere", "")))
    parts.extend(str(t) for t in (analysis.get("themes") or []))
    for conf in analysis.get("conflicts", []) or []:
        parts.append(str(conf.get("type", "")) + str(conf.get("description", "")))
    for ev in analysis.get("events", []) or []:
        parts.append(str(ev.get("title", "")) + str(ev.get("description", "")))
    for ch in analysis.get("characters", []) or []:
        parts.append(str(ch.get("role", "")) + str(ch.get("goal", "")))
        parts.extend(str(t) for t in (ch.get("traits") or []))
    return " ".join(parts)


ASSERTIVE_TAGS = {"voice", "reveal", "clue"}
YIELDING_TAGS = {"silence", "cover", "exit"}


def _tone(verb_meta: Dict[str, Any]) -> str:
    tags = set(verb_meta.get("tags") or [])
    if tags & ASSERTIVE_TAGS:
        return "assertive"
    if tags & YIELDING_TAGS:
        return "yielding"
    return "neutral"


def detect_verbs(analysis: Dict, limit: int = 4) -> List[Dict[str, Any]]:
    text = _all_text(analysis)
    scored: List[Tuple[int, str]] = []
    for key, meta in VERB_LIBRARY.items():
        hits = sum(text.count(kw) for kw in meta["keywords"])
        scored.append((hits, key))
    scored.sort(reverse=True)
    picked = [key for hits, key in scored if hits > 0][:limit] or list(DEFAULT_VERBS)

    # 保证"主动 / 退让"两类动词都在：只有主动动词的故事无法做出有意义的取舍
    tones = {_tone(VERB_LIBRARY[k]) for k in picked}
    if "assertive" not in tones:
        best = next((k for hits, k in scored if _tone(VERB_LIBRARY[k]) == "assertive"), "argue")
        picked = [best] + picked[:limit - 1]
    if "yielding" not in tones:
        best = next((k for hits, k in scored if _tone(VERB_LIBRARY[k]) == "yielding"), "endure")
        picked = picked[:limit - 1] + [best]

    verbs = []
    for key in dict.fromkeys(picked):
        meta = VERB_LIBRARY[key]
        verbs.append({
            "id": key,
            "label": meta["label"],
            "tone": _tone(meta),
            "gain": meta["gain"],
            "cost": meta["cost"],
            "tags": meta["tags"],
        })
    return verbs


def detect_resources(analysis: Dict, outline: Optional[Dict] = None) -> List[Dict[str, Any]]:
    resources: Dict[str, Dict[str, Any]] = {}

    # 1) 大纲已声明的 stats 优先
    state_vars = (outline or {}).get("state_vars") or {}
    for item in state_vars.get("stats", []) or []:
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        resources[name] = {
            "name": name,
            "label": str(item.get("label", name))[:8],
            "description": str(item.get("description", ""))[:60],
            "initial": int(item.get("initial", 0) or 0),
            "min": int(item.get("min", -5) or -5),
            "max": int(item.get("max", 5) or 5),
            "source": "outline",
        }

    # 2) 文本关键词补充（最多 2 个，避免把状态搞复杂）
    if len(resources) < 2:
        text = _all_text(analysis)
        scored = sorted(
            ((sum(text.count(kw) for kw in meta["keywords"]), key)
             for key, meta in RESOURCE_LIBRARY.items()),
            reverse=True,
        )
        for hits, key in scored:
            if len(resources) >= 2:
                break
            if hits <= 0 or key in resources:
                continue
            meta = RESOURCE_LIBRARY[key]
            resources[key] = {
                "name": key,
                "label": meta["label"],
                "description": f"文本中反复出现的可量化筹码：{meta['label']}",
                "initial": meta["initial"],
                "min": meta["min"],
                "max": meta["max"],
                "source": "heuristic",
            }

    return list(resources.values())


def detect_secrets(analysis: Dict) -> List[Dict[str, Any]]:
    """信息差：谁对谁隐瞒 / 谁知道什么。启发式 + 关系类型。"""
    secrets: List[Dict[str, Any]] = []
    hidden_markers = ["隐瞒", "没告诉", "偷偷", "不敢说", "背着", "装作", "假装", "不知道", "以为"]

    for rel in analysis.get("relationships", []) or []:
        desc = str(rel.get("description", ""))
        rel_type = str(rel.get("type", ""))
        if any(m in desc for m in hidden_markers) or any(m in rel_type for m in hidden_markers):
            secrets.append({
                "id": f"secret_{len(secrets) + 1}",
                "holders": [rel.get("from", ""), rel.get("to", "")],
                "about": desc[:60],
                "reveal_via": "对话中逐步透露",
                "unlocks": "揭示后可开启与真相有关的选项",
            })

    # 事件里"未说明/众人不知"的信息
    for ev in analysis.get("events", []) or []:
        desc = str(ev.get("description", ""))
        if any(m in desc for m in hidden_markers) and len(secrets) < 4:
            secrets.append({
                "id": f"secret_{len(secrets) + 1}",
                "holders": list(ev.get("characters", []) or [])[:2],
                "about": desc[:60],
                "reveal_via": f"在「{ev.get('title', '')}」之后被点出",
                "unlocks": "解锁对当事人动机的理解",
            })

    return secrets[:4]


def detect_pivots(analysis: Dict, outline: Optional[Dict] = None) -> List[Dict[str, Any]]:
    pivots: List[Dict[str, Any]] = []
    for bp in (outline or {}).get("branch_points", []) or []:
        if isinstance(bp, dict):
            pivots.append({
                "location": str(bp.get("location", "")),
                "significance": str(bp.get("significance", "")),
                "divergence": str(bp.get("divergence", "")),
                "reversible": True,
                "source": "outline",
            })
    if not pivots:
        # 从事件里挑"后果"明显的
        for ev in analysis.get("events", []) or []:
            consequences = str(ev.get("consequences", ""))
            if consequences:
                pivots.append({
                    "location": str(ev.get("title", "")),
                    "significance": consequences[:60],
                    "divergence": "顺应这个后果 / 设法绕开它",
                    "reversible": True,
                    "source": "event",
                })
    return pivots[:6]


def detect_mechanisms(analysis: Dict, resources: List[Dict[str, Any]],
                      secrets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """这套文本能支撑哪些机制（推荐依据，而不是在类型名里挑）。"""
    events = analysis.get("events", []) or []
    characters = analysis.get("characters", []) or []
    relationships = analysis.get("relationships", []) or []
    mechs: List[Dict[str, Any]] = [
        {"id": "dialogue_choice", "reason": f"{len(characters)} 个角色、{len(events)} 个事件，对话驱动最稳"},
    ]
    if resources:
        mechs.append({"id": "resource_check", "reason": "存在可量化筹码，可用门槛/检定制造取舍"})
    if secrets:
        mechs.append({"id": "clue_collect", "reason": f"{len(secrets)} 处信息差，可做成线索簿"})
    if relationships:
        mechs.append({"id": "relationship_gate", "reason": "关系网可做信任门槛解锁支线"})
    if len(events) >= 5:
        mechs.append({"id": "time_pressure", "reason": "事件多，可加期限/日程压力"})
    return mechs


def build_design(analysis: Dict, outline: Optional[Dict] = None) -> Dict[str, Any]:
    characters = analysis.get("characters", []) or []
    outline = outline or {}

    protagonist = (outline.get("protagonist") or {}).get("name") or (
        characters[0].get("name") if characters else "主角"
    )
    pov = (outline.get("protagonist") or {}).get("pov") or "third"
    agency = (outline.get("protagonist") or {}).get("agency") or "能决定如何回应，不能改变所处的位置"

    verbs = detect_verbs(analysis)
    resources = detect_resources(analysis, outline)
    secrets = detect_secrets(analysis)
    pivots = detect_pivots(analysis, outline)
    mechanisms = detect_mechanisms(analysis, resources, secrets)

    return {
        "protagonist": {"name": protagonist, "pov": pov, "agency": agency},
        "verbs": verbs,
        "resources": resources,
        "secrets": secrets,
        "pivots": pivots,
        "mechanisms": mechanisms,
        "notes": [
            "verbs 决定选项空间：模板模式直接用 verbs 生成选择，避免千篇一律的「直面/回避」",
            "resources 对应 state.json 的 stats：有资源的文本才能做门槛/检定",
            "secrets 决定线索机制的密度（clue_collect）",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="从分析结果推导设计中间层（design.json）")
    parser.add_argument("analysis", help="analysis.json")
    parser.add_argument("-o", "--output", help="输出路径（默认 design.json）")
    args = parser.parse_args()

    data = json.loads(Path(args.analysis).read_text(encoding="utf-8"))
    analysis = data.get("analysis", data)
    design = build_design(analysis, analysis.get("outline"))

    out = Path(args.output or "design.json")
    out.write_text(json.dumps(design, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[design] 动词: {', '.join(v['label'] for v in design['verbs'])}")
    print(f"[design] 资源: {', '.join(r['label'] for r in design['resources']) or '（无）'}")
    print(f"[design] 信息差: {len(design['secrets'])} 处 · 可改变点: {len(design['pivots'])} 个")
    print(f"[design] 机制: {', '.join(m['id'] for m in design['mechanisms'])}")
    print(f"[design] 输出: {out}")


if __name__ == "__main__":
    main()
