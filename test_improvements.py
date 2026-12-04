#!/usr/bin/env python3
"""
改进项回归测试（对应 docs/IMPROVEMENTS.md §9 落地清单）

覆盖：
1. StoryState 状态契约（声明/校验/归一/丢弃）
2. 条件表达式校验
3. VN 生成：无 goal 伪台词、选项文本来自规划、结局带 trigger、知识解锁不越界、音频计划
4. Twine 生成：链接 setter、Ending_Router、状态初值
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
        ("编译运行时", test_compiled_html_has_setter_support),
        ("音频计划", test_audio_plan),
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
