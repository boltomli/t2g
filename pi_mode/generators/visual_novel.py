#!/usr/bin/env python3
"""
视觉小说游戏生成器
基于分析结果生成完整的Godot视觉小说项目，利用LLM生成分支剧情
"""

import json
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
from pi_mode.story_state import StoryState, merge_state_changes, format_game_state


class VisualNovelGenerator(BaseGenerator):
    """视觉小说游戏生成器 - 充分利用分析结果中的所有数据，支持LLM分支剧情"""

    # 缓存子目录
    CACHE_SUBDIR = "vn"

    def __init__(self, output_dir: str = "./generated_games"):
        super().__init__(output_dir)
        self._branch_prompt: Optional[str] = None
        self._outline_prompt: Optional[str] = None
        self._branch_planning_prompt: Optional[str] = None
        self._endings_prompt: Optional[str] = None
        self.state: Optional[StoryState] = None

    # ──────────────────────────── 主入口 ────────────────────────────
    def generate(self, analysis_file: str, output_name: Optional[str] = None,
                 use_llm: bool = True) -> str:
        """生成完整的视觉小说项目"""
        analysis = self._load_analysis(analysis_file)
        # 用源文件名做目录名，而不是世界名
        game_name = output_name or self._derive_name(analysis, analysis_file)
        project_path = self.output_dir / game_name

        print(f"[VN] 生成视觉小说: {game_name}")

        # 初始化LLM客户端（用于分支剧情生成）
        self.llm = LLMClient()
        llm_ok = use_llm and self.llm.check_available()
        if llm_ok:
            print(f"[VN] LLM可用 ({self.llm.api_url})，将使用LLM生成分支剧情")
            self._branch_prompt = self._load_prompt("vn_branches.txt")
            self._outline_prompt = self._load_prompt("outline.txt")
            self._branch_planning_prompt = self._load_prompt("branch_planning.txt")
            self._endings_prompt = self._load_prompt("endings.txt")
        else:
            print(f"[VN] LLM不可用，使用模板生成分支（回退模式）")

        analysis_data = self._unwrap_analysis(analysis)
        recommended = analysis.get("recommended_types", [])
        vn_features = self._extract_vn_features(recommended)

        # 生成故事大纲（需要LLM）
        outline = None
        if llm_ok and self._outline_prompt:
            outline = self._generate_outline(analysis_data)
            if outline:
                analysis_data["outline"] = outline
                print(f"[VN] 大纲生成完成: {outline.get('title', '')}")
        else:
            print(f"[VN] 无LLM，跳过大纲生成")

        # 状态契约：先声明后使用（docs/IMPROVEMENTS.md §2.1）
        self.state = StoryState.from_analysis(analysis_data, outline)
        self._report_state_warnings()

        self._create_dirs(project_path)
        story = self._build_story(analysis_data, vn_features)
        characters = self._build_characters(analysis_data)
        relationships = self._build_relationships(analysis_data)
        endings = self._build_endings(analysis_data, story)
        knowledge = self._build_knowledge(analysis_data, story)

        self._write_project_godot(project_path, analysis_data)
        self._write_data(project_path, story, characters, relationships, endings, knowledge, analysis_data)
        self._write_scenes(project_path)
        self._write_scripts(project_path, story, characters, endings, analysis_data)
        self._write_audio(project_path, story, endings)

        self._report_state_warnings()
        print(f"[VN] OK 生成完成: {project_path}")
        return str(project_path)

    def _report_state_warnings(self) -> None:
        """汇总状态校验告警（去重），让"被丢弃的 flag/关系"可见。"""
        if not self.state or not self.state.warnings:
            return
        seen = []
        for w in self.state.warnings:
            if w not in seen:
                seen.append(w)
        print(f"[VN] 状态校验告警 {len(seen)} 条（已丢弃/归一）:")
        for w in seen[:20]:
            print(f"    - {w}")
        if len(seen) > 20:
            print(f"    ... 其余 {len(seen) - 20} 条见 data/state.json")

    # ──────────────────────────── LLM大纲生成 ────────────────────────────
    def _generate_outline(self, analysis: Dict) -> Optional[Dict]:
        """
        调用LLM生成故事大纲。
        
        大纲包含：
        - 故事梗概（logline）
        - 三幕结构
        - 主题和氛围
        - 分支点识别
        - 角色弧线
        - 结局变体
        """
        if not self.llm or not self.llm.check_available() or not self._outline_prompt:
            return None

        # 构建文本摘要（不发送完整原文，只发送分析结果）
        analysis_summary = {
            "world": analysis.get("world", {}),
            "characters": [
                {"name": c.get("name"), "role": c.get("role"), "traits": c.get("traits", [])}
                for c in analysis.get("characters", [])[:5]  # 最多5个角色
            ],
            "events": [
                {"order": e.get("order"), "title": e.get("title"), "description": e.get("description", "")[:100]}
                for e in analysis.get("events", [])
            ],
            "conflicts": analysis.get("conflicts", []),
            "themes": analysis.get("themes", []),
            "atmosphere": analysis.get("atmosphere", "")
        }

        # 检查缓存
        cache_key = self.cache.get_cache_key(analysis_summary, prefix="outline")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        prompt = self._outline_prompt.format(
            text=json.dumps(analysis_summary, ensure_ascii=False, indent=2)
        )

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "请基于以上分析结果，为这个故事生成一份高层大纲。"}
        ]

        print(f"  [LLM] 生成故事大纲...")

        max_retries = self.llm.max_retries if self.llm else 3
        for attempt in range(max_retries):
            if attempt > 0:
                time.sleep(2 * attempt)

            try:
                response = self.llm.chat_completion(messages)
            except Exception as e:
                print(f"  [LLM] 大纲生成异常: {e}")
                continue

            if not response or not response.get("choices"):
                continue

            content = response["choices"][0]["message"]["content"]
            parsed = self._parse_llm_json(content)

            if not parsed or not isinstance(parsed, dict):
                continue

            # 验证大纲结构
            if "logline" in parsed or "structure" in parsed:
                print(f"  [LLM] OK 大纲生成成功")
                # 保存到缓存
                self.cache.save_to_cache(cache_key, parsed, preview=parsed.get("title", ""))
                return parsed

        print(f"  [LLM] 大纲生成失败，使用默认大纲")
        return None

    # ──────────────────────────── LLM分支规划 ────────────────────────────
    def _plan_branches_with_llm(self, event: Dict, world: Dict,
                                characters: List[Dict], conflicts: List[Dict],
                                relationships: List[Dict],
                                prev_event: Optional[Dict],
                                next_event: Optional[Dict],
                                event_idx: int,
                                game_state: Dict,
                                state: Optional[StoryState] = None,
                                pending_payoffs: Optional[List[Dict]] = None,
                                outline: Optional[Dict] = None) -> Optional[Dict]:
        """
        调用LLM为单个事件规划分支方向。
        
        这一步只规划"走向"，不生成具体对话内容。
        
        返回:
            {
                "chapter_summary": str,  # 章节概述
                "branch_plans": [...],   # 分支方向规划
                "choice_texts": [...],   # 选择文本
                "state_changes": {...}   # 状态变化
            }
        """
        if not self.llm or not self.llm.check_available() or not self._branch_planning_prompt:
            return None

        # 构建角色信息摘要
        event_chars = event.get("characters", [])
        char_map = {c.get("name", ""): c for c in characters}
        chars_info = []
        for name in event_chars:
            c = char_map.get(name)
            if c:
                traits = ", ".join(c.get("traits", []))
                goal = c.get("goal", "")
                chars_info.append(f"- {name}（{c.get('role', '')}）：特征[{traits}]，目标：{goal}")
        chars_text = "\n".join(chars_info) if chars_info else "无特定角色"

        # 冲突信息
        conflicts_text = "\n".join(
            f"- {c.get('type', '')}：{c.get('description', '')}" for c in conflicts
        ) if conflicts else "无明确冲突"

        # 关系信息（只取涉及的角色）
        relevant_rels = [
            r for r in relationships
            if r.get("from") in event_chars or r.get("to") in event_chars
        ]
        rels_text = "\n".join(
            f"- {r.get('from', '')} -> {r.get('to', '')}（{r.get('type', '')}）：{r.get('description', '')}"
            for r in relevant_rels
        ) if relevant_rels else "无直接关系"

        prev_text = f"标题：{prev_event.get('title', '')}，后果：{prev_event.get('consequences', '')}" if prev_event else "无（这是第一个事件）"
        next_text = f"标题：{next_event.get('title', '')}，描述：{next_event.get('description', '')[:100]}" if next_event else "无（这是最后一个事件）"

        # 游戏状态（累积的已引入变量 + 待回响的早期选择）
        state_text = format_game_state(game_state, pending_payoffs or [])
        state_vars_text = state.prompt_block() if state else "（无）"

        # 故事大纲
        outline_text = json.dumps(outline, ensure_ascii=False) if outline else "无"

        # 构建缓存键（基于事件和上下文）
        cache_data = {
            "event": event,
            "prev_event": prev_event,
            "next_event": next_event,
            "game_state": game_state,
            "pending_payoffs": pending_payoffs or [],
            "state_vars": sorted(state.flags) if state else [],
        }
        cache_key = self.cache.get_cache_key(cache_data, prefix=f"branch_plan_{event_idx}")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        # 填充提示词模板
        prompt = self._branch_planning_prompt.format(
            outline=outline_text,
            event=json.dumps(event, ensure_ascii=False),
            characters_info=chars_text,
            conflicts=conflicts_text,
            relationships=rels_text,
            prev_event=prev_text,
            next_event=next_text,
            state_vars=state_vars_text,
            game_state=state_text,
        )

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"请为事件「{event.get('title', '')}」规划分支方向。"}
        ]

        print(f"  [LLM] 规划分支方向: {event.get('title', f'event_{event_idx}')}")

        max_retries = self.llm.max_retries if self.llm else 3
        for attempt in range(max_retries):
            if attempt > 0:
                time.sleep(2 * attempt)

            try:
                response = self.llm.chat_completion(messages)
            except Exception as e:
                print(f"  [LLM] 分支规划异常: {e}")
                continue

            if not response or not response.get("choices"):
                continue

            content = response["choices"][0]["message"]["content"]
            parsed = self._parse_llm_json(content)

            if not parsed or not isinstance(parsed, dict):
                continue

            # 验证结构
            branch_plans = parsed.get("branch_plans", [])
            if isinstance(branch_plans, list) and len(branch_plans) >= 2:
                parsed = self._normalize_plan(parsed, state, event_idx)
                print(f"  [LLM] OK 分支规划完成: {len(branch_plans)} 个方向")
                # 保存到缓存
                self.cache.save_to_cache(cache_key, parsed, preview=event.get("title", ""))
                return parsed

        print(f"  [LLM] 分支规划失败")
        return None

    # ──────────────────────────── LLM分支生成 ────────────────────────────
    def _normalize_plan(self, plan: Dict, state: Optional[StoryState], event_idx: int) -> Dict:
        """校验并补全分支规划：id 唯一、选择文本齐全、状态变化合法。"""
        plans = [b for b in plan.get("branch_plans", []) if isinstance(b, dict)]

        texts: Dict[str, Dict] = {}
        for ct in plan.get("choice_texts", []) or []:
            if isinstance(ct, dict) and ct.get("id"):
                texts[ct["id"]] = ct

        raw_changes = plan.get("state_changes")
        raw_changes = raw_changes if isinstance(raw_changes, dict) else {}

        changes: Dict[str, Dict] = {}
        for i, branch in enumerate(plans):
            bid = branch.get("id") or f"branch_{chr(97 + i)}"
            branch["id"] = bid
            branch.setdefault("payoff", "")
            branch.setdefault("gain", "")
            branch.setdefault("cost", "")
            branch.setdefault("reversible", True)

            ct = texts.get(bid) or {}
            short = (ct.get("short_text") or branch.get("key_action")
                     or branch.get("direction") or bid)
            hint = (ct.get("hint_text") or branch.get("emotional_tone") or "")
            texts[bid] = {
                "id": bid,
                "short_text": str(short)[:14],
                "hint_text": str(hint)[:30],
            }

            raw = raw_changes.get(bid) or {}
            changes[bid] = (
                state.clean_consequences(raw, context=f"规划 第{event_idx + 1}章/{bid}")
                if state else raw
            )

        plan["branch_plans"] = plans
        plan["choice_texts"] = list(texts.values())
        plan["state_changes"] = changes
        return plan

    def _generate_branches_with_llm(self, event: Dict, world: Dict,
                                     characters: List[Dict], conflicts: List[Dict],
                                     relationships: List[Dict],
                                     prev_event: Optional[Dict],
                                     next_event: Optional[Dict],
                                     event_idx: int,
                                     branch_plan: Optional[Dict] = None,
                                     state: Optional[StoryState] = None,
                                     game_state: Optional[Dict] = None,
                                     pending_payoffs: Optional[List[Dict]] = None) -> Optional[Dict]:
        """
        调用LLM为单个事件生成分支选择和alternative path。

        必须先有分支规划（branch_plan）；没有规划时返回 None，由模板兜底。
        """
        if not self.llm or not self.llm.check_available() or not self._branch_prompt:
            return None
        if not branch_plan:
            return None

        return self._generate_branches_from_plan(
            event, world, characters, conflicts, relationships, branch_plan,
            state=state, game_state=game_state, pending_payoffs=pending_payoffs,
            event_idx=event_idx,
        )

    def _generate_branches_from_plan(self, event: Dict, world: Dict,
                                      characters: List[Dict], conflicts: List[Dict],
                                      relationships: List[Dict], branch_plan: Dict,
                                      state: Optional[StoryState] = None,
                                      game_state: Optional[Dict] = None,
                                      pending_payoffs: Optional[List[Dict]] = None,
                                      event_idx: int = 0) -> Optional[Dict]:
        """
        基于分支规划方案生成具体的对话内容。
        """
        # 构建角色信息摘要
        event_chars = event.get("characters", [])
        char_map = {c.get("name", ""): c for c in characters}
        chars_info = []
        for name in event_chars:
            c = char_map.get(name)
            if c:
                traits = ", ".join(c.get("traits", []))
                goal = c.get("goal", "")
                chars_info.append(f"- {name}（{c.get('role', '')}）：特征[{traits}]，目标：{goal}")
        chars_text = "\n".join(chars_info) if chars_info else "无特定角色"

        # 冲突信息
        conflicts_text = "\n".join(
            f"- {c.get('type', '')}：{c.get('description', '')}" for c in conflicts
        ) if conflicts else "无明确冲突"

        # 关系信息（只取涉及的角色）
        relevant_rels = [
            r for r in relationships
            if r.get("from") in event_chars or r.get("to") in event_chars
        ]
        rels_text = "\n".join(
            f"- {r.get('from', '')} -> {r.get('to', '')}（{r.get('type', '')}）：{r.get('description', '')}"
            for r in relevant_rels
        ) if relevant_rels else "无直接关系"

        state_vars_text = state.prompt_block() if state else "（无）"
        game_state_text = format_game_state(game_state or {}, pending_payoffs or [])

        # 构建缓存键（基于事件、分支规划和状态上下文）
        cache_data = {
            "event": event,
            "branch_plan": branch_plan,
            "pending_payoffs": pending_payoffs or [],
            "state_vars": sorted(state.flags) if state else [],
        }
        cache_key = self.cache.get_cache_key(cache_data, prefix="branch_content_v2")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        # 填充提示词模板
        prompt = self._branch_prompt.format(
            branch_plan=json.dumps(branch_plan, ensure_ascii=False, indent=2),
            world=json.dumps(world, ensure_ascii=False),
            event=json.dumps(event, ensure_ascii=False),
            characters_info=chars_text,
            conflicts=conflicts_text,
            relationships=rels_text,
            state_vars=state_vars_text,
            game_state=game_state_text,
        )

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"请基于分支规划方案，为事件「{event.get('title', '')}」生成具体对话内容。"}
        ]

        print(f"  [LLM] 生成分支内容: {event.get('title', f'event_{event_idx}')}")

        # 规划阶段给出的选择文本与状态变化（权威来源）
        choice_texts = {ct.get("id"): ct for ct in branch_plan.get("choice_texts", []) if isinstance(ct, dict)}
        plan_changes = branch_plan.get("state_changes", {}) or {}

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
                print(f"  [LLM] 无响应（尝试 {attempt+1}/{max_retries}）")
                continue

            content = response["choices"][0]["message"]["content"]
            parsed = self._parse_llm_json(content)

            if not parsed or not isinstance(parsed, dict):
                print(f"  [LLM] JSON解析失败（尝试 {attempt+1}/{max_retries}）")
                continue

            # 验证结构
            branches = parsed.get("branches", [])
            if not isinstance(branches, list) or len(branches) < 2:
                print(f"  [LLM] 分支数量不足（需要2-3个）")
                continue

            validated_branches = []
            for i, branch in enumerate(branches):
                if not isinstance(branch, dict):
                    continue

                branch_id = branch.get("id", f"branch_{chr(97 + i)}")
                play_lines = branch.get("play_lines", [])

                valid_lines = self._clean_lines(play_lines, event_chars, context=f"第{event_idx + 1}章/{branch_id}")
                if len(valid_lines) < 4:
                    print(f"  [LLM] 分支 {branch_id} play_lines不足4条")
                    continue

                # 后果：优先用规划阶段的 state_changes（已校验），LLM 的只做补充
                raw_cons = branch.get("consequences")
                raw_cons = raw_cons if isinstance(raw_cons, dict) else {}
                plan_cons = plan_changes.get(branch_id, {}) or {}
                merged = {
                    "flags": {**(plan_cons.get("flags") or {}), **(raw_cons.get("flags") or {})},
                    "stats": {**(plan_cons.get("stats") or {}), **(raw_cons.get("stats") or {})},
                    "relationship_changes": {
                        **(plan_cons.get("relationship_changes") or {}),
                        **(raw_cons.get("relationship_changes") or {}),
                    },
                }
                if state:
                    consequences = state.clean_consequences(merged, context=f"第{event_idx + 1}章/{branch_id}")
                else:
                    consequences = merged

                eh = branch.get("ending_hint", "none")
                if eh not in ("good", "normal", "bad", "none"):
                    eh = "none"

                ct = choice_texts.get(branch_id) or {}
                validated_branches.append({
                    "id": branch_id,
                    # 选项文字来自规划阶段，避免把内部标签/剧透后果显示给玩家
                    "text": ct.get("short_text") or branch.get("branch_name") or branch_id,
                    "sub_text": ct.get("hint_text", ""),
                    "branch_lines": valid_lines,
                    "consequences": consequences,
                    "ending_hint": eh,
                    "plot_impact": branch.get("plot_impact", ""),
                })

            if len(validated_branches) < 2:
                print(f"  [LLM] 验证后分支不足")
                continue

            # 章节概述 + 选择前的铺垫
            chapter_lines: List[Dict] = []
            chapter_summary = parsed.get("chapter_summary", "")
            if chapter_summary:
                chapter_lines.append({"type": "narration", "speaker": "narrator", "text": chapter_summary})

            choice_point = parsed.get("choice_point", {})
            if isinstance(choice_point, dict):
                if choice_point.get("narrator_intro"):
                    chapter_lines.append({"type": "narration", "speaker": "narrator",
                                          "text": choice_point["narrator_intro"]})
                if choice_point.get("inner_thought"):
                    chapter_lines.append({"type": "aside", "speaker": "narrator",
                                          "text": choice_point["inner_thought"]})

            # 条件回响行（回应早期选择）
            conditional_lines = self._clean_conditional_lines(
                parsed.get("conditional_lines"), state, event_chars,
                context=f"第{event_idx + 1}章/conditional_lines",
            )

            print(f"  [LLM] OK 生成了 {len(validated_branches)} 个分支")
            result = {
                "chapter_lines": chapter_lines,
                "choice_point": choice_point if isinstance(choice_point, dict) else {},
                "conditional_lines": conditional_lines,
                "branches": validated_branches[:3],
            }
            # 保存到缓存
            self.cache.save_to_cache(cache_key, result, preview=event.get("title", ""))
            return result

        print(f"  [LLM] {max_retries}次尝试均失败，回退到模板模式")
        return None

    @staticmethod
    def _clean_lines(lines: Any, event_chars: List[str], context: str = "") -> List[Dict]:
        """校验对话行：必须有文本；speaker 必须在场（否则降级为旁白）。"""
        valid: List[Dict] = []
        if not isinstance(lines, list):
            return valid
        for line in lines:
            if not isinstance(line, dict) or not line.get("text"):
                continue
            speaker = line.get("speaker", "narrator") or "narrator"
            line_type = line.get("type", "")
            if speaker != "narrator" and event_chars and speaker not in event_chars:
                # 越界发言：降级为旁白，避免"角色说了不存在的人的话"
                speaker = "narrator"
                line_type = "narration"
            if line_type not in ("narration", "dialogue", "aside", "stage"):
                line_type = "dialogue" if speaker != "narrator" else "narration"
            valid.append({
                "type": line_type,
                "speaker": speaker,
                "text": str(line["text"])[:80],
            })
        return valid

    def _clean_conditional_lines(self, raw: Any, state: Optional[StoryState],
                                 event_chars: List[str], context: str = "") -> List[Dict]:
        """校验条件回响块：条件必须合法且引用已声明变量；最多 2 块、每块 1-3 行。"""
        blocks: List[Dict] = []
        if not isinstance(raw, list):
            return blocks
        for block in raw:
            if not isinstance(block, dict):
                continue
            cond = block.get("condition")
            if state:
                cond = state.clean_condition(cond, context)
            elif not isinstance(cond, dict):
                cond = None
            if not cond:
                continue
            lines = self._clean_lines(block.get("lines"), event_chars, context)[:3]
            if not lines:
                continue
            blocks.append({
                "condition": cond,
                "note": str(block.get("note", ""))[:60],
                "lines": lines,
            })
            if len(blocks) >= 2:
                break
        return blocks

    # ──────────────────────────── 数据加载 ────────────────────────────
    # _load_analysis 和 _derive_name 继承自 BaseGenerator，
    # _derive_name 通过 suffix="_vn" 实现同名后缀。

    def _derive_name(self, analysis: Dict, analysis_file: str = "") -> str:
        """重写以添加 _vn 后缀"""
        return super()._derive_name(analysis, analysis_file, suffix="_vn")

    def _extract_vn_features(self, recommended: List[Dict]) -> List[str]:
        for r in recommended:
            if r.get("type") == "visual_novel":
                return r.get("features", [])
        return ["分支剧情", "角色对话", "多结局"]

    # ──────────────────────────── 目录结构 ────────────────────────────
    def _create_dirs(self, project_path: Path) -> None:
        for d in ["", "scenes", "scripts", "data", "resources/fonts",
                   "resources/images", "resources/music", "resources/sounds"]:
            (project_path / d).mkdir(parents=True, exist_ok=True)

    # ══════════════════════════════════════════════════════════════════
    #  数据构建 - 从分析结果中提取并组织游戏数据
    # ══════════════════════════════════════════════════════════════════

    def _build_story(self, analysis: Dict, vn_features: List[str]) -> Dict:
        """
        将分析结果中的 events 转化为视觉小说的故事结构。

        story = {
            "title": str,
            "outline": {...},       # 故事大纲（新增）
            "prologue": {...},      # 序章
            "chapters": [{...}],    # 每个 event → 一个 chapter
            "epilogue": {...},      # 尾声（根据结局分支）
        }
        """
        world = analysis.get("world", {})
        events = analysis.get("events", [])
        characters = analysis.get("characters", [])
        conflicts = analysis.get("conflicts", [])
        themes = analysis.get("themes", [])
        atmosphere = analysis.get("atmosphere", "")
        outline = analysis.get("outline", None)  # 新增的大纲数据

        # ── 序章 ──
        prologue = {
            "id": "prologue",
            "title": world.get("name", "序章"),
            "description": world.get("description", ""),
            "atmosphere": atmosphere,
            "lines": self._generate_prologue_lines(world, characters, atmosphere, outline),
            "choices": []
        }

        # ── 章节：每个 event → 一个 chapter ──
        chapters = []
        state = self.state or StoryState.from_analysis(analysis, outline)
        self.state = state

        # 累积状态：已引入的变量 + 待回响的早期选择（docs/IMPROVEMENTS.md §4.1/§4.4）
        game_state: Dict = {"flags": {}, "stats": {}, "relationship_changes": {}, "completed_chapters": []}
        pending_payoffs: List[Dict] = []

        for i, event in enumerate(events):
            event_title = event.get("title", f"第{i+1}章")
            event_desc = event.get("description", "")
            event_chars = event.get("characters", [])
            event_consequences = event.get("consequences", "")
            order = event.get("order", i + 1)

            chapter = {
                "id": f"chapter_{order:02d}",
                "order": order,
                "title": event_title,
                "event_title": event_title,
                "atmosphere": atmosphere,
                "lines": [],
                "choices": [],
                "conditional_lines": [],
                "has_branches": False,
                "knowledge_triggers": []
            }

            prev_event = events[i - 1] if i > 0 else None
            next_event = events[i + 1] if i < len(events) - 1 else None

            # 第一步：规划分支方向（带上合法变量清单与待回响内容）
            branch_plan = None
            if self.llm and self.llm.check_available() and self._branch_planning_prompt:
                branch_plan = self._plan_branches_with_llm(
                    event, world, characters, conflicts,
                    analysis.get("relationships", []),
                    prev_event, next_event, i, game_state,
                    state=state, pending_payoffs=pending_payoffs, outline=outline,
                )

            # 第二步：基于规划生成具体分支内容
            llm_result = self._generate_branches_with_llm(
                event, world, characters, conflicts,
                analysis.get("relationships", []),
                prev_event, next_event, i, branch_plan,
                state=state, game_state=game_state, pending_payoffs=pending_payoffs,
            )

            if llm_result and llm_result.get("branches"):
                # 使用LLM生成的分支
                chapter["has_branches"] = True

                # 章节概述（由LLM生成）
                chapter_lines = llm_result.get("chapter_lines", [])
                base_lines = self._generate_chapter_lines(
                    event, characters, world, atmosphere, i, events
                )
                chapter["lines"] = base_lines + chapter_lines if chapter_lines else base_lines

                # 选择支
                branches = llm_result.get("branches", [])
                chapter["choices"] = branches

                # 条件回响行（回应之前章节的选择）
                chapter["conditional_lines"] = llm_result.get("conditional_lines", [])

                print(f"  [VN] 章节 {order} 使用LLM分支 ({len(chapter['choices'])} 个选择, "
                      f"{len(chapter['conditional_lines'])} 个条件回响块)")
            else:
                # 回退到模板生成
                chapter["lines"] = self._generate_chapter_lines(
                    event, characters, world, atmosphere, i, events
                )
                chapter["choices"] = self._generate_chapter_choices(
                    event, conflicts, analysis.get("relationships", []),
                    characters, i, events, state=state
                )
                for ch in chapter["choices"]:
                    if "branch_lines" not in ch:
                        ch["branch_lines"] = [
                            {"speaker": "narrator", "text": ch.get("sub_text", ch.get("text", ""))}
                        ]
                    if "ending_hint" not in ch:
                        ch["ending_hint"] = "none"
                    ch["consequences"] = state.clean_consequences(
                        ch.get("consequences", {}), context=f"模板 第{i + 1}章/{ch.get('id', '')}"
                    )
                print(f"  [VN] 章节 {order} 使用模板分支 ({len(chapter['choices'])} 个选择)")

            # 累积状态：把本章所有分支的后果并入（玩家可能触发的变量集合）
            for choice in chapter["choices"]:
                merge_state_changes(game_state, choice.get("consequences", {}) or {})

            # 待回响：记录本章各选择的 payoff，供后续章节写 conditional_lines
            if branch_plan:
                for bp in branch_plan.get("branch_plans", []):
                    payoff = str(bp.get("payoff", "") or "").strip()
                    if not payoff:
                        continue
                    ct = next((c for c in branch_plan.get("choice_texts", [])
                               if c.get("id") == bp.get("id")), {})
                    pending_payoffs.append({
                        "chapter": chapter["id"],
                        "choice": ct.get("short_text", bp.get("id", "")),
                        "payoff": payoff,
                    })
            pending_payoffs = pending_payoffs[-6:]
            game_state["completed_chapters"].append(chapter["id"])

            # 知识碎片触发
            chapter["knowledge_triggers"] = self._generate_knowledge_triggers(
                event, world, characters, themes
            )

            chapters.append(chapter)

        # ── 尾声 ──
        epilogue = {
            "id": "epilogue",
            "title": "尾声",
            "atmosphere": atmosphere,
            "lines": [],
            "choices": []
        }

        story = {
            "title": world.get("name", "视觉小说"),
            "description": world.get("description", ""),
            "outline": outline,  # 包含大纲
            "themes": themes,
            "atmosphere": atmosphere,
            "state": state.to_json(),
            "prologue": prologue,
            "chapters": chapters,
            "epilogue": epilogue
        }
        return story

    def _generate_prologue_lines(self, world: Dict, characters: List[Dict],
                                  atmosphere: str, outline: Optional[Dict] = None) -> List[Dict]:
        """生成序章的对话行（支持大纲）"""
        lines = []
        era = world.get("era", "")
        location = world.get("location", "")
        rules = world.get("rules", "")
        desc = world.get("description", "")

        # 如果有大纲，先显示故事梗概
        if outline and outline.get("logline"):
            lines.append({"speaker": "narrator", "text": outline["logline"], "effect": "fade_in"})
            lines.append({"speaker": "narrator", "text": ""})  # 空行

        # 氛围渲染
        if atmosphere:
            lines.append({"speaker": "narrator", "text": atmosphere})
        if era:
            lines.append({"speaker": "narrator", "text": f"【时代】{era}"})
        if location:
            lines.append({"speaker": "narrator", "text": f"【地点】{location}"})
        if rules:
            lines.append({"speaker": "narrator", "text": f"【背景】{rules}"})

        # 主角介绍
        main_char = characters[0] if characters else None
        if main_char:
            name = main_char.get("name", "")
            role = main_char.get("role", "")
            if name:
                lines.append({
                    "speaker": "narrator",
                    "text": f"故事的主人公——{name}。"
                })
            if role:
                lines.append({
                    "speaker": "narrator",
                    "text": f"他/她的身份：{role}。"
                })

        # 如果有大纲，显示主题
        if outline and outline.get("themes"):
            themes_text = "、".join(outline["themes"][:2])
            lines.append({"speaker": "narrator", "text": f"这是一个关于{themes_text}的故事。"})

        # 过渡到正文
        lines.append({"speaker": "narrator", "text": "故事，从这里开始……", "effect": "fade_out"})

        return lines

    def _generate_chapter_lines(self, event: Dict, characters: List[Dict],
                                 world: Dict, atmosphere: str,
                                 event_idx: int, all_events: List[Dict]) -> List[Dict]:
        """
        根据单个事件生成该章节的对话行（模板模式，仅旁白）。

        策略：
        1. 事件标题作为章节标题
        2. 事件描述拆分为旁白行
        3. 在场角色作为舞台指示
        4. 事件后果作为过渡
        台词由 LLM 分支阶段产出，模板模式不伪造台词。
        """
        lines = []
        title = event.get("title", "")
        desc = event.get("description", "")
        event_chars = event.get("characters", [])
        consequences = event.get("consequences", "")

        # 章节标题卡
        lines.append({"speaker": "narrator", "text": f"━━ {title} ━━", "effect": "chapter_title"})

        # 将描述拆分为段落，作为旁白
        desc_paragraphs = self._split_into_paragraphs(desc)
        for para in desc_paragraphs:
            lines.append({"type": "narration", "speaker": "narrator", "text": para})

        # 在场角色（舞台指示）
        if event_chars:
            lines.append({
                "type": "stage",
                "speaker": "narrator",
                "text": "在场：" + "、".join(event_chars[:4]),
            })

        # 后果过渡
        if consequences:
            lines.append({"type": "narration", "speaker": "narrator", "text": f"——{consequences}"})

        return lines

    def _generate_character_dialogue(self, char: Dict, event: Dict,
                                      atmosphere: str, char_index: int = 0) -> Optional[Dict]:
        """
        模板模式下的角色台词。

        刻意返回 None：把角色的 goal / background / traits 直接当成台词会产出
        「孔乙己：『在困境中寻求生存，并试图维护一种虚假的体面。』」这类伪台词
        （docs/IMPROVEMENTS.md §1.3 问题 7）。台词只由 LLM 分支生成阶段产出；
        无 LLM 时章节退化为纯旁白，宁可少也不要假。
        """
        return None

    def _generate_chapter_choices(self, event: Dict, conflicts: List[Dict],
                                   relationships: List[Dict], characters: List[Dict],
                                   event_idx: int, all_events: List[Dict],
                                   state: Optional[StoryState] = None) -> List[Dict]:
        """
        模板模式下的选择支（无 LLM 时使用）。

        只使用分析结果里的真实冲突与真实关系 key；不再内置任何特定作品的
        选项模板（docs/IMPROVEMENTS.md §1.3 问题 10）。flag 以章节命名空间
        开头，避免与 LLM 声明的 flag 冲突；后续由 StoryState 统一校验。
        """
        choices: List[Dict] = []
        event_chars = [c for c in event.get("characters", []) if c]
        order = event.get("order", event_idx + 1)
        tag = f"ch{order:02d}"

        # 1) 基于与在场角色相关的冲突：直面 vs 回避（代价不同，而非善恶）
        for conflict in conflicts:
            desc = conflict.get("description", "")
            ctype = conflict.get("type", "困境")
            if not event_chars or any(c in desc for c in event_chars):
                choices.append({
                    "id": f"{tag}_face",
                    "text": f"直面「{ctype}」",
                    "sub_text": "承担后果，也不退让",
                    "consequences": {"flags": {f"{tag}_faced": True}},
                    "ending_hint": "good",
                })
                choices.append({
                    "id": f"{tag}_avoid",
                    "text": "避开锋芒",
                    "sub_text": "先把眼前这一关过去",
                    "consequences": {"flags": {f"{tag}_avoided": True}},
                    "ending_hint": "bad",
                })
                break

        # 2) 基于真实关系：靠拢 vs 疏远（key 来自 relationships）
        if len(choices) < 2:
            for rel in relationships:
                a, b = rel.get("from", ""), rel.get("to", "")
                if not a or not b:
                    continue
                if a in event_chars or b in event_chars:
                    key = f"{a}_{b}"
                    hint = str(rel.get("description", ""))[:30]
                    choices.append({
                        "id": f"{tag}_lean",
                        "text": f"向{a}靠拢",
                        "sub_text": hint or "把话说开",
                        "consequences": {
                            "relationship_changes": {key: 1},
                            "flags": {f"{tag}_leaned": True},
                        },
                        "ending_hint": "normal",
                    })
                    choices.append({
                        "id": f"{tag}_distance",
                        "text": f"与{a}保持距离",
                        "sub_text": "不把话说死",
                        "consequences": {
                            "relationship_changes": {key: -1},
                            "flags": {f"{tag}_distanced": True},
                        },
                        "ending_hint": "normal",
                    })
                    break

        # 3) 兜底：继续前行
        if not choices:
            choices.append({
                "id": f"{tag}_continue",
                "text": "继续前行",
                "sub_text": "故事继续发展……",
                "consequences": {"flags": {f"{tag}_done": True}},
                "ending_hint": "none",
            })

        # 模板自己生成的 flag 属于"声明后使用"：先登记，避免被严格模式丢弃
        if state is not None:
            for choice in choices:
                for flag_name in (choice.get("consequences", {}).get("flags") or {}):
                    state.declare_flag(flag_name, "模板模式：章节选择记录")

        return choices[:3]

    def _generate_knowledge_triggers(self, event: Dict, world: Dict,
                                      characters: List[Dict], themes: List[str]) -> List[Dict]:
        """生成知识碎片触发器"""
        triggers = []
        event_title = event.get("title", "")

        # 世界观知识
        if world.get("rules"):
            triggers.append({
                "type": "world_knowledge",
                "title": f"关于{world.get('name', '这个世界')}",
                "content": world["rules"][:200]
            })

        # 角色背景知识（如果事件涉及新角色首次出现）
        event_chars = event.get("characters", [])
        for char_name in event_chars:
            char = next((c for c in characters if c.get("name") == char_name), None)
            if char and char.get("background"):
                triggers.append({
                    "type": "character_knowledge",
                    "title": f"关于{char_name}",
                    "content": char["background"][:200]
                })

        return triggers

    # ──────────────────────────── 角色数据 ────────────────────────────
    def _build_characters(self, analysis: Dict) -> Dict:
        """构建角色数据（用于游戏内显示）"""
        chars = analysis.get("characters", [])
        result = {}
        for char in chars:
            name = char.get("name", "")
            if not name:
                continue
            result[name] = {
                "name": name,
                "role": char.get("role", ""),
                "traits": char.get("traits", []),
                "background": char.get("background", ""),
                "goal": char.get("goal", ""),
                "color": self._assign_speaker_color(name, len(result))
            }
        return result

    def _assign_speaker_color(self, name: str, idx: int) -> str:
        """为角色分配说话颜色"""
        colors = [
            "#E8B4B8", "#B4D4E8", "#B8E8B4", "#E8D4B4",
            "#D4B4E8", "#B4E8D4", "#E8E8B4", "#B4B4E8"
        ]
        return colors[idx % len(colors)]

    # ──────────────────────────── 关系数据 ────────────────────────────
    def _build_relationships(self, analysis: Dict) -> Dict:
        """构建关系数据（key 与状态契约一致，额外保留分析里的描述）"""
        descs = {}
        for rel in analysis.get("relationships", []) or []:
            key = f"{rel.get('from', '')}_{rel.get('to', '')}"
            descs[key] = rel.get("description", "")

        state = self.state or StoryState.from_analysis(analysis, analysis.get("outline"))
        result = {}
        for key, meta in state.relations.items():
            result[key] = {
                "from": meta.get("from", ""),
                "to": meta.get("to", ""),
                "type": meta.get("type", ""),
                "description": descs.get(key, ""),
                "value": int(meta.get("initial", 0)),  # 初始关系值
            }
        return result

    # ──────────────────────────── 结局数据 ────────────────────────────
    def _build_endings(self, analysis: Dict, story: Dict) -> Dict:
        """
        构建多结局系统（数据驱动）。

        每个结局 = trigger（条件表达式）+ priority + lines。
        运行时按 priority 从高到低求值，第一个命中的结局生效；都没有命中时
        使用 default 结局（normal）。不再有任何硬编码 flag 名单
        （docs/IMPROVEMENTS.md §1.3 问题 2）。
        """
        characters = analysis.get("characters", {})
        if isinstance(characters, dict):
            characters = list(characters.values())
        main_char = characters[0].get("name", "主角") if characters else "主角"

        outline = analysis.get("outline") or story.get("outline") or {}
        state = self.state or StoryState.from_analysis(analysis, outline)
        self.state = state

        # 大纲里的结局描述（比通用模板具体）
        variant_desc: Dict[str, str] = {}
        for v in (outline.get("ending_variants") or []):
            if isinstance(v, dict) and v.get("type"):
                variant_desc[str(v["type"])] = str(v.get("description", ""))

        # LLM 写结局（失败则回退）
        llm_endings = self._generate_endings_with_llm(analysis, outline, state)

        # 阈值：至少要做出多少个偏向该方向的选择
        chapters = story.get("chapters", []) or []
        choice_chapters = sum(1 for ch in chapters if ch.get("choices"))
        threshold = max(1, -(-choice_chapters // 3))  # ceil(n/3)

        fallback_triggers = {
            "good": {"type": "hint_count", "hint": "good", "min": threshold},
            "bad": {"type": "hint_count", "hint": "bad", "min": threshold},
        }
        priorities = {"bad": 30, "good": 20, "normal": 10}
        default_titles = {"good": "希望结局", "normal": "平凡结局", "bad": "堕落结局"}
        fallback_descs = {
            "good": f"{main_char}在关键处一次次选择了不退让。",
            "bad": f"{main_char}在关键处一次次选择了退让与回避。",
            "normal": f"{main_char}在两难之间走完了整个故事。",
        }

        endings: Dict[str, Dict] = {}
        for eid in ("good", "normal", "bad"):
            llm = (llm_endings or {}).get(eid) or {}
            title = llm.get("title") or default_titles[eid]
            desc = (llm.get("summary") or variant_desc.get(eid)
                    or fallback_descs[eid])

            lines = llm.get("lines") or self._fallback_ending_lines(
                eid, title, desc, main_char, analysis, outline
            )

            trigger = llm.get("trigger")
            if trigger:
                trigger = state.clean_condition(trigger, context=f"结局/{eid}")
            if not trigger and eid in fallback_triggers:
                trigger = fallback_triggers[eid]

            ending = {
                "id": eid,
                "title": title,
                "description": desc,
                "lines": lines,
                "priority": priorities[eid],
            }
            if trigger:
                ending["trigger"] = trigger
            if eid == "normal":
                ending["default"] = True
            endings[eid] = ending

        return endings

    def _fallback_ending_lines(self, eid: str, title: str, desc: str,
                                main_char: str, analysis: Dict,
                                outline: Dict) -> List[Dict]:
        """无 LLM 时的结局文本：只用分析结果里已有的信息，不写通用套话。"""
        themes = analysis.get("themes") or outline.get("themes") or []
        world_name = (analysis.get("world") or {}).get("name", "")
        lines = [
            {"type": "narration", "speaker": "narrator",
             "text": f"═══ {title} ═══", "effect": "ending_title"},
            {"type": "narration", "speaker": "narrator", "text": desc},
        ]
        if main_char and main_char != "主角":
            lines.append({
                "type": "narration", "speaker": "narrator",
                "text": f"{main_char}的命运，最终落在了「{themes[0] if themes else '命运'}」之上。",
            })
        if world_name:
            lines.append({
                "type": "narration", "speaker": "narrator",
                "text": f"而{world_name}依旧如常。",
            })
        return lines

    def _generate_endings_with_llm(self, analysis: Dict, outline: Dict,
                                    state: StoryState) -> Optional[Dict[str, Dict]]:
        """调用 LLM 写结局场景与达成条件；失败返回 None。"""
        if not self.llm or not self.llm.check_available() or not self._endings_prompt:
            return None

        characters = analysis.get("characters", [])
        cache_data = {
            "outline": outline,
            "characters": [c.get("name") for c in characters if isinstance(c, dict)],
            "state_vars": sorted(state.flags) + sorted(state.stats),
        }
        cache_key = self.cache.get_cache_key(cache_data, prefix="endings_v2")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        prompt = self._endings_prompt.format(
            outline=json.dumps(outline, ensure_ascii=False, indent=2),
            world=json.dumps(analysis.get("world", {}), ensure_ascii=False),
            characters=json.dumps([
                {"name": c.get("name"), "role": c.get("role"), "goal": c.get("goal")}
                for c in characters if isinstance(c, dict)
            ], ensure_ascii=False),
            state_vars=state.prompt_block(),
        )

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "请为这个故事写出三个结局及其达成条件。"},
        ]

        print("  [LLM] 生成结局...")
        max_retries = self.llm.max_retries if self.llm else 3
        for attempt in range(max_retries):
            if attempt > 0:
                time.sleep(2 * attempt)
            try:
                response = self.llm.chat_completion(messages)
            except Exception as e:
                print(f"  [LLM] 结局生成异常: {e}")
                continue
            if not response or not response.get("choices"):
                continue

            parsed = self._parse_llm_json(response["choices"][0]["message"]["content"])
            if not isinstance(parsed, dict):
                continue

            result: Dict[str, Dict] = {}
            for item in parsed.get("endings", []) or []:
                if not isinstance(item, dict):
                    continue
                eid = str(item.get("id", "")).lower()
                if eid not in ("good", "normal", "bad"):
                    continue
                lines = self._clean_lines(item.get("lines"), [], context=f"结局/{eid}")
                if len(lines) < 3:
                    continue
                result[eid] = {
                    "title": str(item.get("title", ""))[:16],
                    "summary": str(item.get("summary", ""))[:120],
                    "lines": lines[:10],
                    "trigger": item.get("trigger"),
                }

            if {"good", "bad"} <= set(result):
                self.cache.save_to_cache(cache_key, result, preview="endings")
                print(f"  [LLM] OK 结局生成完成: {sorted(result)}")
                return result

        print("  [LLM] 结局生成失败，使用回退结局")
        return None

    # ──────────────────────────── 知识碎片 ────────────────────────────
    def _build_knowledge(self, analysis: Dict, story: Optional[Dict] = None) -> List[Dict]:
        """
        构建知识碎片（社会背景、文化信息）。

        解锁章节按**实际存在的章节**分配，避免出现指向不存在章节的
        unlock_condition（docs/IMPROVEMENTS.md §1.3 问题 11）。
        """
        knowledge: List[Dict] = []
        world = analysis.get("world", {})
        themes = analysis.get("themes", [])

        chapter_ids = [ch.get("id") for ch in (story or {}).get("chapters", []) if ch.get("id")]

        def pick(index: int) -> str:
            if not chapter_ids:
                return "prologue"
            # 均匀分布在现有章节上
            pos = int(round(index * (len(chapter_ids) - 1) / max(1, index + 1)))
            return chapter_ids[min(pos, len(chapter_ids) - 1)]

        # 世界观知识
        if world.get("description"):
            knowledge.append({
                "id": "world_overview",
                "type": "world",
                "title": f"关于{world.get('name', '这个世界')}",
                "content": world["description"],
                "unlock_condition": "prologue",
            })
        if world.get("rules"):
            knowledge.append({
                "id": "world_rules",
                "type": "world",
                "title": "世界法则",
                "content": world["rules"],
                "unlock_condition": "prologue",
            })

        # 主题知识：分散到后段章节
        for i, theme in enumerate(themes):
            knowledge.append({
                "id": f"theme_{i}",
                "type": "theme",
                "title": f"主题：{theme}",
                "content": theme,
                "unlock_condition": chapter_ids[-1] if chapter_ids else "prologue",
            })

        # 角色知识：按角色出场顺序分散
        characters = analysis.get("characters", [])
        for i, char in enumerate(characters):
            if char.get("background"):
                knowledge.append({
                    "id": f"char_{char.get('name', i)}",
                    "type": "character",
                    "title": f"{char.get('name', '角色')}的过往",
                    "content": char["background"][:300],
                    "unlock_condition": pick(i),
                })

        return knowledge

    # ══════════════════════════════════════════════════════════════════
    #  Godot 项目生成
    # ══════════════════════════════════════════════════════════════════

    def _write_project_godot(self, project_path: Path, analysis: Dict) -> None:
        title = analysis.get("world", {}).get("name", "Visual Novel")
        content = f'''; Engine configuration file.
; Generated by Text2Game Visual Novel Generator

config_version=5

[application]

config/name="{title}"
config/description="基于「{title}」生成的视觉小说"
run/main_scene="res://scenes/main_menu.tscn"
config/features=PackedStringArray("4.7", "GL Compatibility")

[display]

window/size/viewport_width=1280
window/size/viewport_height=720
window/stretch/mode="canvas_items"

[rendering]

renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
'''
        (project_path / "project.godot").write_text(content, encoding="utf-8")

    # ──────────────────────────── 场景文件 ────────────────────────────
    def _write_scenes(self, project_path: Path) -> None:
        self._write_main_menu_scene(project_path)
        self._write_game_scene(project_path)

    def _write_main_menu_scene(self, project_path: Path) -> None:
        content = '''[gd_scene load_steps=2 format=3 uid="uid://main_menu"]

[ext_resource type="Script" path="res://scripts/main_menu.gd" id="1_script"]

[node name="MainMenu" type="Control"]
layout_mode = 3
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
grow_horizontal = 2
grow_vertical = 2
script = ExtResource("1_script")

[node name="Background" type="ColorRect" parent="."]
layout_mode = 1
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
color = Color(0.05, 0.05, 0.08, 1)

[node name="CenterContainer" type="CenterContainer" parent="."]
layout_mode = 1
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0

[node name="VBox" type="VBoxContainer" parent="CenterContainer"]
layout_mode = 2

[node name="Title" type="Label" parent="CenterContainer/VBox"]
layout_mode = 2
text = "视觉小说"
horizontal_alignment = 1
theme_override_font_sizes/font_size = 48

[node name="Subtitle" type="Label" parent="CenterContainer/VBox"]
layout_mode = 2
text = "基于文本分析自动生成"
horizontal_alignment = 1
theme_override_font_sizes/font_size = 18
theme_override_colors/font_color = Color(0.6, 0.6, 0.7, 1)

[node name="Spacer" type="Control" parent="CenterContainer/VBox"]
layout_mode = 2
custom_minimum_size = Vector2(0, 40)

[node name="StartButton" type="Button" parent="CenterContainer/VBox"]
layout_mode = 2
custom_minimum_size = Vector2(240, 50)
text = "开始故事"
theme_override_font_sizes/font_size = 20

[node name="SettingsButton" type="Button" parent="CenterContainer/VBox"]
layout_mode = 2
custom_minimum_size = Vector2(240, 50)
text = "游戏设置"
theme_override_font_sizes/font_size = 20
'''
        (project_path / "scenes" / "main_menu.tscn").write_text(content, encoding="utf-8")

    def _write_game_scene(self, project_path: Path) -> None:
        content = '''[gd_scene load_steps=2 format=3 uid="uid://game_scene"]

[ext_resource type="Script" path="res://scripts/game_scene.gd" id="1_script"]

[node name="Game" type="Control"]
layout_mode = 3
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
grow_horizontal = 2
grow_vertical = 2
script = ExtResource("1_script")

[node name="Background" type="ColorRect" parent="."]
layout_mode = 1
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
color = Color(0.08, 0.08, 0.12, 1)

[node name="StoryArea" type="VBoxContainer" parent="."]
layout_mode = 1
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
offset_left = 60.0
offset_top = 40.0
offset_right = -60.0
offset_bottom = -40.0

[node name="ChapterTitle" type="Label" parent="StoryArea"]
layout_mode = 2
text = ""
horizontal_alignment = 1
theme_override_font_sizes/font_size = 28
theme_override_colors/font_color = Color(0.9, 0.85, 0.7, 1)
visible = false

[node name="Spacer1" type="Control" parent="StoryArea"]
layout_mode = 2
custom_minimum_size = Vector2(0, 20)
size_flags_vertical = 0

[node name="TextBox" type="PanelContainer" parent="StoryArea"]
layout_mode = 2
size_flags_vertical = 3
custom_minimum_size = Vector2(0, 180)

[node name="MarginContainer" type="MarginContainer" parent="StoryArea/TextBox"]
layout_mode = 2
theme_override_constants/margin_left = 24
theme_override_constants/margin_top = 16
theme_override_constants/margin_right = 24
theme_override_constants/margin_bottom = 16

[node name="VBox" type="VBoxContainer" parent="StoryArea/TextBox/MarginContainer"]
layout_mode = 2

[node name="SpeakerLabel" type="Label" parent="StoryArea/TextBox/MarginContainer/VBox"]
layout_mode = 2
text = ""
theme_override_font_sizes/font_size = 20
theme_override_colors/font_color = Color(0.85, 0.85, 1.0, 1)

[node name="TextLabel" type="RichTextLabel" parent="StoryArea/TextBox/MarginContainer/VBox"]
layout_mode = 2
size_flags_vertical = 3
bbcode_enabled = true
text = ""

[node name="ChoiceContainer" type="VBoxContainer" parent="StoryArea"]
layout_mode = 2
custom_minimum_size = Vector2(0, 100)
size_flags_vertical = 0
visible = false

[node name="ChoiceLabel" type="Label" parent="StoryArea/ChoiceContainer"]
layout_mode = 2
text = "请选择："
theme_override_font_sizes/font_size = 16
theme_override_colors/font_color = Color(0.7, 0.7, 0.8, 1)

[node name="ChoicesVBox" type="VBoxContainer" parent="StoryArea/ChoiceContainer"]
layout_mode = 2

[node name="KnowledgePanel" type="PanelContainer" parent="."]
layout_mode = 1
anchors_preset = 1
anchor_left = 1.0
anchor_right = 1.0
offset_left = -320.0
offset_top = 40.0
offset_right = -20.0
offset_bottom = 300.0
grow_horizontal = 0
visible = false

[node name="MarginContainer" type="MarginContainer" parent="KnowledgePanel"]
layout_mode = 2
theme_override_constants/margin_left = 16
theme_override_constants/margin_top = 12
theme_override_constants/margin_right = 16
theme_override_constants/margin_bottom = 12

[node name="VBox" type="VBoxContainer" parent="KnowledgePanel/MarginContainer"]
layout_mode = 2

[node name="KnowledgeTitle" type="Label" parent="KnowledgePanel/MarginContainer/VBox"]
layout_mode = 2
text = "知识碎片"
theme_override_font_sizes/font_size = 16
theme_override_colors/font_color = Color(0.9, 0.8, 0.6, 1)

[node name="KnowledgeContent" type="RichTextLabel" parent="KnowledgePanel/MarginContainer/VBox"]
layout_mode = 2
size_flags_vertical = 3
bbcode_enabled = true
text = ""

[node name="ClickContinue" type="Label" parent="."]
layout_mode = 1
anchors_preset = 7
anchor_left = 0.5
anchor_top = 1.0
anchor_right = 0.5
anchor_bottom = 1.0
offset_left = -60.0
offset_top = -40.0
offset_right = 60.0
offset_bottom = -16.0
grow_horizontal = 2
grow_vertical = 0
text = "点击继续 ▼"
horizontal_alignment = 1
theme_override_font_sizes/font_size = 14
theme_override_colors/font_color = Color(0.5, 0.5, 0.6, 1)

[node name="TypewriterTimer" type="Timer" parent="."]
wait_time = 0.03
one_shot = false
'''
        (project_path / "scenes" / "game.tscn").write_text(content, encoding="utf-8")

    # ──────────────────────────── 脚本文件 ────────────────────────────
    def _write_scripts(self, project_path: Path, story: Dict,
                       characters: Dict, endings: Dict, analysis: Dict) -> None:
        self._write_main_menu_script(project_path)
        self._write_game_scene_script(project_path, story, characters, endings, analysis)
        self._write_data_manager_script(project_path)
        self._write_audio_manager_script(project_path)

    def _write_main_menu_script(self, project_path: Path) -> None:
        content = '''## 主菜单
extends Control

func _ready() -> void:
    $CenterContainer/VBox/StartButton.pressed.connect(_on_start)
    $CenterContainer/VBox/SettingsButton.pressed.connect(_on_settings)

func _on_start() -> void:
    get_tree().change_scene_to_file("res://scenes/game.tscn")

func _on_settings() -> void:
    pass  # TODO: 设置界面
'''
        (project_path / "scripts" / "main_menu.gd").write_text(content, encoding="utf-8")

    def _write_data_manager_script(self, project_path: Path) -> None:
        content = r'''## 数据管理器 - 加载和管理所有游戏数据
extends Node
class_name DataManager

static var _instance: DataManager

var story: Dictionary = {}
var characters: Dictionary = {}
var relationships: Dictionary = {}
var endings: Dictionary = {}
var knowledge: Array = []
var world_info: Dictionary = {}
var state_schema: Dictionary = {}

## 游戏状态
var current_chapter_id: String = ""
var completed_chapters: Array = []
var flags: Dictionary = {}
var stats: Dictionary = {}
var relationship_values: Dictionary = {}
var ending_hints: Array = []
var discovered_knowledge: Array = []

func _ready() -> void:
    _instance = self
    load_all_data()
    init_state()

static func get_instance() -> DataManager:
    return _instance

func load_all_data() -> void:
    story = _load_json("res://data/story.json")
    characters = _load_json("res://data/characters.json")
    relationships = _load_json("res://data/relationships.json")
    endings = _load_json("res://data/endings.json")
    var k = _load_json("res://data/knowledge.json")
    knowledge = k if k is Array else []
    world_info = _load_json("res://data/world.json")
    state_schema = story.get("state", {})

func _load_json(path: String) -> Dictionary:
    var file = FileAccess.open(path, FileAccess.READ)
    if file:
        var json = JSON.new()
        var result = json.parse(file.get_as_text())
        if result == OK:
            return json.data
    return {}

## 按 schema 初始化状态（flags / stats / relations）
func init_state() -> void:
    for f in state_schema.get("flags", []):
        flags[f.get("name", "")] = false
    for s in state_schema.get("stats", []):
        stats[s.get("name", "")] = int(s.get("initial", 0))
    for r in state_schema.get("relations", []):
        relationship_values[r.get("key", "")] = int(r.get("initial", 0))

func get_chapter(chapter_id: String) -> Dictionary:
    if chapter_id == "prologue":
        return story.get("prologue", {})
    elif chapter_id == "epilogue":
        return story.get("epilogue", {})
    for ch in story.get("chapters", []):
        if ch.get("id") == chapter_id:
            return ch
    return {}

func complete_chapter(chapter_id: String) -> void:
    if chapter_id not in completed_chapters:
        completed_chapters.append(chapter_id)

func set_flag(key: String, value) -> void:
    flags[key] = value

func get_flag(key: String, default = null):
    return flags.get(key, default)

func change_stat(key: String, delta: int) -> void:
    var meta: Dictionary = {}
    for s in state_schema.get("stats", []):
        if s.get("name", "") == key:
            meta = s
            break
    var value: int = int(stats.get(key, 0)) + delta
    if meta.has("min"):
        value = max(value, int(meta["min"]))
    if meta.has("max"):
        value = min(value, int(meta["max"]))
    stats[key] = value

func change_relationship(rel_key: String, delta: int) -> void:
    relationship_values[rel_key] = int(relationship_values.get(rel_key, 0)) + delta

func get_relationship_value(rel_key: String) -> int:
    return int(relationship_values.get(rel_key, 0))

func unlock_knowledge(knowledge_id: String) -> void:
    if knowledge_id not in discovered_knowledge:
        discovered_knowledge.append(knowledge_id)

## 数据驱动的结局判定：按 priority 从高到低，第一个命中的结局生效
func check_ending_conditions() -> String:
    var ordered: Array = endings.values()
    ordered.sort_custom(func(a, b): return int(a.get("priority", 0)) > int(b.get("priority", 0)))
    var fallback := ""
    for ending in ordered:
        if ending.get("default", false):
            fallback = ending.get("id", "")
        if ending.has("trigger") and evaluate_condition(ending["trigger"]):
            return ending.get("id", "")
    return fallback if fallback != "" else "normal"

func evaluate_condition(cond: Dictionary) -> bool:
    var ctype: String = cond.get("type", "")
    if ctype == "and":
        for child in cond.get("conditions", []):
            if not evaluate_condition(child):
                return false
        return true
    if ctype == "or":
        for child in cond.get("conditions", []):
            if evaluate_condition(child):
                return true
        return false

    match ctype:
        "flag":
            return flags.get(cond.get("key", ""), false) == cond.get("value", true)
        "flag_count":
            var prefix: String = cond.get("prefix", "")
            var count := 0
            for key in flags:
                if str(key).begins_with(prefix) and flags[key]:
                    count += 1
            return count >= int(cond.get("min", 1))
        "stat":
            return _compare(int(stats.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "relation":
            return _compare(int(relationship_values.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "hint_count":
            var hint: String = cond.get("hint", "good")
            var n := 0
            for h in ending_hints:
                if h == hint:
                    n += 1
            return n >= int(cond.get("min", 1))
        "min_chapters":
            return completed_chapters.size() >= int(cond.get("value", 0))
    return false

func _compare(left: int, op: String, right: int) -> bool:
    match op:
        ">=":
            return left >= right
        "<=":
            return left <= right
        ">":
            return left > right
        "<":
            return left < right
        "==":
            return left == right
        "!=":
            return left != right
    return false
'''
        (project_path / "scripts" / "data_manager.gd").write_text(content, encoding="utf-8")

    def _write_audio_manager_script(self, project_path: Path) -> None:
        """音频层：bed 交叉淡化 + stinger + 程序化 SFX；无素材时整体静默。"""
        content = r'''## 音频管理器（由 Text2Game 生成）
##
## 层结构：bed（循环底噪，交叉淡化）+ stinger（一次性）+ sfx（程序化合成）。
## 三级兜底：目标 bed → 通用 fallback bed → 静音；任何缺失都不得报错。
## BGM 素材由 pi_mode/audio.py 生成的 plan.json 经 mrt-toolkit 预生成，
## 见 docs/IMPROVEMENTS.md §6。
extends Node
class_name AudioManager

var cues: Dictionary = {}
var enabled: bool = false
var bed_volume_db: float = -10.0
var sfx_volume_db: float = -20.0

var _bed_a: AudioStreamPlayer
var _bed_b: AudioStreamPlayer
var _active: AudioStreamPlayer
var _stinger: AudioStreamPlayer
var _sfx: AudioStreamPlayer
var _current_key: String = ""
var _sfx_streams: Dictionary = {}
var _extensions: Array = [".ogg", ".wav", ".opus", ".mp3"]

func _ready() -> void:
    cues = _load_json("res://data/audio.json")
    enabled = not cues.is_empty() and bool(cues.get("enabled", true))
    bed_volume_db = float(cues.get("bed_volume_db", -10.0))
    sfx_volume_db = float(cues.get("sfx_volume_db", -20.0))
    if cues.get("extensions", null) is Array:
        _extensions = cues["extensions"]

    _bed_a = _make_player(bed_volume_db)
    _bed_b = _make_player(bed_volume_db)
    _stinger = _make_player(-6.0)
    _sfx = _make_player(sfx_volume_db)
    _bed_a.finished.connect(_on_bed_finished.bind(_bed_a))
    _bed_b.finished.connect(_on_bed_finished.bind(_bed_b))
    _active = _bed_a

    # 程序化 SFX：不需要任何素材文件
    _sfx_streams["type"] = _make_tone(880.0, 0.03, 0.25, 60.0)
    _sfx_streams["click"] = _make_tone(520.0, 0.05, 0.35, 40.0)
    _sfx_streams["choice"] = _make_tone(660.0, 0.12, 0.45, 18.0)
    _sfx_streams["unlock"] = _make_tone(990.0, 0.18, 0.4, 12.0)

func _make_player(volume_db: float) -> AudioStreamPlayer:
    var p := AudioStreamPlayer.new()
    p.volume_db = volume_db
    add_child(p)
    return p

func _load_json(path: String) -> Dictionary:
    if not FileAccess.file_exists(path):
        return {}
    var file = FileAccess.open(path, FileAccess.READ)
    if file == null:
        return {}
    var json = JSON.new()
    if json.parse(file.get_as_text()) == OK and json.data is Dictionary:
        return json.data
    return {}

func _load_stream(res_path: String) -> AudioStream:
    if res_path == "" or res_path.ends_with("/"):
        return null
    if ResourceLoader.exists(res_path):
        var s = load(res_path)
        if s is AudioStream:
            return s
    if FileAccess.file_exists(res_path) and ClassDB.class_has_method("AudioStreamWAV", "load_from_file"):
        var w = AudioStreamWAV.load_from_file(res_path)
        if w != null:
            return w
    return null

func _cue_stream(entry) -> AudioStream:
    var stem := ""
    if entry is Dictionary:
        stem = str(entry.get("stem", entry.get("file", "")))
    elif entry is String:
        stem = entry
    if stem == "":
        return null

    var base := stem
    for ext in _extensions:
        if base.ends_with(str(ext)):
            base = base.substr(0, base.length() - str(ext).length())
            break
    for ext in _extensions:
        var stream := _load_stream("res://audio/" + base + str(ext))
        if stream != null:
            return stream
    return null

## 按章节切换 bed（章节 → cues.chapter_cues 映射）
func play_bed_for_chapter(chapter_id: String) -> void:
    if not enabled:
        return
    var key: String = str(cues.get("chapter_cues", {}).get(chapter_id, ""))
    play_bed(key)

func play_bed(key: String) -> void:
    if not enabled or key == "" or key == _current_key:
        return
    var stream := _cue_stream(cues.get("beds", {}).get(key, null))
    if stream == null:
        stream = _cue_stream(cues.get("fallback_bed", null))
    if stream == null:
        _current_key = key  # 记住，避免反复尝试；保持静音
        return

    _current_key = key
    var incoming := _bed_b if _active == _bed_a else _bed_a
    var outgoing := _active
    incoming.stream = stream
    incoming.volume_db = -45.0
    incoming.play()

    var tw := create_tween()
    tw.set_parallel(true)
    tw.tween_property(incoming, "volume_db", bed_volume_db, 1.8)
    if outgoing.playing:
        tw.tween_property(outgoing, "volume_db", -45.0, 1.8)
        tw.chain().tween_callback(outgoing.stop)
    _active = incoming

func _on_bed_finished(player: AudioStreamPlayer) -> void:
    if player == _active and player.stream != null:
        player.play()

## 一次性 stinger（结局等），同时对 bed 做 ducking
func play_stinger(key: String) -> void:
    if not enabled:
        return
    var stream := _cue_stream(cues.get("stingers", {}).get(key, null))
    if stream == null:
        return
    _stinger.stream = stream
    _stinger.play()
    if _active != null and _active.playing:
        var tw := create_tween()
        tw.tween_property(_active, "volume_db", bed_volume_db - 12.0, 0.4)
        tw.tween_interval(max(1.0, _stinger.stream.get_length() - 0.8))
        tw.tween_property(_active, "volume_db", bed_volume_db, 1.0)

func play_sfx(name: String) -> void:
    if not enabled:
        return
    var stream: AudioStream = _sfx_streams.get(name, null)
    if stream == null:
        return
    _sfx.stream = stream
    _sfx.play()

## 程序化合成一个带指数衰减的正弦音（16bit 单声道）
func _make_tone(freq: float, duration: float, volume: float, decay: float) -> AudioStreamWAV:
    var rate := 22050
    var count := int(duration * rate)
    var data := PackedByteArray()
    data.resize(count * 2)
    for i in count:
        var t := float(i) / float(rate)
        var sample := sin(TAU * freq * t) * exp(-decay * t) * volume
        data.encode_s16(i * 2, int(clamp(sample, -1.0, 1.0) * 32767.0))
    var stream := AudioStreamWAV.new()
    stream.format = AudioStreamWAV.FORMAT_16_BITS
    stream.mix_rate = rate
    stream.stereo = false
    stream.data = data
    return stream
'''
        (project_path / "scripts" / "audio_manager.gd").write_text(content, encoding="utf-8")

    def _write_game_scene_script(self, project_path: Path, story: Dict,
                                  characters: Dict, endings: Dict,
                                  analysis: Dict) -> None:
        """
        生成游戏场景脚本 - 视觉小说核心逻辑（完全数据驱动）。

        功能：
        1. 打字机效果与行类型（旁白/台词/内心/舞台指示）
        2. 选择支系统 + 状态变化（flags / stats / relations）+ 变化反馈
        3. 条件回响行（conditional_lines）
        4. 数据驱动的结局判定（trigger + priority）
        5. 知识碎片解锁提示
        6. 音频层（可选，无素材时静默）
        """
        content = r'''## 视觉小说游戏场景（由 Text2Game 生成，数据驱动）
extends Control

## ── 节点引用 ──
@onready var chapter_title = $StoryArea/ChapterTitle
@onready var text_box = $StoryArea/TextBox/MarginContainer/VBox/TextLabel
@onready var speaker_label = $StoryArea/TextBox/MarginContainer/VBox/SpeakerLabel
@onready var choice_container = $StoryArea/ChoiceContainer
@onready var choices_vbox = $StoryArea/ChoiceContainer/ChoicesVBox
@onready var knowledge_panel = $KnowledgePanel
@onready var knowledge_title = $KnowledgePanel/MarginContainer/VBox/KnowledgeTitle
@onready var knowledge_content = $KnowledgePanel/MarginContainer/VBox/KnowledgeContent
@onready var click_continue = $ClickContinue
@onready var typewriter_timer = $TypewriterTimer

## ── 游戏数据 ──
var story_data: Dictionary = {}
var characters_data: Dictionary = {}
var endings_data: Dictionary = {}
var knowledge_data: Array = []
var state_schema: Dictionary = {}

## ── 当前状态 ──
var current_chapter_id: String = ""
var current_lines: Array = []
var current_line_index: int = 0
var current_text: String = ""
var displayed_chars: int = 0
var is_typing: bool = false
var is_awaiting_choice: bool = false
var is_playing_branch: bool = false
var _is_ending_displayed: bool = false
var _is_showing_ending: bool = false

var flags: Dictionary = {}
var stats: Dictionary = {}
var relationship_values: Dictionary = {}
var ending_hints: Array = []
var choice_log: Array = []
var completed_chapters: Array = []
var unlocked_knowledge: Array = []

var audio: Node = null

## ── 初始化 ──
func _ready() -> void:
    _load_data()
    _init_state()
    typewriter_timer.timeout.connect(_on_typewriter_tick)
    click_continue.visible = true

    if ResourceLoader.exists("res://scripts/audio_manager.gd"):
        var audio_script = load("res://scripts/audio_manager.gd")
        if audio_script != null:
            audio = audio_script.new()
            add_child(audio)

    _start_prologue()

func _load_data() -> void:
    story_data = _load_json("res://data/story.json")
    characters_data = _load_json("res://data/characters.json")
    endings_data = _load_json("res://data/endings.json")
    var k = _load_json("res://data/knowledge.json")
    knowledge_data = k if k is Array else []
    state_schema = story_data.get("state", {})

func _load_json(path: String):
    var file = FileAccess.open(path, FileAccess.READ)
    if file:
        var json = JSON.new()
        if json.parse(file.get_as_text()) == OK:
            return json.data
    return {}

func _init_state() -> void:
    for f in state_schema.get("flags", []):
        flags[f.get("name", "")] = false
    for s in state_schema.get("stats", []):
        stats[s.get("name", "")] = int(s.get("initial", 0))
    for r in state_schema.get("relations", []):
        relationship_values[r.get("key", "")] = int(r.get("initial", 0))

## ── 游戏流程 ──
func _start_prologue() -> void:
    var prologue = story_data.get("prologue", {})
    _load_chapter(prologue, "prologue")
    _show_chapter_title_and_start(prologue.get("title", ""))

func _load_chapter(chapter: Dictionary, chapter_id: String) -> void:
    current_chapter_id = chapter_id
    current_lines = (chapter.get("lines", []) as Array).duplicate()

    # 条件回响行：之前的选择在这里被看见
    for block in chapter.get("conditional_lines", []):
        if _evaluate_condition(block.get("condition", {})):
            for line in block.get("lines", []):
                current_lines.append(line)

    current_line_index = 0
    _unlock_knowledge(chapter_id)
    if audio != null:
        audio.play_bed_for_chapter(chapter_id)

func _show_chapter_title_and_start(title: String) -> void:
    if title:
        chapter_title.text = title
        chapter_title.visible = true
        await get_tree().create_timer(1.5).timeout
        chapter_title.visible = false
    _show_current_line()

func _show_current_line() -> void:
    if current_line_index >= current_lines.size():
        _on_chapter_finished()
        return

    var line = current_lines[current_line_index]
    var speaker: String = line.get("speaker", "")
    var text: String = line.get("text", "")
    var effect: String = line.get("effect", "")
    var line_type: String = line.get("type", "")

    if effect == "chapter_title":
        chapter_title.text = text.replace("━━ ", "").replace(" ━━", "")
        chapter_title.visible = true
        await get_tree().create_timer(1.2).timeout
        chapter_title.visible = false
        current_line_index += 1
        _show_current_line()
        return

    if effect == "ending_title":
        _start_typewriter("[center][color=#E8D4B4]%s[/color][/center]" % text)
        return

    if speaker == "narrator" or speaker == "":
        speaker_label.visible = false
    else:
        speaker_label.text = speaker
        speaker_label.visible = true
        var char_data: Dictionary = characters_data.get(speaker, {})
        speaker_label.add_theme_color_override("font_color", Color.html(char_data.get("color", "#FFFFFF")))

    # 行类型表现：内心独白斜体、舞台指示灰字
    if line_type == "aside":
        _start_typewriter("[i]%s[/i]" % text)
    elif line_type == "stage":
        _start_typewriter("[color=#8A8A99][i]%s[/i][/color]" % text)
    else:
        _start_typewriter(text)

func _start_typewriter(text: String) -> void:
    current_text = text
    displayed_chars = 0
    is_typing = true
    text_box.text = ""
    click_continue.visible = false
    typewriter_timer.start()

func _on_typewriter_tick() -> void:
    if displayed_chars < current_text.length():
        displayed_chars += 1
        text_box.text = current_text.substr(0, displayed_chars)
        if audio != null and displayed_chars % 3 == 0:
            audio.play_sfx("type")
    else:
        typewriter_timer.stop()
        is_typing = false
        click_continue.visible = true

## ── 输入处理 ──
func _input(event: InputEvent) -> void:
    if is_awaiting_choice:
        return

    var advance := false
    if event is InputEventMouseButton and event.pressed:
        advance = true
    elif event is InputEventKey and event.pressed and not event.echo:
        if event.keycode == KEY_SPACE or event.keycode == KEY_ENTER:
            advance = true
    if not advance:
        return

    if _is_ending_displayed and not is_typing:
        get_tree().change_scene_to_file("res://scenes/main_menu.tscn")
        return

    if audio != null:
        audio.play_sfx("click")
    if is_typing:
        _skip_typewriter()
    else:
        _advance_line()

func _skip_typewriter() -> void:
    typewriter_timer.stop()
    is_typing = false
    text_box.text = current_text
    click_continue.visible = true

func _advance_line() -> void:
    current_line_index += 1
    _show_current_line()

## ── 章节完成 ──
func _on_chapter_finished() -> void:
    if _is_ending_displayed:
        return
    if _is_showing_ending:
        _on_ending_lines_finished()
        return
    if is_playing_branch:
        _on_branch_finished()
        return

    if current_chapter_id not in completed_chapters:
        completed_chapters.append(current_chapter_id)

    var chapter = _get_chapter_data(current_chapter_id)
    var choices = chapter.get("choices", [])
    if choices.size() > 0:
        _show_choices(choices)
    else:
        _go_to_next_chapter()

func _get_chapter_data(chapter_id: String) -> Dictionary:
    if chapter_id == "prologue":
        return story_data.get("prologue", {})
    elif chapter_id == "epilogue":
        return story_data.get("epilogue", {})
    for ch in story_data.get("chapters", []):
        if ch.get("id") == chapter_id:
            return ch
    return {}

## ── 选择系统 ──
func _show_choices(choices: Array) -> void:
    is_awaiting_choice = true
    choice_container.visible = true
    click_continue.visible = false

    for child in choices_vbox.get_children():
        child.queue_free()

    for i in range(choices.size()):
        var choice: Dictionary = choices[i]
        var btn := Button.new()
        btn.text = choice.get("text", "选择" + str(i + 1))
        btn.custom_minimum_size = Vector2(600, 40)
        btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
        btn.pressed.connect(_on_choice_made.bind(choice))
        choices_vbox.add_child(btn)

        var sub_text: String = choice.get("sub_text", "")
        if sub_text:
            var label := Label.new()
            label.text = "    " + sub_text
            label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
            label.add_theme_font_size_override("font_size", 13)
            label.add_theme_color_override("font_color", Color(0.6, 0.6, 0.7, 1))
            choices_vbox.add_child(label)

func _on_choice_made(choice: Dictionary) -> void:
    is_awaiting_choice = false
    choice_container.visible = false
    if audio != null:
        audio.play_sfx("choice")

    var consequences: Dictionary = choice.get("consequences", {})
    var feedback := _apply_consequences(consequences)

    choice_log.append({
        "chapter": current_chapter_id,
        "text": choice.get("text", ""),
    })

    var hint: String = choice.get("ending_hint", "none")
    if hint != "none":
        ending_hints.append(hint)

    var branch_lines: Array = choice.get("branch_lines", [])
    if branch_lines.size() > 0:
        _play_branch_lines(branch_lines, feedback)
    else:
        await _show_feedback(feedback)
        _go_to_next_chapter()

## 应用后果，返回可读的反馈文本
func _apply_consequences(consequences: Dictionary) -> String:
    var parts: Array = []

    for key in consequences.get("flags", {}):
        flags[key] = consequences["flags"][key]

    for key in consequences.get("stats", {}):
        var delta: int = int(consequences["stats"][key])
        var value: int = int(stats.get(key, 0)) + delta
        for s in state_schema.get("stats", []):
            if s.get("name", "") == key:
                value = max(value, int(s.get("min", value)))
                value = min(value, int(s.get("max", value)))
                parts.append("%s %+d" % [s.get("label", key), delta])
                break
        stats[key] = value

    for key in consequences.get("relationship_changes", {}):
        var delta: int = int(consequences["relationship_changes"][key])
        relationship_values[key] = int(relationship_values.get(key, 0)) + delta
        parts.append("%s %+d" % [str(key).replace("_", " → "), delta])

    return "　".join(parts)

func _show_feedback(text: String) -> void:
    if text == "":
        return
    chapter_title.text = text
    chapter_title.add_theme_color_override("font_color", Color(0.7, 0.9, 0.7, 1))
    chapter_title.visible = true
    await get_tree().create_timer(1.2).timeout
    chapter_title.visible = false
    chapter_title.add_theme_color_override("font_color", Color(0.9, 0.85, 0.7, 1))

## ── 分支剧情播放 ──
func _play_branch_lines(branch_lines: Array, feedback: String = "") -> void:
    is_playing_branch = true
    current_lines = branch_lines
    current_line_index = 0
    if feedback != "":
        await _show_feedback(feedback)
    _show_current_line()

func _on_branch_finished() -> void:
    is_playing_branch = false
    _go_to_next_chapter()

## ── 条件表达式 ──
func _evaluate_condition(cond: Dictionary) -> bool:
    var ctype: String = cond.get("type", "")
    if ctype == "and":
        for child in cond.get("conditions", []):
            if not _evaluate_condition(child):
                return false
        return true
    if ctype == "or":
        for child in cond.get("conditions", []):
            if _evaluate_condition(child):
                return true
        return false

    match ctype:
        "flag":
            return flags.get(cond.get("key", ""), false) == cond.get("value", true)
        "flag_count":
            var prefix: String = cond.get("prefix", "")
            var count := 0
            for key in flags:
                if str(key).begins_with(prefix) and flags[key]:
                    count += 1
            return count >= int(cond.get("min", 1))
        "stat":
            return _compare(int(stats.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "relation":
            return _compare(int(relationship_values.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "hint_count":
            var hint: String = cond.get("hint", "good")
            var n := 0
            for h in ending_hints:
                if h == hint:
                    n += 1
            return n >= int(cond.get("min", 1))
        "min_chapters":
            return completed_chapters.size() >= int(cond.get("value", 0))
    return false

func _compare(left: int, op: String, right: int) -> bool:
    match op:
        ">=":
            return left >= right
        "<=":
            return left <= right
        ">":
            return left > right
        "<":
            return left < right
        "==":
            return left == right
        "!=":
            return left != right
    return false

## ── 知识碎片 ──
func _unlock_knowledge(chapter_id: String) -> void:
    for item in knowledge_data:
        if item.get("unlock_condition", "") != chapter_id:
            continue
        var kid: String = item.get("id", "")
        if kid == "" or kid in unlocked_knowledge:
            continue
        unlocked_knowledge.append(kid)
        _show_knowledge(item)

func _show_knowledge(item: Dictionary) -> void:
    knowledge_title.text = item.get("title", "知识碎片")
    knowledge_content.text = item.get("content", "")
    knowledge_panel.visible = true
    if audio != null:
        audio.play_sfx("unlock")
    await get_tree().create_timer(3.0).timeout
    knowledge_panel.visible = false

## ── 章节导航 ──
func _go_to_next_chapter() -> void:
    var chapters = story_data.get("chapters", [])
    var current_order := -1

    for ch in chapters:
        if ch.get("id") == current_chapter_id:
            current_order = ch.get("order", 0)
            break

    for ch in chapters:
        if ch.get("order", 0) > current_order and ch.get("id") not in completed_chapters:
            _load_chapter(ch, ch.get("id", ""))
            _show_chapter_title_and_start(ch.get("title", ""))
            return

    _determine_ending()

## 数据驱动的结局判定：按 priority 从高到低，第一个命中的结局生效
func _determine_ending() -> void:
    var ordered: Array = endings_data.values()
    ordered.sort_custom(func(a, b): return int(a.get("priority", 0)) > int(b.get("priority", 0)))

    var ending_id := ""
    var fallback := ""
    for ending in ordered:
        if ending.get("default", false):
            fallback = ending.get("id", "")
        if ending.has("trigger") and _evaluate_condition(ending["trigger"]):
            ending_id = ending.get("id", "")
            break

    if ending_id == "":
        ending_id = fallback if fallback != "" else "normal"
    _show_ending(ending_id)

## ── 结局显示 ──
func _show_ending(ending_id: String) -> void:
    var ending: Dictionary = endings_data.get(ending_id, {})
    var ending_lines: Array = ending.get("lines", [])
    if ending_lines.is_empty():
        return

    if audio != null:
        audio.play_stinger(ending_id)

    current_lines = _build_choice_summary() + ending_lines
    current_line_index = 0
    _is_ending_displayed = false
    _is_showing_ending = true
    _show_current_line()

func _on_ending_lines_finished() -> void:
    _is_ending_displayed = true
    _is_showing_ending = false
    click_continue.text = "点击返回主菜单"
    click_continue.visible = true

## 命运回顾：由实际选择与状态生成，不使用任何硬编码文案
func _build_choice_summary() -> Array:
    var lines: Array = []
    lines.append({"speaker": "narrator", "text": "━━ 你的选择 ━━", "effect": "chapter_title"})

    for entry in choice_log:
        var chapter = _get_chapter_data(entry.get("chapter", ""))
        var title: String = chapter.get("title", entry.get("chapter", ""))
        lines.append({
            "type": "narration",
            "speaker": "narrator",
            "text": "%s —— 你选择了「%s」" % [title, entry.get("text", "")],
        })

    for s in state_schema.get("stats", []):
        var key: String = s.get("name", "")
        var value: int = int(stats.get(key, 0))
        if value != int(s.get("initial", 0)):
            lines.append({
                "type": "narration",
                "speaker": "narrator",
                "text": "%s：%+d" % [s.get("label", key), value - int(s.get("initial", 0))],
            })

    for key in relationship_values:
        var value: int = int(relationship_values[key])
        if value != 0:
            lines.append({
                "type": "narration",
                "speaker": "narrator",
                "text": "%s：%+d" % [str(key).replace("_", " → "), value],
            })

    lines.append({"type": "narration", "speaker": "narrator", "text": "最终结局……"})
    return lines
'''
        (project_path / "scripts" / "game_scene.gd").write_text(content, encoding="utf-8")

    # ──────────────────────────── 数据文件 ────────────────────────────
    def _write_data(self, project_path: Path, story: Dict, characters: Dict,
                    relationships: Dict, endings: Dict, knowledge: List[Dict],
                    analysis: Dict) -> None:
        data_dir = project_path / "data"
        data_dir.mkdir(exist_ok=True)

        self._write_json(data_dir / "story.json", story)
        self._write_json(data_dir / "characters.json", characters)
        self._write_json(data_dir / "relationships.json", relationships)
        self._write_json(data_dir / "endings.json", endings)
        self._write_json(data_dir / "knowledge.json", knowledge)
        self._write_json(data_dir / "world.json", analysis.get("world", {}))
        self._write_json(data_dir / "analysis_full.json", analysis)
        if self.state is not None:
            self._write_json(data_dir / "state.json", {
                "schema": self.state.to_json(),
                "warnings": list(dict.fromkeys(self.state.warnings)),
            })

    # ──────────────────────────── 音频 ────────────────────────────
    def _write_audio(self, project_path: Path, story: Dict, endings: Dict) -> None:
        """生成音频内容包计划（mrt-toolkit plan.json）与运行时 cues。

        只产出计划与映射，不生成音频本身；无素材时运行时静默降级。
        """
        try:
            from pi_mode.audio import build_audio_plan
        except Exception as e:  # 音频是可选增强，失败不影响游戏生成
            print(f"[VN] 音频计划生成跳过: {e}")
            return

        try:
            result = build_audio_plan(story, endings, project_path / "audio")
            self._write_json(project_path / "data" / "audio.json", result["cues"])
            print(f"[VN] 音频计划: {result['plan_path']} "
                  f"({result['bed_count']} bed / {result['stinger_count']} stinger)")
        except Exception as e:
            print(f"[VN] 音频计划生成失败（不影响游戏）: {e}")

    def _write_json(self, path: Path, data) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # ──────────────────────────── 工具方法 ────────────────────────────
    @staticmethod
    def _split_into_paragraphs(text: str, max_length: int = 150) -> List[str]:
        """将文本拆分为适合视觉小说显示的段落"""
        if not text:
            return []

        # 先按句号、感叹号、问号分割
        import re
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
