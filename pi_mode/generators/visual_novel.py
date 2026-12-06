#!/usr/bin/env python3
"""
视觉小说游戏生成器
基于分析结果生成完整的Godot视觉小说项目，利用LLM生成分支剧情
"""

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# 确保项目根目录在 sys.path 中（支持直接运行）
_PROJECT_ROOT = Path(__file__).parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# 导入共享基础模块
from pi_mode.generators.base import BaseGenerator, LLMClient
from pi_mode.story_state import StoryState, merge_state_changes, format_game_state
from pi_mode.generators.vn_templates import GAME_SCENE_GD, SAVE_MANAGER_GD
from pi_mode.design import build_design


# 媒体骨架（可选）：只做计划/绑定/降级，不发起任何生成
from pi_mode.media import compat as media_compat
from pi_mode.media.bind import build_bind as build_media_bind
from pi_mode.media.contracts import MediaPlan

_MEDIA_LAYER_SRC = Path(__file__).parent.parent / "media" / "runtime" / "t2g_media_layer.gd"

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
        self.design: Dict = {}
        self._media_plan_prompt: Optional[str] = None

    # ──────────────────────────── 主入口 ────────────────────────────
    def generate(self, analysis_file: str, output_name: Optional[str] = None,
                 use_llm: bool = True, with_media_plan: bool = False,
                 media_layer: str = "auto") -> str:
        """生成完整的视觉小说项目

        Args:
            with_media_plan: 是否调用 LLM 生成媒体计划（只出计划，不生产素材）
            media_layer: 可选媒体层注入模式 auto | off | force
        """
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

        # 设计中间层：谁在玩、能做什么、有什么筹码（docs/IMPROVEMENTS.md §3.1）
        self.design = build_design(analysis_data, outline)
        analysis_data["design"] = self.design
        print(f"[VN] 设计层: 动词 {', '.join(v['label'] for v in self.design['verbs'])}"
              f"；资源 {', '.join(r['label'] for r in self.design['resources']) or '无'}")

        # 状态契约：先声明后使用（docs/IMPROVEMENTS.md §2.1）
        self.state = StoryState.from_analysis(analysis_data, outline)
        self._adopt_design_resources()
        self._report_state_warnings()

        self._create_dirs(project_path)
        story = self._build_story(analysis_data, vn_features)
        characters = self._build_characters(analysis_data)
        relationships = self._build_relationships(analysis_data)
        endings = self._build_endings(analysis_data, story)
        knowledge = self._build_knowledge(analysis_data, story)

        # ── 媒体骨架：计划（可选）+ 绑定契约（总是）──
        media_plan = None
        media_bind = None
        if media_layer != "off" or with_media_plan:
            if with_media_plan:
                media_plan = self._generate_media_plan(analysis_data, story, endings)
            media_bind = self._build_media_bind(
                media_plan, story, characters, endings, project_path
            )

        self._write_project_godot(project_path, analysis_data)
        self._write_data(project_path, story, characters, relationships, endings,
                         knowledge, analysis_data, media_plan, media_bind)
        self._write_scenes(project_path)
        self._write_scripts(project_path, story, characters, endings, analysis_data)
        self._write_audio(project_path, story, endings)
        self._write_assets(project_path, story, characters)
        self._write_media_layer(project_path, media_layer)
        self._run_qa(project_path, story, endings)

        self._report_state_warnings()
        print(f"[VN] OK 生成完成: {project_path}")
        return str(project_path)

    def _adopt_design_resources(self) -> None:
        """把设计层推断的资源补进状态契约（没有声明 stats 时才补，避免冲突）。"""
        if self.state is None or not self.design:
            return
        for res in self.design.get("resources", []):
            name = res.get("name")
            if not name or name in self.state.stats:
                continue
            self.state.stats[name] = {
                "label": res.get("label", name),
                "description": res.get("description", ""),
                "initial": int(res.get("initial", 0)),
                "min": int(res.get("min", -5)),
                "max": int(res.get("max", 5)),
            }

    def _run_qa(self, project_path: Path, story: Dict, endings: Dict) -> None:
        """生成后跑质量闸门：悬空 flag、结局可达性、换词式分支等。"""
        try:
            from pi_mode.qa import audit, format_report
        except Exception as e:  # QA 是增强项，不能阻断生成
            print(f"[VN] QA 跳过: {e}")
            return
        try:
            report = audit(story, endings, self.state)
            self._write_json(project_path / "data" / "qa.json", report)
            print("[VN] 质量检查:")
            for line in format_report(report).splitlines():
                print(f"    {line}")
        except Exception as e:
            print(f"[VN] QA 执行失败（不影响产物）: {e}")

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
    def _template_echoes(prev_chapter: Dict, order: int) -> List[Dict]:
        """模板模式的回响：把上一章每个选择的 flag 变成一段条件文本。

        这样 flag 不再是"只写不读"（QA 会检查这一点），玩家也能看到选择被记住。
        """
        blocks: List[Dict] = []
        for choice in (prev_chapter.get("choices") or [])[:2]:
            flags = list(((choice.get("consequences") or {}).get("flags") or {}).keys())
            if not flags:
                continue
            text = str(choice.get("text", ""))
            sub = str(choice.get("sub_text", ""))
            echo = f"上回你选择了「{text}」"
            if sub:
                echo += f"——{sub}"
            echo += "。这件事，还没有过去。"
            blocks.append({
                "condition": {"type": "flag", "key": flags[0], "value": True},
                "note": f"回应第{order - 1}章的选择「{text}」",
                "lines": [{"type": "narration", "speaker": "narrator", "text": echo}],
            })
        return blocks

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
                   "resources/images", "resources/music", "resources/sounds",
                   "resources/video"]:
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
                "location": event.get("location", ""),
                "time": event.get("time", ""),
                "tension": event.get("tension", 0),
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
                    characters, i, events, state=state,
                    verbs=self.design.get("verbs", []),
                    resources=self.design.get("resources", []),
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

            # 模板模式的条件回响：上一章的选择在本章被看见
            # （LLM 模式下由 conditional_lines 承担同一职责）
            if not chapter["conditional_lines"] and i > 0:
                chapter["conditional_lines"] = self._template_echoes(
                    chapters[i - 1] if chapters else {}, order
                )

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

        locations = []
        for ch in chapters:
            loc = ch.get("location", "")
            if loc and loc not in locations:
                locations.append(loc)

        story = {
            "title": world.get("name", "视觉小说"),
            "description": world.get("description", ""),
            "locations": locations,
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
        present = event.get("present") or event_chars
        location = event.get("location", "")
        scene_time = event.get("time", "")
        tension = event.get("tension")
        source_quote = event.get("source_quote", "")

        # 章节标题卡
        lines.append({"speaker": "narrator", "text": f"━━ {title} ━━", "effect": "chapter_title"})

        # 场景头（地点/时间/在场）：让玩家先"站进"这个场面
        scene_head = []
        if location:
            scene_head.append(location)
        if scene_time:
            scene_head.append(scene_time)
        if scene_head:
            lines.append({
                "type": "stage", "speaker": "narrator",
                "text": " · ".join(scene_head),
            })

        # 将描述拆分为段落，作为旁白
        desc_paragraphs = self._split_into_paragraphs(desc)
        for para in desc_paragraphs:
            lines.append({"type": "narration", "speaker": "narrator", "text": para})

        # 原文原句：保真与文风锚点（避免整章都是分析摘要）
        if source_quote and source_quote not in desc:
            lines.append({"type": "narration", "speaker": "narrator", "text": f"「{source_quote}」"})

        # 在场角色（舞台指示）
        if present:
            lines.append({
                "type": "stage",
                "speaker": "narrator",
                "text": "在场：" + "、".join(present[:4]),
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
                                   state: Optional[StoryState] = None,
                                   verbs: Optional[List[Dict]] = None,
                                   resources: Optional[List[Dict]] = None) -> List[Dict]:
        """
        模板模式下的选择支（无 LLM 时使用）。

        优先用设计层的**动词**生成选择（辩白/隐忍/讨价…），每个动词自带 gain/cost，
        让选项是"代价不同"而不是"善恶不同"；没有动词时退回冲突/关系启发式。
        （docs/IMPROVEMENTS.md §3.1、§4.3）
        """
        choices: List[Dict] = []
        event_chars = [c for c in event.get("characters", []) if c]
        order = event.get("order", event_idx + 1)
        tag = f"ch{order:02d}"
        resources = resources or []

        def resource_for(tags: List[str]) -> Optional[Dict]:
            wanted = {
                "resource": ("money", "钱"),
                "face": ("face", "体面"),
                "relationship": ("trust", "信任"),
                "clue": ("hope", "心气"),
                "voice": ("face", "体面"),
                "silence": ("face", "体面"),
                "exit": ("health", "身体"),
            }.get(tags[0] if tags else "", ())
            for res in resources:
                if res.get("name") in wanted or res.get("label") in wanted:
                    return res
            return resources[0] if resources else None

        hint_by_tag = {"voice": "good", "reveal": "good", "clue": "good",
                       "silence": "bad", "cover": "bad", "exit": "bad"}
        hint_by_tone = {"assertive": "good", "yielding": "bad"}

        # 1) 用动词生成 2 个选项（按章节轮换，避免每章都是同一对）
        if verbs:
            assertive = [v for v in verbs if v.get("tone") == "assertive"]
            yielding = [v for v in verbs if v.get("tone") == "yielding"]
            neutral = [v for v in verbs if v.get("tone") == "neutral"]
            picked: List[Dict] = []
            if assertive and yielding:
                picked = [assertive[event_idx % len(assertive)], yielding[event_idx % len(yielding)]]
            elif assertive:
                picked = [assertive[event_idx % len(assertive)],
                          (neutral or yielding or assertive)[event_idx % max(1, len(neutral or yielding or assertive))]]
            elif yielding:
                picked = [yielding[event_idx % len(yielding)],
                          (neutral or assertive or yielding)[event_idx % max(1, len(neutral or assertive or yielding))]]
            else:
                picked = [verbs[event_idx % len(verbs)], verbs[(event_idx + 1) % len(verbs)]]
            seen = set()
            for verb in picked:
                vid = verb.get("id", "v")
                if vid in seen:
                    continue
                seen.add(vid)
                cons: Dict = {"flags": {f"{tag}_{vid}": True}, "stats": {}, "relationship_changes": {}}
                hint = hint_by_tone.get(verb.get("tone"), hint_by_tag.get((verb.get("tags") or [""])[0], "normal"))
                if hint == "normal" and len(choices) % 2 == 1:
                    hint = "bad" if choices and choices[0].get("ending_hint") == "good" else "good"
                res = resource_for(verb.get("tags") or [])
                if res:
                    delta = 1 if hint == "good" else -1
                    cons["stats"][res["name"]] = cons["stats"].get(res["name"], 0) + delta
                if event_chars and (verb.get("tags") or [""])[0] in ("voice", "relationship", "clue"):
                    # 说话类选择会影响与在场首个角色的关系
                    key = None
                    for rel in relationships:
                        if rel.get("from") in event_chars and rel.get("to") in event_chars:
                            key = f"{rel.get('from')}_{rel.get('to')}"
                            break
                    if key:
                        cons["relationship_changes"][key] = 1
                choices.append({
                    "id": f"{tag}_{vid}",
                    "text": verb.get("label", vid),
                    "sub_text": f"{verb.get('gain', '')}；但{verb.get('cost', '')}",
                    "consequences": cons,
                    "ending_hint": hint,
                })

        # 2) 没有动词可用：基于冲突（代价不同，而非善恶）
        if len(choices) < 2:
            for conflict in conflicts:
                desc = conflict.get("description", "")
                ctype = conflict.get("type", "困境")
                if event_chars and not any(c in desc for c in event_chars):
                    continue
                choices.append({
                    "id": f"{tag}_face",
                    "text": f"直面「{ctype}」",
                    "sub_text": "承担后果，也不退让",
                    "consequences": {"flags": {f"{tag}_faced": True}, "stats": {}, "relationship_changes": {}},
                    "ending_hint": "good",
                })
                choices.append({
                    "id": f"{tag}_avoid",
                    "text": "避开锋芒",
                    "sub_text": "先把眼前这一关过去",
                    "consequences": {"flags": {f"{tag}_avoided": True}, "stats": {}, "relationship_changes": {}},
                    "ending_hint": "bad",
                })
                break

        # 3) 没有冲突：基于真实关系（key 来自 relationships）
        if len(choices) < 2:
            for rel in relationships:
                a, b = rel.get("from", ""), rel.get("to", "")
                if not a or not b or not (a in event_chars or b in event_chars):
                    continue
                key = f"{a}_{b}"
                hint = str(rel.get("description", ""))[:24]
                choices.append({
                    "id": f"{tag}_lean",
                    "text": f"向{a}靠拢",
                    "sub_text": hint or "把话说开",
                    "consequences": {"relationship_changes": {key: 1}, "flags": {f"{tag}_leaned": True}, "stats": {}},
                    "ending_hint": "normal",
                })
                choices.append({
                    "id": f"{tag}_distance",
                    "text": f"与{a}保持距离",
                    "sub_text": "不把话说死",
                    "consequences": {"relationship_changes": {key: -1}, "flags": {f"{tag}_distanced": True}, "stats": {}},
                    "ending_hint": "normal",
                })
                break

        # 4) 兜底：继续前行
        if not choices:
            choices.append({
                "id": f"{tag}_continue",
                "text": "继续前行",
                "sub_text": "故事继续发展……",
                "consequences": {"flags": {f"{tag}_done": True}, "stats": {}, "relationship_changes": {}},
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
        # 多数决阈值：需要"多数章节"都偏向同一方向才判定 good/bad，
        # 混合走向落到 normal——否则 normal 恒不可达（QA 会报出来）
        threshold = max(2, -(-int(choice_chapters * 7) // 10))  # ceil(0.7 * n)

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
        (project_path / "scripts" / "save_manager.gd").write_text(SAVE_MANAGER_GD, encoding="utf-8")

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
    # 没跑 --import 时没有导入产物，按原始文件解流兜底
    # （导出 exe 时导入产物一定在包里，走的是上面的正常路径，这条兜底用不到）
    if FileAccess.file_exists(res_path):
        # 这些静态加载器同样不认 res://，必须先转绝对路径
        var abs_path := ProjectSettings.globalize_path(res_path)
        if res_path.ends_with(".ogg") and ClassDB.class_has_method("AudioStreamOggVorbis", "load_from_file"):
            var o: AudioStream = AudioStreamOggVorbis.load_from_file(abs_path)
            if o != null:
                return o
        if res_path.ends_with(".mp3") and ClassDB.class_has_method("AudioStreamMP3", "load_from_file"):
            var m: AudioStream = AudioStreamMP3.load_from_file(abs_path)
            if m != null:
                return m
        if ClassDB.class_has_method("AudioStreamWAV", "load_from_file"):
            var w: AudioStream = AudioStreamWAV.load_from_file(abs_path)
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
        写出游戏场景脚本（模板见 pi_mode/generators/vn_templates.py）。

        脚本完全数据驱动：状态、条件、结局都从 res://data/*.json 读取，
        模板里不含任何特定作品的内容。
        """
        (project_path / "scripts" / "game_scene.gd").write_text(GAME_SCENE_GD, encoding="utf-8")

    # ──────────────────────────── 数据文件 ────────────────────────────
    def _write_data(self, project_path: Path, story: Dict, characters: Dict,
                    relationships: Dict, endings: Dict, knowledge: List[Dict],
                    analysis: Dict, media_plan: Optional[Dict] = None,
                    media_bind: Optional[Dict] = None) -> None:
        data_dir = project_path / "data"
        data_dir.mkdir(exist_ok=True)

        self._write_json(data_dir / "story.json", story)
        self._write_json(data_dir / "characters.json", characters)
        self._write_json(data_dir / "relationships.json", relationships)
        self._write_json(data_dir / "endings.json", endings)
        self._write_json(data_dir / "knowledge.json", knowledge)
        self._write_json(data_dir / "world.json", analysis.get("world", {}))
        self._write_json(data_dir / "analysis_full.json", analysis)
        if self.design:
            self._write_json(data_dir / "design.json", self.design)
        if self.state is not None:
            self._write_json(data_dir / "state.json", {
                "schema": self.state.to_json(),
                "warnings": list(dict.fromkeys(self.state.warnings)),
            })

        # 媒体骨架：计划（仅有 LLM 计划时）+ 绑定契约（运行时唯一数据源）
        if media_plan is not None:
            self._write_json(data_dir / "media_plan.json", media_plan)
        if media_bind is not None:
            self._write_json(data_dir / "media_bind.json", media_bind)

    # ──────────────────────────── 素材清单 ────────────────────────────
    def _write_assets(self, project_path: Path, story: Dict, characters: Dict) -> None:
        """写出 assets/manifest.json（需要哪些图、命名约定、生成 prompt）。

        只描述，不生产；缺素材时运行时用色块/剪影占位。
        """
        try:
            from pi_mode.assets import write_manifest
        except Exception as e:
            print(f"[VN] 素材清单跳过: {e}")
            return
        try:
            path = write_manifest(project_path, story, characters, self.design)
            manifest = json.loads(Path(path).read_text(encoding="utf-8"))
            s = manifest["summary"]
            print(f"[VN] 素材清单: {path}（背景 {s['backgrounds']} · 立绘 {s['portraits']}，全部可选）")
        except Exception as e:
            print(f"[VN] 素材清单生成失败（不影响游戏）: {e}")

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

    # ══════════════════════════════════════════════════════════════════
    #  媒体骨架（可选）：只出计划 / 绑定 / 降级层，不发起任何生成
    # ══════════════════════════════════════════════════════════════════
    def _build_media_summary(self, analysis: Dict, story: Dict, endings: Dict) -> Dict:
        """构建喂给媒体计划提示词的精简输入（不发送完整原文）"""
        chapters = []
        for ch in story.get("chapters", []) or []:
            if not isinstance(ch, dict):
                continue
            chapters.append({
                "id": ch.get("id"),
                "title": ch.get("title"),
                "location": ch.get("location", ""),
                "atmosphere": ch.get("atmosphere", ""),
                "has_choices": bool(ch.get("choices")),
            })

        def _edge(key: str) -> Dict:
            node = story.get(key)
            if not isinstance(node, dict):
                return {}
            return {"id": node.get("id", key), "title": node.get("title", "")}

        chars = []
        for c in (analysis.get("characters") or [])[:6]:
            if not isinstance(c, dict):
                continue
            chars.append({
                "name": c.get("name"),
                "role": c.get("role"),
                "traits": (c.get("traits") or [])[:4],
            })

        ending_list = []
        if isinstance(endings, dict):
            for eid, e in endings.items():
                if not isinstance(e, dict):
                    continue
                ending_list.append({
                    "id": eid,
                    "title": e.get("title", ""),
                    "description": str(e.get("description", ""))[:80],
                })

        return {
            "world": analysis.get("world", {}),
            "characters": chars,
            "themes": analysis.get("themes", []),
            "atmosphere": analysis.get("atmosphere", ""),
            "prologue": _edge("prologue"),
            "chapters": chapters,
            "epilogue": _edge("epilogue"),
            "endings": ending_list,
        }

    def _generate_media_plan(self, analysis: Dict, story: Dict,
                             endings: Dict) -> Optional[Dict]:
        """L1：调用 LLM 生成媒体计划（只出计划，不生产素材）

        任何失败都返回 None —— 运行时回退到色块 / 剪影 / 静音。
        """
        if not self.llm or not self.llm.check_available():
            print("  [Media] LLM 不可用，跳过媒体计划（运行时走色块/剪影兜底）")
            return None

        prompt_tpl = self._load_prompt("media_plan.txt")
        if not prompt_tpl:
            print("  [Media] 未找到 prompts/media_plan.txt，跳过媒体计划")
            return None
        self._media_plan_prompt = prompt_tpl

        summary = self._build_media_summary(analysis, story, endings)
        cache_key = self.cache.get_cache_key(summary, prefix="media_plan")
        cached = self.cache.load_from_cache(cache_key)
        if cached:
            return cached

        prompt = prompt_tpl.format(text=json.dumps(summary, ensure_ascii=False, indent=2))
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "请基于以上故事数据，输出媒体计划 JSON。"},
        ]

        print("  [Media] 生成媒体计划...")
        max_retries = self.llm.max_retries if self.llm else 3
        for attempt in range(max_retries):
            if attempt > 0:
                time.sleep(2 * attempt)
            try:
                response = self.llm.chat_completion(messages)
            except Exception as e:
                print(f"  [Media] 媒体计划生成异常: {e}")
                continue
            if not response or not response.get("choices"):
                continue

            content = response["choices"][0]["message"]["content"]
            parsed = self._parse_llm_json(content)
            plan = MediaPlan.from_dict(parsed) if parsed else None
            if plan is None or not plan.items:
                continue

            data = plan.to_dict()
            self.cache.save_to_cache(cache_key, data, preview=data.get("style", ""))
            print(f"  [Media] OK 媒体计划: {len(plan.items)} 项 / tier={plan.tier}")
            return data

        print("  [Media] 媒体计划生成失败，回退到色块/剪影兜底")
        return None

    def _build_media_bind(self, media_plan: Optional[Dict], story: Dict,
                          characters: Dict, endings: Dict,
                          project_path: Path) -> Dict:
        """生成 data/media_bind.json（运行时唯一契约；存完整 res:// 路径）"""
        caps = media_compat.detect(project_path)
        plan = None
        if media_plan:
            plan = MediaPlan.from_dict(media_plan, source=str(media_plan.get("source", "llm")))
        return build_media_bind(
            plan,
            story=story,
            characters=characters,
            endings=endings,
            project_path=project_path,
            caps=caps,
        )

    def _write_media_layer(self, project_path: Path, mode: str = "auto") -> None:
        """注入可选媒体层（autoload）；存在外部实现时让路，不覆盖"""
        caps = media_compat.detect(project_path)
        allowed, reason = media_compat.media_layer_allowed(project_path, caps, mode)
        if not allowed:
            print(f"  [Media] 跳过媒体层注入: {reason}")
            return
        if not _MEDIA_LAYER_SRC.exists():
            print("  [Media] 未找到运行时媒体层模板，跳过注入")
            return

        dst = project_path / "scripts" / media_compat.OUR_LAYER_SCRIPT
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(_MEDIA_LAYER_SRC.read_text(encoding="utf-8"), encoding="utf-8")
        self._inject_autoload(project_path)
        print(f"  [Media] 已注入可选媒体层: scripts/{media_compat.OUR_LAYER_SCRIPT}"
              f"（autoload: {media_compat.OUR_AUTOLOAD}）")

    def _inject_autoload(self, project_path: Path) -> None:
        """把媒体层注册为 autoload（已有 [autoload] 段则插入，不覆盖已有条目）"""
        pg = project_path / "project.godot"
        if not pg.exists():
            return
        entry = f'{media_compat.OUR_AUTOLOAD}="*res://scripts/{media_compat.OUR_LAYER_SCRIPT}"'
        lines = pg.read_text(encoding="utf-8").splitlines()
        out: List[str] = []
        inserted = False
        for line in lines:
            out.append(line)
            if line.strip() == "[autoload]" and not inserted:
                out.append("")
                out.append(entry)
                inserted = True
        if not inserted:
            if out and out[-1].strip() != "":
                out.append("")
            out.extend(["[autoload]", "", entry])
        pg.write_text("\n".join(out) + "\n", encoding="utf-8")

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
