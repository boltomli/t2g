#!/usr/bin/env python3
"""
Twine/Chapbook 故事生成器
基于分析结果生成 Twee 源文件，可用 Twine 编辑器打开或 twee-cli 编译为 HTML
"""

import json
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

# 确保项目根目录在 sys.path 中（支持直接运行）
_PROJECT_ROOT = Path(__file__).parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# 导入共享基础模块
from pi_mode.generators.base import BaseGenerator, LLMClient
from pi_mode.story_state import StoryState


class TwineGenerator(BaseGenerator):
    """Twine/Chapbook 故事生成器"""

    # 缓存子目录
    CACHE_SUBDIR = "twine"

    def __init__(self, output_dir: str = "./generated_games"):
        super().__init__(output_dir)
        self._branch_prompt: Optional[str] = None

    # ──────────────────────── 主入口 ────────────────────────
    def generate(self, analysis_file: str, output_name: Optional[str] = None,
                 use_llm: bool = True) -> str:
        analysis = self._load_analysis(analysis_file)
        game_name = output_name or self._derive_name(analysis, analysis_file)
        project_path = self.output_dir / game_name

        print(f"[Twine] 生成 Twine 故事: {game_name}")

        # 初始化 LLM
        self.llm = LLMClient()
        llm_ok = use_llm and self.llm.check_available()
        if llm_ok:
            print(f"[Twine] LLM 可用 ({self.llm.api_url})，将使用 LLM 生成分支对话")
            self._branch_prompt = self._load_prompt("twine_branches.txt")
        else:
            print(f"[Twine] LLM 不可用，使用模板生成（回退模式）")

        analysis_data = self._unwrap_analysis(analysis)

        # 构建数据
        characters = self._build_characters(analysis_data)
        story_data = self._build_story(analysis_data, characters, llm_ok)

        # 生成 Twee 文件
        project_path.mkdir(parents=True, exist_ok=True)
        twee_content = self._render_twee(story_data)
        twee_path = project_path / f"{game_name}.twee"
        twee_path.write_text(twee_content, encoding="utf-8")
        print(f"[Twine] OK Twee 文件: {twee_path}")

        # 保存元数据
        meta = {
            "generator": "Text2Game Twine Generator",
            "format": "Chapbook",
            "source_analysis": analysis_file,
            "characters": {k: {"name": v["name"], "role": v["role"]} for k, v in characters.items()},
            "passage_count": len(story_data.get("passages", [])),
            "story_title": story_data.get("title", ""),
        }
        (project_path / "metadata.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # 保存分析数据副本
        (project_path / "analysis.json").write_text(
            json.dumps(analysis_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        print(f"[Twine] OK 生成完成: {project_path}")
        print(f"[Twine] 编译方法见 README 说明")
        return str(project_path)

    # ──────────────────────── 角色构建 ────────────────────────
    def _build_characters(self, analysis: Dict) -> Dict:
        chars = analysis.get("characters", [])
        result = {}
        for i, char in enumerate(chars):
            name = char.get("name", "")
            if not name:
                continue
            result[name] = {
                "name": name,
                "role": char.get("role", ""),
                "traits": char.get("traits", []),
                "background": char.get("background", ""),
                "goal": char.get("goal", ""),
                "color": self._assign_color(i),
            }
        return result

    @staticmethod
    def _assign_color(idx: int) -> str:
        colors = ["#E8B4B8", "#B4D4E8", "#B8E8B4", "#E8D4B4",
                  "#D4B4E8", "#B4E8D4", "#E8E8B4", "#B4B4E8"]
        return colors[idx % len(colors)]

    # ──────────────────────── 故事构建 ────────────────────────
    def _build_story(self, analysis: Dict, characters: Dict, use_llm: bool) -> Dict:
        """
        将分析结果转换为 Twine 故事结构。

        story = {
            "title": str,
            "config": {...},
            "stylesheet": str,
            "javascript": str,
            "state_init": {...},   # Start 段落的状态初值（flags / stats）
            "passages": [{name, tags, source}],
        }

        分支与结局全部由**真实状态**驱动：
        - 选择的链接带 setter：[[文本->目标][set('flag', true); add('stat', 1)]]
        - 末章进入 Ending_Router，按条件分流到对应结局
        - 结局条件用 JS 表达式（运行时 new Function 求值）
        """
        world = analysis.get("world", {})
        events = analysis.get("events", [])
        conflicts = analysis.get("conflicts", [])
        relationships = analysis.get("relationships", [])
        themes = analysis.get("themes", [])
        atmosphere = analysis.get("atmosphere", "")
        outline = analysis.get("outline") or {}

        state = StoryState.from_analysis(analysis, outline)
        self.state = state

        passages: List[Dict] = []

        config = self._build_config(world)
        stylesheet = self._build_stylesheet()
        javascript = self._build_javascript(characters)

        state_init = self._build_state_init(state)

        # ── Start（序章） ──
        passages.append(self._build_start_passage(world, characters, atmosphere, state_init))

        # ── 章节段落 ──
        # flag → 产生它的选项文本；既用于回响校验，也用于兜底回响
        introduced_flags: Dict[str, str] = {}
        # 上一章刚引入的 flag（只有它们需要在本章被“读到”并给出反馈）
        prev_flags: Dict[str, str] = {}
        for i, event in enumerate(events):
            prev_event = events[i - 1] if i > 0 else None
            next_event = events[i + 1] if i < len(events) - 1 else None
            chapter = self._build_chapter_passage(
                event, i, events, world, characters,
                conflicts, relationships, themes, atmosphere,
                prev_event, next_event, use_llm, state, introduced_flags, prev_flags,
            )
            passages.append(chapter)
            prev_flags = {}
            for ch in chapter.get("_choices", []):
                for flag in ch.get("flags", []):
                    text = ch.get("text", "")
                    introduced_flags.setdefault(flag, text)
                    prev_flags[flag] = text

        # ── 结局路由 + 结局段落 ──
        passages.extend(self._build_ending_passages(analysis, characters, state, outline, len(events)))

        # ── 知识碎片段落（可选） ──
        passages.extend(self._build_knowledge_passages(analysis, characters))

        # 清理内部字段
        for p in passages:
            p.pop("_choices", None)

        return {
            "title": world.get("name", "Twine 故事"),
            "config": config,
            "stylesheet": stylesheet,
            "javascript": javascript,
            "state_init": state_init,
            "passages": passages,
        }

    @staticmethod
    def _build_state_init(state: StoryState) -> Dict[str, int]:
        """Start 段落里声明的状态初值（Chapbook 变量区）。"""
        init: Dict[str, int] = {}
        for name in state.flags:
            init[name] = 0
        for name, meta in state.stats.items():
            init[name] = int(meta.get("initial", 0))
        # 结局判定用的聚合变量
        init.setdefault("good_count", 0)
        init.setdefault("bad_count", 0)
        return init

    def _build_config(self, world: Dict) -> Dict:
        """Chapbook 页面配置"""
        return {
            "page-transition": "fade",
            "page-transition-duration": "400",
            "dark-theme": "false",
            "font-family": "'Noto Serif SC', 'Source Han Serif SC', serif",
            "font-size": "18",
            "line-height": "1.8",
            "width": "720",
        }

    def _build_stylesheet(self) -> str:
        css_path = Path(__file__).parent / "_twine_style.css"
        if css_path.exists():
            return css_path.read_text(encoding="utf-8")
        return "/* Text2Game Twine Story Styles */\nbody { background: #1a1a2e; color: #e0e0e0; }"

    def _build_javascript(self, characters: Dict) -> str:
        char_colors = {name: data["color"] for name, data in characters.items()}
        return f"""// Text2Game Twine Story JavaScript
window.t2gCharacters = {json.dumps(char_colors, ensure_ascii=False)};
"""

    # ──────────────────────── 段落生成 ────────────────────────

    def _build_start_passage(self, world: Dict, characters: Dict,
                              atmosphere: str, state_init: Dict[str, int]) -> Dict:
        """生成 :: Start 段落（含状态变量初始声明）"""
        lines: List[str] = []
        lines.append("config:")
        lines.append("  page-transition: fade")
        lines.append("story.initialPassage: 'Start'")
        for name, value in state_init.items():
            lines.append(f"{name}: {value}")
        lines.append("--")
        lines.append("")

        if atmosphere:
            lines.append(f"*{atmosphere}*")
            lines.append("")

        era = world.get("era", "")
        location = world.get("location", "")
        rules = world.get("rules", "")
        desc = world.get("description", "")

        if era or location:
            lines.append("**【设定】**")
            if era:
                lines.append(f"- 时代：{era}")
            if location:
                lines.append(f"- 地点：{location}")
            lines.append("")

        if rules:
            lines.append(f"> {rules}")
            lines.append("")

        if desc:
            lines.append(desc)
            lines.append("")

        char_list = list(characters.values())
        if char_list:
            lines.append("**【人物】**")
            for char in char_list[:6]:
                name = char["name"]
                role = char["role"]
                traits = "、".join(char["traits"][:3]) if char["traits"] else ""
                desc_line = f"- **{name}**"
                if role:
                    desc_line += f" — {role}"
                if traits:
                    desc_line += f"（{traits}）"
                lines.append(desc_line)
            lines.append("")

        lines.append("---")
        lines.append("")
        lines.append("*故事，从这里开始……*")
        lines.append("")
        first_chapter = "Chapter_01"
        lines.append(f"[[开始->{first_chapter}]]")

        return {"name": "Start", "tags": [], "source": "\n".join(lines)}

    def _build_chapter_passage(self, event: Dict, event_idx: int,
                                all_events: List[Dict], world: Dict,
                                characters: Dict, conflicts: List[Dict],
                                relationships: List[Dict], themes: List[str],
                                atmosphere: str,
                                prev_event: Optional[Dict],
                                next_event: Optional[Dict],
                                use_llm: bool,
                                state: StoryState,
                                introduced_flags: Dict[str, str],
                                prev_flags: Dict[str, str]) -> Dict:
        """生成章节段落"""
        order = event.get("order", event_idx + 1)

        llm_result = None
        if use_llm and self.llm and self.llm.check_available() and self._branch_prompt:
            llm_result = self._generate_branches_with_llm(
                event, event_idx, all_events, world, characters,
                conflicts, relationships, prev_event, next_event,
                introduced_flags, prev_flags,
            )

        if llm_result:
            return self._build_chapter_from_llm(
                llm_result, order, event_idx, all_events, state, characters,
            )
        return self._build_chapter_from_template(
            event, event_idx, all_events, world, characters,
            conflicts, relationships, themes, atmosphere, state, prev_flags,
        )

    # 章节 → 下一段的跳转目标
    def _next_passage(self, order: int, all_events: List[Dict]) -> str:
        for event in all_events:
            if event.get("order", 0) == order + 1:
                return f"Chapter_{order + 1:02d}"
        return "Ending_Router"

    def _setter_for(self, choice: Dict) -> str:
        """把选择的后果翻译成运行时可执行的 setter 表达式。"""
        parts: List[str] = []
        hint = choice.get("ending_bias") or choice.get("ending_hint") or "none"
        if hint == "good":
            parts.append("add('good_count', 1)")
        elif hint == "bad":
            parts.append("add('bad_count', 1)")

        flag = choice.get("flag")
        if flag:
            parts.append(f"set('{flag}', true)")

        for name, delta in (choice.get("stats") or {}).items():
            parts.append(f"add('{name}', {int(delta)})")

        return "; ".join(parts)

    def _choice_link(self, label: str, target: str, setter: str) -> str:
        if not setter:
            return f"[[{label}->{target}]]"
        return f"[[{label}->{target}][{setter}]]"

    def _build_chapter_from_llm(self, llm_result: Dict, order: int, event_idx: int,
                                all_events: List[Dict], state: StoryState,
                                characters: Dict) -> Dict:
        """使用 LLM 结果构建章节"""
        lines: List[str] = []
        target = self._next_passage(order, all_events)

        title = llm_result.get("title", f"第{order}章")
        lines.append(f"## {title}")
        lines.append("")

        narrative = llm_result.get("narrative", "")
        if narrative:
            lines.append(narrative)
            lines.append("")

        # 条件回响：回应之前章节的选择
        for echo in llm_result.get("echoes", []):
            flag = echo.get("flag", "")
            text = echo.get("text", "")
            if not flag or not text:
                continue
            lines.append(f"[if {flag} == 1]")
            lines.append(text)
            lines.append("[/if]")
            lines.append("")

        choices = llm_result.get("choices", [])
        lines.append("---")
        lines.append("")
        if choices:
            for choice in choices:
                label = choice.get("text", "继续")
                hint = choice.get("hint", "")
                if hint:
                    label = f"{label}"
                setter = self._setter_for(choice)
                lines.append(f"> {self._choice_link(label, target, setter)}")
                if hint:
                    lines.append(f"*{hint}*")
                    lines.append("")
        else:
            lines.append(f"[[继续->{target}]]")

        choice_meta = [{"flags": [c["flag"]] if c.get("flag") else [],
                        "text": c.get("text", "")} for c in choices]

        return {
            "name": f"Chapter_{order:02d}",
            "tags": ["chapter", "llm"],
            "source": "\n".join(lines),
            "_choices": choice_meta,
        }

    @staticmethod
    def _fallback_echo_text(label: str) -> str:
        """LLM 没给出回响时的兜底文本：保证上一章的选项在本章仍被读到。"""
        label = (label or "").strip()
        if not label:
            return "上一回的选择，仍在这里留着痕迹。"
        return f"上一回你“{label}”，这件事并未就此过去。"

    @staticmethod
    def _echo_lines(echoes: List[Dict]) -> List[str]:
        """把回响渲染成 [if flag == 1] 块（运行时只读已置真的 flag）。"""
        lines: List[str] = []
        for echo in echoes:
            lines.append(f"[if {echo['flag']} == 1]")
            lines.append(echo["text"])
            lines.append("[/if]")
            lines.append("")
        return lines

    def _build_chapter_from_template(self, event: Dict, event_idx: int,
                                     all_events: List[Dict], world: Dict,
                                     characters: Dict, conflicts: List[Dict],
                                     relationships: List[Dict], themes: List[str],
                                     atmosphere: str, state: StoryState,
                                     prev_flags: Dict[str, str]) -> Dict:
        """使用模板构建章节（回退模式）：只有旁白 + 选择，不伪造台词。"""
        order = event.get("order", event_idx + 1)
        title = event.get("title", f"第{order}章")
        desc = event.get("description", "")
        event_chars = event.get("characters", [])
        consequences = event.get("consequences", "")
        target = self._next_passage(order, all_events)

        lines: List[str] = []
        lines.append(f"## {title}")
        lines.append("")

        for para in self._split_into_paragraphs(desc):
            lines.append(para)
            lines.append("")

        if event_chars:
            lines.append(f"*在场：{'、'.join(event_chars[:4])}*")
            lines.append("")

        if consequences:
            lines.append(f"*{consequences}*")
            lines.append("")

        # 无 LLM 时也要让上一章的选择被读到（否则 flag 只写不读）
        if prev_flags:
            lines.extend(self._echo_lines([
                {"flag": flag, "text": self._fallback_echo_text(label)}
                for flag, label in prev_flags.items()
            ]))

        choices = self._generate_choices(event, event_idx, all_events,
                                         conflicts, relationships, characters, state)
        lines.append("---")
        lines.append("")
        for choice in choices:
            setter = self._setter_for(choice)
            lines.append(f"> {self._choice_link(choice['text'], target, setter)}")
            if choice.get("hint"):
                lines.append(f"*{choice['hint']}*")
                lines.append("")

        return {
            "name": f"Chapter_{order:02d}",
            "tags": ["chapter"],
            "source": "\n".join(lines),
            "_choices": [{"flags": [c["flag"]] if c.get("flag") else [],
                          "text": c.get("text", "")} for c in choices],
        }

    def _generate_branches_with_llm(self, event: Dict, event_idx: int,
                                     all_events: List[Dict], world: Dict,
                                     characters: Dict, conflicts: List[Dict],
                                     relationships: List[Dict],
                                     prev_event: Optional[Dict],
                                     next_event: Optional[Dict],
                                     introduced_flags: Dict[str, str],
                                     prev_flags: Dict[str, str]) -> Optional[Dict]:
        """调用 LLM 为单个事件生成分支选择与条件回响。"""
        if not self.llm or not self.llm.check_available() or not self._branch_prompt:
            return None

        event_chars = event.get("characters", [])
        order = event.get("order", event_idx + 1)
        chars_text, conflicts_text, rels_text = self._build_context_summary(
            event_chars, characters, conflicts, relationships
        )

        prev_text = (f"标题：{prev_event.get('title', '')}，描述：{prev_event.get('description', '')[:100]}"
                     if prev_event else "无（这是第一个事件）")
        next_text = (f"标题：{next_event.get('title', '')}，描述：{next_event.get('description', '')[:100]}"
                     if next_event else "无（这是最后一个事件）")
        flags_text = ", ".join(introduced_flags) if introduced_flags else "无（首章）"

        cache_data = {"event": event, "prev_event": prev_event, "next_event": next_event,
                      "flags": introduced_flags, "prev_flags": sorted(prev_flags)}
        cache_key = self.cache.get_cache_key(cache_data, prefix=f"twine_branch_v4_{event_idx}")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        prompt = self._branch_prompt.format(
            event=json.dumps(event, ensure_ascii=False, indent=2),
            characters_info=chars_text,
            conflicts=conflicts_text,
            relationships=rels_text,
            prev_event=prev_text,
            next_event=next_text,
            available_flags=flags_text,
        )

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"请为事件「{event.get('title', '')}」生成互动故事的分支选择。"},
        ]

        print(f"  [LLM] 生成分支: {event.get('title', f'event_{event_idx}')}")

        max_retries = self.llm.max_retries if self.llm else 3
        for attempt in range(max_retries):
            if attempt > 0:
                time.sleep(2 * attempt)
            try:
                response = self.llm.chat_completion(messages)
            except Exception as e:
                print(f"  [LLM] 请求异常: {e}")
                continue
            if not response or not response.get("choices"):
                continue

            parsed = self._parse_llm_json(response["choices"][0]["message"]["content"])
            if not isinstance(parsed, dict):
                continue

            choices = parsed.get("choices", [])
            if not isinstance(choices, list) or len(choices) < 2:
                continue

            # flag 按章加前缀：否则每章都叫 choice_a_flag，
            # 前一章置 true 后会在后续章节的 [if] 回响里"粘住"（旧选择反复触发）
            tag = f"ch{order:02d}"
            valid_choices = []
            for i, ch in enumerate(choices):
                if not isinstance(ch, dict) or not ch.get("text"):
                    continue
                cid = str(ch.get("id") or f"ch{event_idx}_{i}")
                flag = cid if not ch.get("flag") else str(ch["flag"])
                # flag 名必须是合法 JS 标识符（会被直接写进 setter）
                flag = re.sub(r"[^a-zA-Z0-9_]", "_", flag)
                if not re.match(r"^[a-zA-Z_]", flag):
                    flag = "f_" + flag
                if not flag.startswith(f"{tag}_"):
                    flag = f"{tag}_{flag}"
                valid_choices.append({
                    "id": cid,
                    "text": str(ch["text"])[:16],
                    "hint": str(ch.get("hint", ""))[:30],
                    "flag": flag[:40],
                    "ending_bias": ch.get("ending_bias", "none"),
                    "stats": {},
                })

            if len(valid_choices) < 2:
                continue

            echoes = []
            echoed_flags = set()
            for echo in parsed.get("echoes", []) or []:
                if not isinstance(echo, dict):
                    continue
                flag = re.sub(r"[^a-zA-Z0-9_]", "_", str(echo.get("flag", "")))
                if flag not in introduced_flags or flag in echoed_flags:
                    continue
                text = str(echo.get("text", "")).strip()
                if text:
                    echoes.append({"flag": flag, "text": text})
                    echoed_flags.add(flag)

            # 兜底：上一章每个选项的 flag 都必须在本章被读到，
            # 否则该选择只写不读（选了等于没选）
            missing = [f for f in prev_flags if f not in echoed_flags]
            for flag in missing:
                echoes.append({"flag": flag,
                               "text": self._fallback_echo_text(prev_flags.get(flag, ""))})

            result = {
                "title": str(parsed.get("title", "") or event.get("title", "")),
                "narrative": str(parsed.get("narrative", "")),
                "choices": valid_choices,
                "echoes": echoes,
            }
            print(f"  [LLM] OK 生成了 {len(valid_choices)} 个选择, {len(echoes)} 条回响"
                  + (f"（含 {len(missing)} 条兜底）" if missing else ""))
            self.cache.save_to_cache(cache_key, result, preview=event.get("title", ""))
            return result

        print(f"  [LLM] {max_retries}次尝试均失败，回退到模板模式")
        return None

    def _generate_choices(self, event: Dict, event_idx: int,
                           all_events: List[Dict], conflicts: List[Dict],
                           relationships: List[Dict], characters: Dict,
                           state: StoryState) -> List[Dict]:
        """模板模式选择：基于真实冲突与真实关系，代价不同而非善恶。"""
        choices: List[Dict] = []
        event_chars = [c for c in event.get("characters", []) if c]
        order = event.get("order", event_idx + 1)
        tag = f"ch{order:02d}"

        for conflict in conflicts:
            desc = conflict.get("description", "")
            ctype = conflict.get("type", "困境")
            if not event_chars or any(c in desc for c in event_chars):
                choices.append({
                    "text": f"直面「{ctype}」",
                    "hint": "承担后果，也不退让",
                    "flag": f"{tag}_faced",
                    "ending_bias": "good",
                    "stats": {},
                })
                choices.append({
                    "text": "避开锋芒",
                    "hint": "先把眼前这一关过去",
                    "flag": f"{tag}_avoided",
                    "ending_bias": "bad",
                    "stats": {},
                })
                break

        if not choices:
            for rel in relationships:
                a, b = rel.get("from", ""), rel.get("to", "")
                if not a or not b or not (a in event_chars or b in event_chars):
                    continue
                # Twine 侧只记录 flag；关系值在 VN 里有完整实现
                choices.append({
                    "text": f"向{a}靠拢",
                    "hint": str(rel.get("description", ""))[:30] or "把话说开",
                    "flag": f"{tag}_lean",
                    "ending_bias": "none",
                    "stats": {},
                })
                choices.append({
                    "text": f"与{a}保持距离",
                    "hint": "不把话说死",
                    "flag": f"{tag}_distance",
                    "ending_bias": "none",
                    "stats": {},
                })
                break

        if not choices:
            choices.append({
                "text": "继续前行",
                "hint": "故事继续发展……",
                "flag": f"{tag}_done",
                "ending_bias": "none",
                "stats": {},
            })

        return choices[:3]

    def _split_into_paragraphs(self, text: str, max_length: int = 200) -> List[str]:
        """拆分文本为段落"""
        if not text:
            return []

        sentences = re.split(r'(?<=[。！？])', text)
        sentences = [s.strip() for s in sentences if s.strip()]

        paragraphs = []
        current = ""
        for sent in sentences:
            if len(current) + len(sent) <= max_length:
                current += sent
            else:
                if current:
                    paragraphs.append(current)
                current = sent
        if current:
            paragraphs.append(current)

        return paragraphs

    # ──────────────────────── 结局段落 ────────────────────────

    def _condition_expr(self, state: StoryState, eid: str, default_cond: str) -> str:
        """把结局条件翻译成运行时可求值的 JS 表达式（读 window 上的顶层变量）。"""
        if eid == "normal":
            return ""
        return default_cond

    def _pick_protagonist(self, analysis: Dict, characters: Dict) -> str:
        """推主角：role 声明优先，否则取事件里出现次数最多的角色。

        按 characters 列表顺序取第一个会选到配角（如《骆驼祥子》会选成刘四爷），
        结局文案就会写成配角的命运。
        """
        for name, data in characters.items():
            role = data.get("role", "")
            if any(k in role for k in ("主角", "主人公")):
                return name

        counts: Dict[str, int] = {}
        for event in analysis.get("events", []) or []:
            for name in event.get("characters", []) or []:
                if name in characters:
                    counts[name] = counts.get(name, 0) + 1
        if counts:
            return max(counts.items(), key=lambda kv: kv[1])[0]
        return next(iter(characters), "主角")

    def _build_ending_passages(self, analysis: Dict, characters: Dict,
                                state: StoryState, outline: Dict,
                                chapter_count: int) -> List[Dict]:
        """结局路由 + 三个结局段落。

        Ending_Router 用 [if] 条件块直接渲染对应结局文本（不靠额外点击），
        条件基于真实累积的 good_count / bad_count（由链接 setter 累加）。
        """
        char_list = list(characters.values())
        main_name = self._pick_protagonist(analysis, characters) if char_list else "主角"
        world_name = (analysis.get("world") or {}).get("name", "")
        themes = analysis.get("themes") or outline.get("themes") or []

        variant_desc: Dict[str, str] = {}
        for v in (outline.get("ending_variants") or []):
            if isinstance(v, dict) and v.get("type"):
                variant_desc[str(v["type"])] = str(v.get("description", ""))

        # 阈值：至少要有三分之一的章节做出了偏向该方向的选择
        threshold = max(1, -(-chapter_count // 3)) if chapter_count else 1

        def ending_body(eid: str, title: str) -> List[str]:
            desc = variant_desc.get(eid) or {
                "good": f"{main_name}在关键处一次次选择了不退让。",
                "bad": f"{main_name}在关键处一次次选择了退让与回避。",
                "normal": f"{main_name}在两难之间走完了整个故事。",
            }[eid]
            lines = [f"## ═══ {title} ═══", "", desc, ""]
            if main_name and main_name != "主角":
                theme = themes[0] if themes else "命运"
                lines.append(f"{main_name}的命运，最终落在了「{theme}」之上。")
                lines.append("")
            if world_name:
                lines.append(f"*而{world_name}依旧如常。*")
                lines.append("")
            return lines

        titles = {"good": "希望结局", "normal": "平凡结局", "bad": "堕落结局"}
        good_cond = f"good_count >= {threshold}"
        bad_cond = f"bad_count >= {threshold}"

        router_lines: List[str] = ["## 你的选择", ""]
        router_lines.append("{story.state.get('good_count', 0)} 次坚守，{story.state.get('bad_count', 0)} 次退让。")
        router_lines.append("")
        router_lines.append("---")
        router_lines.append("")

        # 按优先级排列：bad → good → normal（默认）
        router_lines.append(f"[if {bad_cond}]")
        router_lines.extend(ending_body("bad", titles["bad"]))
        router_lines.append("[else]")
        router_lines.append(f"[if {good_cond}]")
        router_lines.extend(ending_body("good", titles["good"]))
        router_lines.append("[else]")
        router_lines.extend(ending_body("normal", titles["normal"]))
        router_lines.append("[/if]")
        router_lines.append("[/if]")
        router_lines.append("")
        router_lines.append("---")
        router_lines.append("")
        router_lines.append("[[重新开始->Start]]")

        passages: List[Dict] = [{
            "name": "Ending_Router",
            "tags": ["ending"],
            "source": "\n".join(router_lines),
        }]

        # 保留三个独立结局段（便于直接预览/收集）
        for eid in ("good", "normal", "bad"):
            body = ending_body(eid, titles[eid])
            body.extend(["---", "", "[[重新开始->Start]]"])
            passages.append({
                "name": f"Ending_{eid.capitalize()}",
                "tags": ["ending"],
                "source": "\n".join(body),
            })

        return passages


    def _build_knowledge_passages(self, analysis: Dict, characters: Dict) -> List[Dict]:
        """生成知识碎片段落"""
        passages = []
        world = analysis.get("world", {})

        # 世界观知识
        if world.get("description"):
            passages.append({
                "name": "Knowledge_World",
                "tags": ["knowledge"],
                "source": (
                    f"## 关于这个世界\n\n"
                    f"{world['description']}\n\n"
                    f"{world.get('rules', '')}\n\n"
                    f"---\n\n"
                    f"{{back link}}"
                ),
            })

        # 角色知识（前3个）
        for i, (name, data) in enumerate(list(characters.items())[:3]):
            if data.get("background"):
                passages.append({
                    "name": f"Knowledge_{name}",
                    "tags": ["knowledge"],
                    "source": (
                        f"## 关于 {name}\n\n"
                        f"**{data['role']}**\n\n"
                        f"{data['background'][:300]}\n\n"
                        f"---\n\n"
                        f"{{back link}}"
                    ),
                })

        return passages

    # ──────────────────────── Twee 渲染 ────────────────────────
    # _render_twee / _render_story_data / _render_passage 继承自 BaseGenerator，
    # 统一了 Twine 和 Quiz 的 Twee 格式输出。


def main():
    """命令行入口"""
    import argparse

    parser = argparse.ArgumentParser(description="Twine/Chapbook 故事生成器")
    parser.add_argument("-a", "--analysis", required=True, help="分析结果 JSON 文件路径")
    parser.add_argument("-o", "--output", default="./generated_games", help="输出目录")
    parser.add_argument("-n", "--name", help="自定义输出名称")
    parser.add_argument("--no-llm", action="store_true", help="不使用 LLM 生成分支对话")

    args = parser.parse_args()

    generator = TwineGenerator(args.output)
    try:
        project_path = generator.generate(
            args.analysis,
            output_name=args.name,
            use_llm=not args.no_llm,
        )
        print(f"\nOK 生成完成: {project_path}")
        print(f"  使用 twee-cli 编译: twee build {project_path}/*.twee -o {project_path}/story.html")
        print(f"  或用 Twine 编辑器打开 .twee 文件")
    except FileNotFoundError as e:
        print(f"错误: {e}")
        exit(1)
    except Exception as e:
        print(f"生成失败: {e}")
        import traceback
        traceback.print_exc()
        exit(1)


if __name__ == "__main__":
    main()
