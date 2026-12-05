#!/usr/bin/env python3
"""
媒体骨架测试（S0）

覆盖：
1. safe_id 稳定性 / 冲突 / 中文 / ascii 模式
2. 计划解析与非法项丢弃
3. L2 路径与尺寸换算
4. tier 与 max_* 双重预算闸门
5. 依赖拓扑排序（video_bg 依赖 background）
6. 外部能力探测与"存在即让路"
7. 绑定契约结构（空计划 / 有计划）
8. 无 LLM 基线一致性：with_media_plan 时不改动既有产物内容
9. dryrun 后端不产生文件、视频缺参数即拒绝
10. 代码兜底素材（ffmpeg 可用时）

运行: uv run python -m pytest test_media_skeleton.py -v
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pi_mode.media import compat, executor, fallback
from pi_mode.media.bind import build_bind, color_for
from pi_mode.media.contracts import TIER_LIMITS, MediaPlan, empty_bind
from pi_mode.media.ids import build_id_map, safe_id
from pi_mode.media.plan import (
    derive_plan_from_story,
    plan_tasks,
    render_plan_markdown,
)

PROJECT_ROOT = Path(__file__).parent
MINI_ANALYSIS = {
    "source_file": "mini.txt",
    "analysis": {
        "world": {"name": "测试世界", "era": "民国", "location": "北平",
                  "rules": "x", "description": "d"},
        "characters": [
            {"name": "祥子", "role": "车夫", "traits": ["倔强"],
             "background": "b", "goal": "g"},
            {"name": "虎妞", "role": "厂主女儿", "traits": ["泼辣"],
             "background": "b", "goal": "g"},
        ],
        "relationships": [{"from": "祥子", "to": "虎妞", "type": "纠缠",
                           "description": "d"}],
        "events": [
            {"order": 1, "title": "买车", "description": "祥子买了车",
             "characters": ["祥子"], "consequences": "c"},
            {"order": 2, "title": "丢车", "description": "车被抢走",
             "characters": ["祥子", "虎妞"], "consequences": "c"},
        ],
        "conflicts": [{"type": "人与社会", "description": "d"}],
        "themes": ["命运"],
        "atmosphere": "压抑",
    },
    "recommended_types": [{"type": "visual_novel", "features": ["分支剧情"]}],
}


def _sample_plan_dict() -> dict:
    return {
        "style": "写实电影感、冷暖对比",
        "tier": "standard",
        "chapter_locations": [
            {"chapter": "prologue", "location": "北平城门"},
            {"chapter": "chapter_01", "location": "车厂"},
            {"chapter": "chapter_02", "location": "车厂"},
        ],
        "items": [
            {"kind": "background", "bind": {"location": "北平城门",
                                            "chapter_ids": ["prologue"]},
             "prompt": "城门，无人、无文字、无水印，写实电影感",
             "priority": 1, "reason": "开场"},
            {"kind": "background", "bind": {"location": "车厂",
                                            "chapter_ids": ["chapter_01", "chapter_02"]},
             "prompt": "车厂内景，无人、无文字、无水印", "priority": 1,
             "reason": "两章复用"},
            {"kind": "portrait", "bind": {"character": "祥子"},
             "prompt": "车夫半身像，纯色背景", "priority": 2, "reason": "主角"},
            {"kind": "video_bg", "bind": {"location": "北平城门"},
             "prompt": "尘土飞扬，镜头缓推", "priority": 4, "reason": "氛围"},
            {"kind": "music_bed", "bind": {"mood": "bleak"},
             "prompt": "低沉弦乐", "priority": 3, "reason": "主氛围"},
        ],
        "skipped": [
            {"kind": "background", "bind": {"location": "街道"},
             "reason": "只出现一次且无关键事件"},
        ],
    }


# ── 1. safe_id ────────────────────────────────────────────────
def test_safe_id_stable_and_readable():
    a = safe_id("咸亨酒店")
    b = safe_id("咸亨酒店")
    assert a == b, "同一输入必须产生同一 id"
    assert a != "", "不应产生空 id"
    assert " " not in a and "/" not in a, "不得包含路径/空白字符"
    print(f"  safe_id('咸亨酒店') = {a}")


def test_safe_id_empty_and_ascii():
    empty = safe_id("")
    assert empty.startswith("id_"), f"空输入应回退为 id_<hash>，实际 {empty}"
    ascii_id = safe_id("咸亨酒店", ascii_only=True)
    assert ascii_id.isascii(), f"ascii_only 结果必须全 ASCII，实际 {ascii_id}"
    mixed = safe_id("A B/c")
    assert mixed == "a_b_c", f"空白与斜杠应折叠为下划线，实际 {mixed}"


def test_safe_id_long_truncated():
    long_name = "很长的地点名称" * 20
    sid = safe_id(long_name, max_len=48)
    assert len(sid) <= 48, f"超长名应被截断，实际长度 {len(sid)}"


def test_build_id_map_conflict():
    mapping = build_id_map(["A/B", "A B", "A/B"])
    assert mapping["A/B"] == "a_b", mapping
    assert mapping["A B"] == "a_b_2", f"归一后撞车必须追加后缀，实际 {mapping}"


# ── 2. 计划解析 ───────────────────────────────────────────────
def test_plan_parse_drops_invalid():
    raw = _sample_plan_dict()
    raw["items"].append({"kind": "not_a_kind", "bind": {"location": "x"}})
    raw["items"].append({"kind": "background", "bind": {}})  # 无语义键
    plan = MediaPlan.from_dict(raw)
    assert plan is not None
    assert len(plan.items) == 5, f"非法项应被丢弃，实际保留 {len(plan.items)}"
    assert plan.notes, "丢弃项必须留下说明"
    assert plan.tier == "standard"


def test_plan_parse_bad_tier_falls_back():
    plan = MediaPlan.from_dict({"tier": "ultra", "items": []})
    assert plan.tier == "standard", f"未知 tier 应回退 standard，实际 {plan.tier}"


def test_plan_from_none_returns_none():
    assert MediaPlan.from_dict(None) is None
    assert MediaPlan.from_dict("not a dict") is None


# ── 3. L2 路径与尺寸换算 ──────────────────────────────────────
def test_plan_tasks_paths_and_sizes():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, project_path=None, max_images=10, max_videos=1, max_music=5)
    tasks = {t["kind"]: t for t in doc["tasks"]}

    bg = tasks["background"]
    assert bg["target"].startswith("res://"), bg["target"]
    assert bg["target"].endswith(".png"), bg["target"]
    assert bg["params"]["aspect_ratio"] == "16:9"
    assert bg["params"]["normalize_to"] == [1920, 1080], bg["params"]  # 与 assets/manifest.json 一致

    pt = tasks["portrait"]
    assert pt["params"]["aspect_ratio"] == "1:2"
    assert "remove_background" in pt["params"]["postprocess"]
    assert pt["params"]["normalize_to"] == [512, 1024]

    vid = tasks["video_bg"]
    assert vid["target"].endswith(".ogv"), vid["target"]
    assert vid["params"]["model"] is None, "视频模型不得预设（涉及计费）"
    assert vid["params"]["duration"] is None
    assert vid["params"]["resolution"] is None
    assert vid["needs_confirm"] is True

    music = tasks["music_bed"]
    assert music["params"]["mood"] == "bleak"


def test_plan_tasks_ids_are_collision_free():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, max_images=10, max_videos=1, max_music=5)
    ids = [t["id"] for t in doc["tasks"]]
    assert len(ids) == len(set(ids)), f"任务 id 必须唯一: {ids}"
    targets = [t["target"] for t in doc["tasks"]]
    assert len(targets) == len(set(targets)), f"目标路径不得冲突: {targets}"


# ── 4. 预算闸门 ───────────────────────────────────────────────
def test_gate_tier_limits():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, tier="minimal", max_images=99, max_videos=99, max_music=99)
    used = doc["limits"]["used"]
    assert used["image"] <= TIER_LIMITS["minimal"]["image"], used
    assert used["video"] <= TIER_LIMITS["minimal"]["video"], used
    assert doc["dropped"], "被截断的任务必须记录"


def test_gate_max_zero_blocks_category():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, tier="full", max_images=0, max_videos=0, max_music=0)
    assert doc["tasks"] == [], "max_*=0 时应禁止该类生成"
    assert len(doc["dropped"]) == 5, f"全部应被记录为截断，实际 {len(doc['dropped'])}"
    assert any("max_image=0" in d["dropped_by"] for d in doc["dropped"])


def test_gate_priority_order():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, tier="full", max_images=1, max_videos=1, max_music=1)
    kept = [t["kind"] for t in doc["tasks"]]
    assert "background" in kept, f"优先级更高的 background 应保留，实际 {kept}"
    assert "portrait" not in kept, f"优先级更低的 portrait 应被截断，实际 {kept}"


# ── 5. 依赖拓扑排序 ───────────────────────────────────────────
def test_dependency_video_after_background():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, tier="full", max_images=10, max_videos=5, max_music=5)
    ids = [t["id"] for t in doc["tasks"]]
    vid = next(t for t in doc["tasks"] if t["kind"] == "video_bg")
    assert vid["depends_on"], "video_bg 必须依赖同地点 background"
    assert ids.index(vid["depends_on"][0]) < ids.index(vid["id"]), "依赖必须先于被依赖项"


def test_dependency_missing_first_frame_flags_confirm():
    raw = _sample_plan_dict()
    # 去掉 background，只留 video_bg → 首帧缺失
    raw["items"] = [i for i in raw["items"] if i["kind"] != "background"]
    doc = plan_tasks(MediaPlan.from_dict(raw), tier="full",
                     max_images=10, max_videos=5, max_music=5)
    vid = next(t for t in doc["tasks"] if t["kind"] == "video_bg")
    assert vid["needs_confirm"] is True
    assert any("未找到依赖" in n for n in doc["notes"]), doc["notes"]


# ── 6. 外部能力探测 / 让路 ────────────────────────────────────
def test_compat_reuses_upstream_modules():
    """本仓库已有上游 assets/audio/vn_templates → 必须复用而不是重复实现"""
    caps = compat.detect(PROJECT_ROOT)
    assert caps.assets_module is True, "应探测到 pi_mode.assets"
    assert caps.audio_module is True, "应探测到 pi_mode.audio"
    assert caps.vn_templates is True, "应探测到 vn_templates"

    fn, source = compat.resolve_safe_id_fn()
    assert source.startswith("pi_mode.assets.safe_id"), f"应复用上游 safe_id，实际 {source}"
    assert fn("咸亨酒店") == "咸亨酒店", "上游 safe_id 保留中文，不得退化"
    assert fn("A B/c") == "A_B_c", "复用上游规则（保留下划线/大小写）"


def test_layout_follows_runtime_convention():
    """运行时读 res://images/ → L2 必须产出同一布局，否则素材放进去也不生效"""
    assert compat.detect_layout(None) == "root"
    plan = MediaPlan.from_dict(_sample_plan_dict())
    doc = plan_tasks(plan, tier="full", max_images=10, max_videos=5, max_music=5)
    bg = next(t for t in doc["tasks"] if t["kind"] == "background")
    assert bg["target"].startswith("res://images/"), bg["target"]


def test_media_layer_allowed_modes():
    """auto：有 vn_templates / 外部音频层 → 让路；force：强制注入；off：不注入"""
    tmp = Path(tempfile.mkdtemp())
    try:
        caps = compat.detect(tmp)
        ok, reason = compat.media_layer_allowed(tmp, caps, "auto")
        assert not ok, "上游已有 vn_templates 自带媒体层，auto 必须让路"
        assert "vn_templates" in reason, reason

        ok_force, _ = compat.media_layer_allowed(tmp, caps, "force")
        assert ok_force, "force 时应允许注入"

        ok_off, _ = compat.media_layer_allowed(tmp, caps, "off")
        assert not ok_off

        # 已有我们的层文件 → 任何模式都不覆盖
        (tmp / "scripts").mkdir(exist_ok=True)
        (tmp / "scripts" / compat.OUR_LAYER_SCRIPT).write_text("extends Node\n", encoding="utf-8")
        caps2 = compat.detect(tmp)
        ok2, reason2 = compat.media_layer_allowed(tmp, caps2, "force")
        assert not ok2, "已有 t2g_media_layer.gd 时不得覆盖"
        assert "已存在" in reason2, reason2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_read_autoload_names():
    tmp = Path(tempfile.mkdtemp())
    try:
        (tmp / "project.godot").write_text(
            'config_version=5\n\n[application]\n\nconfig/name="x"\n\n'
            '[autoload]\n\nT2GMedia="*res://scripts/t2g_media_layer.gd"\n',
            encoding="utf-8",
        )
        names = compat.read_autoload_names(tmp)
        assert names == ["T2GMedia"], names
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 7. 绑定契约 ───────────────────────────────────────────────
def test_empty_bind_structure():
    bind = empty_bind("resources")
    assert bind["version"]
    for key in ("backgrounds", "portraits", "endings"):
        assert bind[key] == {}, f"{key} 应为空 dict"
    assert bind["audio"]["cues"] == {}
    assert bind["audio"]["stems"] == {}


def test_bind_from_plan_uses_full_res_paths():
    plan = MediaPlan.from_dict(_sample_plan_dict())
    story = {"prologue": {"id": "prologue", "title": "序"},
             "chapters": [{"id": "chapter_01", "title": "一"},
                          {"id": "chapter_02", "title": "二"}],
             "epilogue": {"id": "epilogue", "title": "尾声"}}
    bind = build_bind(plan, story=story, characters={"祥子": {"color": "#E8B4B8"}},
                      endings={"good": {"title": "好"}})
    for cid in ("prologue", "chapter_01", "chapter_02", "epilogue"):
        assert cid in bind["backgrounds"], f"{cid} 必须在绑定里"
    assert bind["backgrounds"]["prologue"]["image"].startswith("res://")
    assert bind["backgrounds"]["prologue"]["location"] == "北平城门"
    assert bind["backgrounds"]["prologue"]["video"].endswith(".ogv"), \
        "该地点有 video_bg 时必须绑定视频"
    assert bind["backgrounds"]["chapter_01"]["video"] == "", \
        "无 video_bg 的地点不得凭空产生视频路径"
    assert bind["backgrounds"]["chapter_02"]["image"] == bind["backgrounds"]["chapter_01"]["image"], \
        "同地点跨章节必须复用同一张背景"
    assert bind["backgrounds"]["prologue"]["color"].startswith("#")
    assert bind["portraits"]["祥子"]["color"] == "#E8B4B8"
    assert "good" in bind["endings"]


def test_bind_none_plan_is_empty():
    """无计划 → 空绑定（运行时完全走色块/剪影/静音，保持既有表现）"""
    bind = build_bind(None, story={"chapters": [{"id": "chapter_01"}]})
    assert bind["backgrounds"] == {}, "无计划时不应凭空产生背景条目"
    assert bind["portraits"] == {}
    assert bind["endings"] == {}
    assert bind["audio"]["stems"] == {}
    assert bind["version"]


def test_color_for_is_stable_hex():
    c1, c2 = color_for("车厂"), color_for("车厂")
    assert c1 == c2 and c1.startswith("#") and len(c1) == 7, c1


# ── 8. 无 LLM 基线一致性 ──────────────────────────────────────
def _gen(tmp_out: Path, name: str, **kwargs) -> Path:
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    analysis_path = tmp_out / "analysis.json"
    analysis_path.write_text(json.dumps(MINI_ANALYSIS, ensure_ascii=False), encoding="utf-8")
    gen = VisualNovelGenerator(str(tmp_out))
    return Path(gen.generate(str(analysis_path), output_name=name, use_llm=False, **kwargs))


def test_baseline_unchanged_without_media():
    """默认（auto）：既有产物不变，只多出绑定文件；媒体层让路给上游运行时"""
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _gen(tmp, "base")
        data = proj / "data"
        for f in ("story.json", "characters.json", "relationships.json",
                  "endings.json", "knowledge.json", "world.json"):
            assert (data / f).exists(), f"缺少 {f}"
        assert (data / "media_bind.json").exists(), "应总是写绑定文件"
        assert not (data / "media_plan.json").exists(), "--no-llm 不应产出媒体计划"

        # 上游已有 media/audio 处理 → auto 模式不注入我们的层
        assert not (proj / "scripts" / "t2g_media_layer.gd").exists(), \
            "auto 模式下应让路给 vn_templates 自带运行时"
        assert compat.OUR_AUTOLOAD not in compat.read_autoload_names(proj)

        # 上游产物仍然齐全（我们只做加法）
        assert (proj / "assets" / "manifest.json").exists(), "上游素材清单应仍在"
        assert (proj / "scripts" / "audio_manager.gd").exists(), "上游音频层应仍在"
        assert (data / "audio.json").exists(), "上游音频 cues 应仍在"

        story = json.loads((data / "story.json").read_text(encoding="utf-8"))
        assert "media_plan" not in story and "media_bind" not in story, \
            "媒体字段不得污染 story.json"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_media_layer_force_injects():
    """force：即使已有上游运行时也强制注入（供新运行时/实验用）"""
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _gen(tmp, "forced", media_layer="force")
        assert (proj / "scripts" / "t2g_media_layer.gd").exists()
        assert compat.OUR_AUTOLOAD in compat.read_autoload_names(proj)
        # autoload 段不得破坏既有配置
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        assert pg.count("[autoload]") == 1, pg
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_media_off_leaves_project_minimal():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _gen(tmp, "off", media_layer="off")
        assert not (proj / "scripts" / "t2g_media_layer.gd").exists()
        assert not (proj / "data" / "media_bind.json").exists()
        assert "T2GMedia" not in compat.read_autoload_names(proj)
        assert (proj / "data" / "story.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_media_layer_respects_existing_audio_manager():
    """项目已有外部音频层 → 自动让路，不注入我们的媒体层"""
    tmp = Path(tempfile.mkdtemp())
    try:
        (tmp / "ext").mkdir()
        (tmp / "ext" / "scripts").mkdir()
        (tmp / "ext" / "scripts" / "audio_manager.gd").write_text(
            "extends Node\n", encoding="utf-8")
        proj = _gen(tmp, "ext", media_layer="auto")
        caps = compat.detect(proj)
        assert caps.project_audio_manager is True
        assert not (proj / "scripts" / compat.OUR_LAYER_SCRIPT).exists(), \
            "存在外部音频层时不得注入 t2g_media_layer.gd"
        assert compat.OUR_AUTOLOAD not in compat.read_autoload_names(proj)
        assert (proj / "data" / "media_bind.json").exists(), "绑定文件仍应生成"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 9. 执行器（dryrun / 视频闸门）──────────────────────────────
def test_dryrun_makes_no_files_and_video_needs_confirm():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _gen(tmp, "dry")
        plan = MediaPlan.from_dict(_sample_plan_dict())
        doc = plan_tasks(plan, project_path=proj, tier="full",
                         max_images=10, max_videos=5, max_music=5)
        report = executor.run(doc, project_path=proj, backend_name="dryrun")
        assert report["skipped"], "dryrun 全部应记为 skipped"
        img = proj / "resources" / "images"
        assert not list(img.glob("*.png")), "dryrun 不得产生素材文件"
        vid_skips = [s for s in report["skipped"] if "视频需人工确认" in s.get("reason", "")]
        assert vid_skips, f"缺视频参数时应拒绝并说明原因: {report['skipped']}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_backend_not_available_is_explicit():
    from pi_mode.media.backends.base import BackendNotAvailable, get_backend

    assert get_backend("dryrun").name == "dryrun"
    for name in ("mcode", "openai", "nonexistent"):
        try:
            get_backend(name)
        except BackendNotAvailable as exc:
            assert "第三方 API" in str(exc) or "未知后端" in str(exc), str(exc)
        else:
            raise AssertionError(f"{name} 应明确报不可用，而不是静默降级")


def test_register_normalizes_and_reports():
    tmp = Path(tempfile.mkdtemp())
    try:
        if not fallback.ffmpeg_available():
            print("  (跳过：无 ffmpeg)")
            return
        proj = _gen(tmp, "reg")
        plan = MediaPlan.from_dict(_sample_plan_dict())
        doc = plan_tasks(plan, project_path=proj, tier="full",
                         max_images=10, max_videos=5, max_music=5)
        task = next(t for t in doc["tasks"] if t["kind"] == "background")

        src = tmp / "raw.png"
        fallback.make_silhouette(src, size=(300, 300))
        entry = executor.register(proj, task=task, src=src, keep_raw=True)
        dst = proj / entry["target"][len("res://"):]
        assert dst.exists(), f"登记后目标文件应存在: {dst}"
        assert entry["raw"], "应保留原件"
        report = executor.load_report(proj)
        assert any(r["id"] == task["id"] for r in report["registered"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 10. 兜底素材（ffmpeg）──────────────────────────────────────
def test_fallback_bed_and_silhouette():
    if not fallback.ffmpeg_available():
        print("  (跳过：无 ffmpeg)")
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        bed = fallback.make_placeholder_bed(tmp / "bed_calm.ogg", seconds=2, mood="calm")
        assert bed.exists() and bed.stat().st_size > 0
        sil = fallback.make_silhouette(tmp / "sil.png", size=(128, 256))
        assert sil.exists() and sil.stat().st_size > 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 11. 派生计划 / 人读报告 ───────────────────────────────────
def test_derive_plan_and_markdown():
    story = {"chapters": [
        {"id": "chapter_01", "title": "车厂"},
        {"id": "chapter_02", "title": "车厂"},
        {"id": "chapter_03", "title": "街头"},
    ]}
    plan = derive_plan_from_story(story)
    assert plan.source == "derived"
    assert len(plan.items) == 2, f"应按地点去重为 2 条，实际 {len(plan.items)}"
    assert plan.chapter_locations["chapter_03"] == "街头"

    doc = plan_tasks(plan, tier="minimal", max_images=5, max_videos=0, max_music=0)
    md = render_plan_markdown(doc)
    assert "# 媒体计划（人读版）" in md
    assert "任务表" in md and "被闸门截断" in md


def test_cli_smoke():
    """CLI 端到端：plan --from-story → status → generate dryrun"""
    import subprocess

    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _gen(tmp, "cli")
        py = sys.executable

        def run(*args):
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            return subprocess.run(
                [py, "-m", "pi_mode.media", str(proj), *args],
                cwd=str(PROJECT_ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=180, env=env,
            )

        r = run("plan", "--from-story", "--tier", "minimal",
                "--max-images", "2", "--max-videos", "0", "--max-music", "0")
        assert r.returncode == 0, r.stderr
        assert (proj / "assets" / "media_tasks.json").exists()
        assert (proj / "assets" / "MEDIA_PLAN.md").exists()

        r = run("status")
        assert r.returncode == 0, r.stderr
        assert "任务表" in r.stdout

        r = run("generate", "--backend", "dryrun", "--kind", "image")
        assert r.returncode == 0, r.stderr

        r = run("generate", "--backend", "dryrun", "--kind", "video")
        assert r.returncode == 2, "视频缺参数且无 --yes 必须拒绝（退出码 2）"
        assert "计费" in (r.stdout + r.stderr)

        r = run("generate", "--backend", "mcode", "--kind", "image")
        assert r.returncode == 2, "未实现的后端必须明确失败"
        assert "第三方 API" in (r.stdout + r.stderr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 汇总 ──────────────────────────────────────────────────────
def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    results = []
    for fn in tests:
        print(f"\n{fn.__name__}")
        try:
            fn()
            results.append((fn.__name__, True))
            print("  [PASS]")
        except AssertionError as exc:
            results.append((fn.__name__, False))
            print(f"  [FAIL] {exc}")
        except Exception as exc:  # noqa: BLE001
            results.append((fn.__name__, False))
            print(f"  [ERROR] {type(exc).__name__}: {exc}")

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 60)
    print(f"结果: {passed}/{len(results)} 测试通过")
    for name, ok in results:
        print(f"  {name}: {'[PASS]' if ok else '[FAIL]'}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
