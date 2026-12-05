#!/usr/bin/env python3
"""
改进项回归测试（对应 docs/IMPROVEMENTS.md §9 落地清单）

覆盖：
1. StoryState 状态契约（声明/校验/归一/丢弃）
2. 条件表达式校验
3. VN 生成：无 goal 伪台词、选项文本来自规划、结局带 trigger、知识解锁不越界、音频计划
4. Twine 生成：链接 setter、Ending_Router、状态初值、flag 按章前缀、结局主角
5. compile_twee 运行时：链接 setter 解析、[if]/[else] 块求值
6. 生成物不残留特定作品词汇（《骆驼祥子》）

运行：python test_improvements.py
"""

import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

TMP = Path("test_improvements_output")


def _analysis() -> dict:
    return {
        "source_file": "demo.txt",
        "analysis": {
            "world": {"name": "鲁镇", "era": "清末", "location": "酒店",
                      "rules": "阶层与金钱", "description": "市井切片"},
            "characters": [
                {"name": "孔乙己", "role": "穷书生", "traits": ["清贫"],
                 "background": "考不中的读书人", "goal": "保全体面"},
                {"name": "掌柜", "role": "店主", "traits": ["世故"],
                 "background": "算得清账", "goal": "不失本钱"},
            ],
            "relationships": [
                {"from": "孔乙己", "to": "掌柜", "type": "赊账", "description": "欠了十九个钱"},
            ],
            "events": [
                {"order": 1, "title": "柜台前", "description": "掌柜把铜钱排在柜台上。",
                 "characters": ["孔乙己", "掌柜"], "consequences": "众人看着"},
                {"order": 2, "title": "笑声里", "description": "短衣帮又笑了一阵。",
                 "characters": ["孔乙己"], "consequences": "他低下头"},
                {"order": 3, "title": "门槛外", "description": "再没人问他茴字怎么写。",
                 "characters": ["孔乙己"], "consequences": "他不再来"},
            ],
            "conflicts": [{"type": "体面与生存", "description": "孔乙己与掌柜的账目争执"}],
            "themes": ["体面", "生存"],
            "atmosphere": "压抑",
        },
        "recommended_types": [{"type": "visual_novel", "features": ["分支剧情"]}],
    }


def _write_analysis() -> Path:
    TMP.mkdir(parents=True, exist_ok=True)
    p = TMP / "analysis.json"
    p.write_text(json.dumps(_analysis(), ensure_ascii=False), encoding="utf-8")
    return p


# ── 1. 状态契约 ────────────────────────────────────────────────

def test_state_declare_and_clean() -> bool:
    from pi_mode.story_state import StoryState

    analysis = _analysis()["analysis"]
    outline = {"state_vars": {
        "flags": [{"name": "kept_job", "description": "保住差事"}],
        "stats": [{"name": "face", "label": "体面", "initial": 0, "min": -3, "max": 3}],
    }}
    st = StoryState.from_analysis(analysis, outline)

    assert "kept_job" in st.flags
    assert st.stats["face"]["label"] == "体面"
    assert "孔乙己_掌柜" in st.relations

    cleaned = st.clean_consequences({
        "flags": {"kept_job": True, "not_declared": True},
        "stats": {"face": -1, "unknown_stat": 2},
        "relationship_changes": {"孔乙己_掌柜": -1, "孔乙己_society": 1, "掌柜_孔乙己": 2},
    }, context="test")

    assert cleaned["flags"] == {"kept_job": True}, cleaned
    assert cleaned["stats"] == {"face": -1}, cleaned
    # 方向归一：掌柜_孔乙己 -> 孔乙己_掌柜；抽象端点被丢弃
    assert cleaned["relationship_changes"] == {"孔乙己_掌柜": 1}, cleaned
    assert any("not_declared" in w for w in st.warnings)
    assert any("unknown_stat" in w for w in st.warnings)
    assert any("抽象概念" in w for w in st.warnings)
    assert any("方向已归一" in w for w in st.warnings)

    print("  [OK] 声明/校验/归一/丢弃 正确")
    return True


def test_state_condition_validation() -> bool:
    from pi_mode.story_state import StoryState

    st = StoryState.from_analysis(_analysis()["analysis"], {"state_vars": {
        "flags": [{"name": "kept_job", "description": ""}],
        "stats": [{"name": "face", "label": "体面"}],
    }})

    ok = st.clean_condition({"type": "stat", "key": "face", "op": ">=", "value": 1}, "t")
    assert ok == {"type": "stat", "key": "face", "op": ">=", "value": 1}

    assert st.clean_condition({"type": "stat", "key": "nope", "op": ">=", "value": 1}) is None
    assert st.clean_condition({"type": "flag", "key": "nope", "value": True}) is None
    assert st.clean_condition({"type": "unknown"}) is None

    nested = st.clean_condition({"type": "and", "conditions": [
        {"type": "flag", "key": "kept_job"},
        {"type": "stat", "key": "face", "op": "<=", "value": -1},
    ]})
    assert nested and len(nested["conditions"]) == 2

    print("  [OK] 条件表达式校验正确")
    return True


# ── 2. VN 生成 ─────────────────────────────────────────────────

def test_vn_generation() -> bool:
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    analysis_file = _write_analysis()
    gen = VisualNovelGenerator(str(TMP))
    path = Path(gen.generate(str(analysis_file), "demo_vn", use_llm=False))
    data = path / "data"
    story = json.loads((data / "story.json").read_text(encoding="utf-8"))

    # 章节结构
    assert story["chapters"], "应有章节"
    ch = story["chapters"][0]
    assert ch["choices"], "应有选择"
    assert "conditional_lines" in ch

    # 禁止把 goal/background 当台词
    for chapter in story["chapters"]:
        for line in chapter["lines"]:
            if line.get("speaker") not in (None, "", "narrator"):
                raise AssertionError(f"模板模式不应产出角色台词: {line}")
    for chapter in story["chapters"]:
        for choice in chapter["choices"]:
            for line in choice.get("branch_lines", []):
                assert line.get("speaker") in (None, "", "narrator"), line

    # 结局：必须有 trigger / priority / default
    endings = json.loads((data / "endings.json").read_text(encoding="utf-8"))
    assert {"good", "normal", "bad"} <= set(endings)
    assert "trigger" in endings["good"] and "trigger" in endings["bad"]
    assert endings["normal"].get("default") is True
    assert all("priority" in e for e in endings.values())

    # 知识碎片解锁条件必须指向真实存在的章节
    ids = {c["id"] for c in story["chapters"]} | {"prologue"}
    knowledge = json.loads((data / "knowledge.json").read_text(encoding="utf-8"))
    for item in knowledge:
        assert item["unlock_condition"] in ids, item

    # 状态表 + 音频
    state = json.loads((data / "state.json").read_text(encoding="utf-8"))
    assert state["schema"]["flags"], "模板模式也应声明 flag"
    audio = json.loads((data / "audio.json").read_text(encoding="utf-8"))
    assert audio["chapter_cues"], "应有章节 → bed 映射"
    assert (path / "audio" / "plan.json").exists()
    plan = json.loads((path / "audio" / "plan.json").read_text(encoding="utf-8"))
    assert plan["model"] == "mrt2_small"
    assert all("prompt" in i and "duration_s" in i for i in plan["items"])

    # 生成物不得残留特定作品词汇
    for name in ("game_scene.gd", "data_manager.gd", "audio_manager.gd"):
        text = (path / "scripts" / name).read_text(encoding="utf-8")
        for banned in ("fuzi", "祥子", "huniu", "虎妞", "阮明"):
            assert banned not in text, f"{name} 残留硬编码: {banned}"

    game_scene = (path / "scripts" / "game_scene.gd").read_text(encoding="utf-8")
    assert "print(" not in game_scene, "生成脚本不应保留调试 print"
    assert "hope_flags" not in game_scene, "结局判定不应硬编码 flag 名单"
    assert "_evaluate_condition" in game_scene

    print("  [OK] VN 生成：结构/结局 trigger/知识解锁/音频/无硬编码 正确")
    return True


# ── 3. Twine 生成 ──────────────────────────────────────────────

def test_twine_generation() -> bool:
    from pi_mode.generators.twine import TwineGenerator

    analysis_file = _write_analysis()
    gen = TwineGenerator(str(TMP))
    path = Path(gen.generate(str(analysis_file), "demo_twine", use_llm=False))
    twee = next(path.glob("*.twee")).read_text(encoding="utf-8")

    assert ":: Ending_Router" in twee
    assert "[if bad_count >=" in twee and "[else]" in twee
    assert re.search(r"\[\[[^\]]+->Chapter_\d+\]\[.*set\('ch\d+_", twee), "选择链接必须带 setter"
    assert "good_count: 0" in twee, "Start 段落应声明状态初值"
    # 不再输出永远为 0 的占位
    assert "{story.state.get('good_count', 0)}" in twee
    print("  [OK] Twine：setter 链接/结局路由/状态初值 正确")
    return True


# ── 4. 编译产物运行时 ──────────────────────────────────────────

def test_twine_flag_namespacing() -> bool:
    """LLM 每章都会输出同名 flag（choice_a_flag）；必须按章加前缀。

    否则前一章置 true 后，后续章节的 [if] 回响会被旧选择反复触发。
    """
    import json as _json
    from pi_mode.generators.base import CacheManager
    from pi_mode.generators.twine import TwineGenerator

    class FakeLLM:
        max_retries = 1
        def check_available(self):
            return True
        def chat_completion(self, messages, response_format=None):
            payload = {
                "title": "章",
                "narrative": "正文",
                "choices": [
                    {"id": "a", "text": "选 A", "hint": "", "flag": "choice_a_flag", "ending_bias": "good"},
                    {"id": "b", "text": "选 B", "hint": "", "flag": "choice_b_flag", "ending_bias": "bad"},
                ],
                "echoes": [],
            }
            return {"choices": [{"message": {"content": _json.dumps(payload, ensure_ascii=False)}}]}

    gen = TwineGenerator(str(TMP / "twine_flags"))
    gen.cache = CacheManager(TMP / "twine_flags_cache")
    gen.llm = FakeLLM()
    gen._branch_prompt = "{event}{characters_info}{conflicts}{relationships}{prev_event}{next_event}{available_flags}"

    introduced = {}
    events = _analysis()["analysis"]["events"]
    ch1 = gen._generate_branches_with_llm(events[0], 0, events, {}, {}, [], [], None, events[1], introduced, {})
    ch1_flags = [c["flag"] for c in ch1["choices"]]
    assert ch1_flags == ["ch01_choice_a_flag", "ch01_choice_b_flag"], ch1_flags
    prev_flags = {}
    for c in ch1["choices"]:
        introduced[c["flag"]] = c["text"]
        prev_flags[c["flag"]] = c["text"]

    intro_snapshot = list(introduced)
    ch2 = gen._generate_branches_with_llm(events[1], 1, events, {}, {}, [], [], events[0], events[2], introduced, prev_flags)
    ch2_flags = [c["flag"] for c in ch2["choices"]]
    assert ch2_flags == ["ch02_choice_a_flag", "ch02_choice_b_flag"], ch2_flags
    assert intro_snapshot == ch1_flags, "第一章应先登记前缀后的 flag，供后续章回响引用"
    print("  [OK] Twine：LLM 分支 flag 按章加前缀，回响只引用已引入的 flag")
    return True


def test_twine_echo_coverage() -> bool:
    """每个上一章 flag 都必须被本章读到；LLM 漏掉时要有兜底回响。"""
    import json as _json
    from pi_mode.generators.base import CacheManager
    from pi_mode.generators.twine import TwineGenerator

    class EchoLLM:
        max_retries = 1
        def __init__(self, echoes):
            self.echoes = echoes
        def check_available(self):
            return True
        def chat_completion(self, messages, response_format=None):
            payload = {
                "title": "章",
                "narrative": "正文",
                "choices": [
                    {"id": "a", "text": "选 A", "flag": "choice_a_flag", "ending_bias": "good"},
                    {"id": "b", "text": "选 B", "flag": "choice_b_flag", "ending_bias": "bad"},
                ],
                "echoes": self.echoes,
            }
            return {"choices": [{"message": {"content": _json.dumps(payload, ensure_ascii=False)}}]}

    gen = TwineGenerator(str(TMP / "twine_echo"))
    gen.cache = CacheManager(TMP / "twine_echo_cache")
    gen._branch_prompt = "{event}{characters_info}{conflicts}{relationships}{prev_event}{next_event}{available_flags}"
    events = _analysis()["analysis"]["events"]
    introduced = {
        "ch01_choice_a_flag": "上前搭话",
        "ch01_choice_b_flag": "低头走开",
    }

    # 情况一：LLM 一条回响都没给 → 两个 flag 都要有兜底回响
    gen.llm = EchoLLM([])
    result = gen._generate_branches_with_llm(events[1], 1, events, {}, {}, [], [], events[0], events[2], introduced, introduced)
    echoed = [e["flag"] for e in result["echoes"]]
    assert echoed == ["ch01_choice_a_flag", "ch01_choice_b_flag"], echoed
    text_a = next(e["text"] for e in result["echoes"] if e["flag"] == "ch01_choice_a_flag")
    assert "上前搭话" in text_a, text_a

    chapter = gen._build_chapter_from_llm(result, 2, 1, events, gen.state if hasattr(gen, "state") else None, {})
    assert "[if ch01_choice_a_flag == 1]" in chapter["source"]
    assert "[if ch01_choice_b_flag == 1]" in chapter["source"]

    # 情况二：LLM 只给了一半 → 不重复，剩下一个补兜底
    gen.cache = CacheManager(TMP / "twine_echo_cache2")
    gen.llm = EchoLLM([{"flag": "ch01_choice_a_flag", "text": "他记得你那次上前搭话。"}])
    result2 = gen._generate_branches_with_llm(events[1], 1, events, {}, {}, [], [], events[0], events[2], introduced, introduced)
    echoed2 = [e["flag"] for e in result2["echoes"]]
    assert echoed2 == ["ch01_choice_a_flag", "ch01_choice_b_flag"], echoed2
    assert result2["echoes"][0]["text"] == "他记得你那次上前搭话。"
    print("  [OK] Twine：上一章每个 flag 都有回响（LLM 漏掉时兜底，且不重复）")
    return True


def test_twine_protagonist() -> bool:
    """结局主角不能取 characters[0]（配角可能排在前面）。"""
    from pi_mode.generators.twine import TwineGenerator

    data = _analysis()
    data["analysis"]["characters"].reverse()  # 掌柜 变成第一个
    TMP.mkdir(parents=True, exist_ok=True)
    p = TMP / "analysis_sidekick_first.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    gen = TwineGenerator(str(TMP / "twine_protagonist"))
    twee = next(Path(gen.generate(str(p), "demo_proto", use_llm=False)).glob("*.twee"))
    text = twee.read_text(encoding="utf-8")
    assert "孔乙己在关键处" in text or "孔乙己在两难之间" in text
    assert "掌柜在关键处" not in text and "掌柜在两难之间" not in text
    print("  [OK] Twine：结局主角按事件权重选取，不取 characters[0]")
    return True


def test_compiled_html_has_setter_support() -> bool:
    from pi_mode.compile_twee import MINIMAL_RUNTIME

    assert "function renderLinks" in MINIMAL_RUNTIME
    assert "data-cb-set" in MINIMAL_RUNTIME
    assert "function add(name, delta)" in MINIMAL_RUNTIME
    assert "conditionStack.every" in MINIMAL_RUNTIME, "嵌套条件必须整栈求值"
    print("  [OK] 运行时支持链接 setter / add / 嵌套条件")
    return True


# ── 5. 音频计划 ────────────────────────────────────────────────

def test_audio_plan() -> bool:
    from pi_mode.audio import build_audio_plan, detect_mood, phase_for

    assert detect_mood("压抑、世故、带着一丝黑色幽默") == "bleak"
    assert detect_mood("温暖明亮的日子") == "warm"
    assert phase_for(0, 9) == "setup" and phase_for(4, 9) == "conflict" and phase_for(8, 9) == "resolve"

    story = {
        "atmosphere": "压抑",
        "prologue": {"id": "prologue", "title": "序", "atmosphere": "压抑"},
        "chapters": [
            {"id": "chapter_01", "title": "柜台前", "atmosphere": "压抑"},
            {"id": "chapter_02", "title": "笑声", "atmosphere": "紧张"},
            {"id": "chapter_03", "title": "门槛外", "atmosphere": "悲伤", "choices": [{}]},
        ],
    }
    endings = {"good": {}, "normal": {}, "bad": {}}
    out = TMP / "audio_only"
    result = build_audio_plan(story, endings, out)

    assert result["bed_count"] >= 2
    assert result["stinger_count"] >= 3  # good/bad/normal + turn
    cues = result["cues"]
    assert set(cues["chapter_cues"]) == {"prologue", "chapter_01", "chapter_02", "chapter_03"}
    assert cues["fallback_bed"] in cues["beds"]
    # 每个章节都能映射到真实存在的 bed
    for cid, key in cues["chapter_cues"].items():
        assert key in cues["beds"], (cid, key)
    assert (out / "plan.json").exists() and (out / "README.md").exists()
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    assert plan["items"] and all(i["name"] for i in plan["items"])
    print("  [OK] 音频计划：聚类/映射/计划文件 正确")
    return True


# ── 6. 质量闸门与自动试玩 ───────────────────────────────────────

def test_qa_audit() -> bool:
    from pi_mode.qa import audit, format_report, playthroughs

    story = {
        "chapters": [
            {"id": "c1", "title": "一", "order": 1,
             "lines": [{"text": "柜台前的铜钱排成一列，谁都不说话。"}],
             "conditional_lines": [],
             "choices": [
                 {"text": "辩白", "ending_hint": "good",
                  "consequences": {"flags": {"c1_argue": True}, "stats": {}},
                  "branch_lines": [{"text": "他把话说出口，声音发紧。"}]},
                 {"text": "走开", "ending_hint": "bad",
                  "consequences": {"flags": {"c1_leave": True}, "stats": {}},
                  "branch_lines": [{"text": "他转身出了门，门槛绊了一下。"}]},
             ]},
            {"id": "c2", "title": "二", "order": 2,
             "lines": [{"text": "第二天他照旧来了，只是没坐原来的位置。"}],
             "conditional_lines": [
                 {"condition": {"type": "flag", "key": "c1_argue", "value": True},
                  "lines": [{"text": "上回他把话说出口，有人还记得。"}]},
             ],
             "choices": [
                 {"text": "辩白", "ending_hint": "good",
                  "consequences": {"flags": {"c2_argue": True}, "stats": {}},
                  "branch_lines": [{"text": "他又开口了。"}]},
                 {"text": "走开", "ending_hint": "bad",
                  "consequences": {"flags": {"c2_leave": True}, "stats": {}},
                  "branch_lines": [{"text": "他又走了。"}]},
             ]},
        ]
    }
    endings = {
        "good": {"id": "good", "priority": 20, "trigger": {"type": "hint_count", "hint": "good", "min": 2}},
        "bad": {"id": "bad", "priority": 30, "trigger": {"type": "hint_count", "hint": "bad", "min": 2}},
        "normal": {"id": "normal", "priority": 10, "default": True},
    }

    report = audit(story, endings)
    assert report["chapters"] == 2
    # c1_argue 被 c2 的条件回响读取；c1_leave / c2_* 属末章或未读
    assert "c1_argue" not in report["dangling_flags"]
    assert report["dangling_flags"], "c1_leave 应被判为只写不读"
    assert report["endings"]["hit"], "应至少命中一个结局"
    assert "normal" in report["endings"]["declared"]

    sim = playthroughs(story, endings, runs=100, seed=1)
    assert sim["runs"] == 100 and sum(sim["endings_hit"].values()) + sim["dead_ends"] == 100
    assert isinstance(format_report(report), str)

    # 换词式分支检测
    dup = {
        "chapters": [{"id": "c1", "title": "一", "order": 1,
                      "lines": [{"text": "场景描述足够长的一段文字，用来撑起一章。"}],
                      "choices": [
                          {"text": "A", "ending_hint": "good",
                           "consequences": {"flags": {"a": True}},
                           "branch_lines": [{"text": "他低下头，什么也没有说。"}]},
                          {"text": "B", "ending_hint": "bad",
                           "consequences": {"flags": {"b": True}},
                           "branch_lines": [{"text": "他低下头，什么也没有说。"}]},
                      ]}]
    }
    dup_report = audit(dup, endings)
    assert dup_report["branch_similarity"], "完全相同的分支正文应被标出"
    print("  [OK] QA：悬空 flag / 结局可达性 / 换词分支检测 正确")
    return True


# ── 7. 设计中间层 ──────────────────────────────────────────────

def test_design_layer() -> bool:
    from pi_mode.design import build_design

    analysis = _analysis()["analysis"]
    design = build_design(analysis)

    assert design["protagonist"]["name"] == "孔乙己"
    assert design["verbs"], "必须有动词集"
    tones = {v["tone"] for v in design["verbs"]}
    assert "assertive" in tones and "yielding" in tones, "主动/退让动词都要有，否则没有取舍"
    for verb in design["verbs"]:
        assert verb["gain"] and verb["cost"], "每个动词都要有代价，不能是纯善纯恶"
    assert design["resources"], "应从文本推断出可量化筹码"
    assert design["mechanisms"], "应给出机制组合"
    print("  [OK] 设计层：动词/资源/机制 正确")
    return True


# ── 8. 生成物包含新系统 ────────────────────────────────────────

def test_generated_systems() -> bool:
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    analysis_file = _write_analysis()
    gen = VisualNovelGenerator(str(TMP))
    path = Path(gen.generate(str(analysis_file), "demo_systems", use_llm=False))
    data = path / "data"

    for name in ("design.json", "qa.json", "audio.json", "state.json"):
        assert (data / name).exists(), f"缺少 data/{name}"
    for name in ("game_scene.gd", "save_manager.gd", "audio_manager.gd", "data_manager.gd"):
        assert (path / "scripts" / name).exists(), f"缺少 scripts/{name}"

    scene = (path / "scripts" / "game_scene.gd").read_text(encoding="utf-8")
    for feature in ("backlog", "_set_auto", "_set_skip", "_save_slot", "_load_slot",
                    "_open_flow", "_open_endings", "record_ending", "conditional_lines"):
        assert feature in scene, f"场景脚本缺少 {feature}"

    # 模板模式也必须产出条件回响（否则 flag 只写不读）
    story = json.loads((data / "story.json").read_text(encoding="utf-8"))
    assert any(ch.get("conditional_lines") for ch in story["chapters"][1:]), \
        "模板模式应生成条件回响"

    qa = json.loads((data / "qa.json").read_text(encoding="utf-8"))
    assert qa["chapters"] == len(story["chapters"])
    assert not qa["dangling_flags"], f"不应有悬空 flag: {qa['dangling_flags']}"
    assert not qa["endings"]["unreachable"], f"结局应全部可达: {qa['endings']['unreachable']}"

    # 选择来自动词而非通用"直面/回避"
    first = story["chapters"][0]["choices"]
    assert any(c["text"] in ("辩白", "隐忍", "求人", "讨价", "打听", "走开", "遮掩", "说破")
               for c in first), f"选项应来自动词库: {[c['text'] for c in first]}"

    design = json.loads((data / "design.json").read_text(encoding="utf-8"))
    assert design["verbs"] and design["mechanisms"]
    print("  [OK] 生成物：design/qa/存档/条件回响 齐备")
    return True


# ── 9. 场景级字段与素材清单 ────────────────────────────────────

def test_scene_fields_and_assets() -> bool:
    from pi_mode.assets import build_manifest, safe_id
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    # safe_id 必须保留中文，否则所有地点会共用一张背景
    assert safe_id("鲁镇酒店柜台") == "鲁镇酒店柜台"
    assert safe_id("a b/c") == "a_b_c"
    assert safe_id("") == "default"

    analysis = _analysis()
    analysis["analysis"]["events"][0].update({
        "location": "鲁镇酒店柜台", "time": "傍晚", "tension": 8,
        "source_quote": "孔乙己是站着喝酒而穿长衫的唯一的人。",
        "dialogue_seeds": ["温两碗酒"],
    })
    analysis["analysis"]["events"][1].update({"location": "鲁镇街头", "tension": 9})

    analysis_file = TMP / "analysis_scene.json"
    analysis_file.write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")

    gen = VisualNovelGenerator(str(TMP))
    path = Path(gen.generate(str(analysis_file), "demo_scene", use_llm=False))
    story = json.loads((path / "data" / "story.json").read_text(encoding="utf-8"))

    # 场景字段进入章节与行
    ch = story["chapters"][0]
    assert ch["location"] == "鲁镇酒店柜台", ch.get("location")
    assert ch["tension"] == 8
    texts = [l.get("text", "") for l in ch["lines"]]
    assert any("鲁镇酒店柜台" in t for t in texts), "章节应有场景头"
    assert any("站着喝酒而穿长衫" in t for t in texts), "应引用原文原句"
    assert "鲁镇酒店柜台" in story.get("locations", [])

    # 素材清单
    manifest = build_manifest(story, json.loads((path / "data" / "characters.json").read_text(encoding="utf-8")))
    bgs = [a for a in manifest["assets"] if a["kind"] == "background"]
    assert len(bgs) == 2, [a["path"] for a in bgs]
    assert any("鲁镇酒店柜台" in a["path"] for a in bgs), "中文地点必须保留在文件名里"
    assert all(a["required"] is False for a in manifest["assets"]), "素材全部可选"
    assert all(a.get("fallback") for a in manifest["assets"]), "每项都要有降级方案"

    # 外部 CLI 生成的清单
    assert (path / "assets" / "manifest.json").exists()
    assert (path / "assets" / "README.md").exists()
    scene = (path / "scripts" / "game_scene.gd").read_text(encoding="utf-8")
    for feature in ("_apply_background", "_update_portrait", "portrait_image", "_safe_id"):
        assert feature in scene, f"表现层缺少 {feature}"
    print("  [OK] 场景字段 + 素材清单 + 表现层 正确")
    return True


def test_background_node_reused() -> bool:
    """切章不得叠加背景节点。

    历史缺陷：_apply_background() 每章 new 一个 TextureRect 加到 Background 上，
    连续切章会一直往上叠旧背景（越往后越亮/越乱）。
    现在改为复用单个 background_art 节点，只换 texture / visible。
    """
    from pi_mode.generators.vn_templates import GAME_SCENE_GD

    body = GAME_SCENE_GD[GAME_SCENE_GD.index("func _apply_background"):]
    body = body[: body.index("func _safe_id")]

    assert "background_art" in GAME_SCENE_GD, "应声明可复用的背景贴图节点"
    assert body.count("background.add_child") == 1, \
        f"add_child 只允许出现一次（建节点时），实际 {body.count('background.add_child')} 次"
    assert "background_art == null" in body, "add_child 前必须有空值守卫"
    assert "background_art.texture = texture" in body, "切章应只替换 texture"
    assert "tex_rect" not in body, "不应再每章 new 一个 TextureRect"
    assert "background_art.visible = texture != null" in body, "无素材时应隐藏贴图退回色块"

    # 生成物里也必须是修好的版本
    analysis = _analysis()
    analysis_file = TMP / "analysis_bg.json"
    analysis_file.write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    gen = VisualNovelGenerator(str(TMP))
    path = Path(gen.generate(str(analysis_file), "demo_bg", use_llm=False))
    gd = (path / "scripts" / "game_scene.gd").read_text(encoding="utf-8")
    assert "background_art" in gd, "生成的 game_scene.gd 应使用复用节点"
    assert "tex_rect := TextureRect.new()" not in gd, "生成物不应残留每章 new 的写法"
    return True


def main() -> None:
    print("=" * 60)
    print("改进项回归测试")
    print("=" * 60)

    shutil.rmtree(TMP, ignore_errors=True)
    tests = [
        ("状态契约校验", test_state_declare_and_clean),
        ("条件表达式校验", test_state_condition_validation),
        ("VN 生成", test_vn_generation),
        ("Twine 生成", test_twine_generation),
        ("Twine flag 前缀", test_twine_flag_namespacing),
        ("Twine 回响覆盖", test_twine_echo_coverage),
        ("Twine 结局主角", test_twine_protagonist),
        ("编译运行时", test_compiled_html_has_setter_support),
        ("音频计划", test_audio_plan),
        ("质量闸门与试玩", test_qa_audit),
        ("设计中间层", test_design_layer),
        ("生成物新系统", test_generated_systems),
        ("场景字段与素材清单", test_scene_fields_and_assets),
        ("背景节点复用（不叠加）", test_background_node_reused),
    ]

    results = []
    for name, fn in tests:
        print(f"\n{name}")
        try:
            ok = fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            print(f"  [FAIL] {exc}")
            ok = False
        results.append((name, ok))

    shutil.rmtree(TMP, ignore_errors=True)

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 60)
    for name, ok in results:
        print(f"  {name}: {'[PASS]' if ok else '[FAIL]'}")
    print(f"\n结果: {passed}/{len(results)} 测试通过")
    print("[PASS] 全部通过!" if passed == len(results) else "[FAIL] 有测试失败")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
