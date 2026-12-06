#!/usr/bin/env python3
"""
音乐路由测试（纯本地，零 API 调用、零生成）

覆盖：
1. stem 提取与 plan / cues 条目匹配（前缀匹配 + 不误匹配）
2. 音乐任务永不构造生成后端（monkeypatch get_backend 断言零调用）
3. 提示复用 pi_mode.audio 的真实 plan + cues：生产命令 / 运行时落点 / 章节
4. 缺 plan 时指向 python -m pi_mode.audio
5. minimax / external 的音乐入口明确报错（指向本地 mrt-toolkit，不静默降级）
6. 目标文件已存在时仍给提示（音乐不经本管线生成）
7. 混合任务：dryrun 后端只收到图片调用，音乐只出提示
8. CLI：status 显示音乐路由；generate --kind music 不需要 --yes / API Key

运行: uv run python -m pytest test_media_music.py -v
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pi_mode.media import executor, music
from pi_mode.media.backends.base import BackendNotAvailable
from pi_mode.media.contracts import MediaPlan
from pi_mode.media.plan import plan_tasks

PROJECT_ROOT = Path(__file__).parent

STORY = {
    "atmosphere": "压抑",
    "prologue": {"title": "序章", "atmosphere": "压抑"},
    "chapters": [
        {"id": "chapter_01", "title": "车厂", "atmosphere": "压抑"},
        {"id": "chapter_02", "title": "街头", "atmosphere": "紧张"},
    ],
}
ENDINGS = {"good": {}, "bad": {}}


def _music_plan_dict() -> dict:
    return {
        "style": "写实电影感",
        "tier": "standard",
        "chapter_locations": [{"chapter": "chapter_01", "location": "车厂"}],
        "items": [
            {"kind": "music_bed", "bind": {"mood": "bleak"},
             "prompt": "低沉弦乐", "priority": 1, "reason": "主氛围"},
            {"kind": "music_stinger", "bind": {"ending": "good"},
             "prompt": "温暖钢琴", "priority": 2, "reason": "结局"},
        ],
        "skipped": [],
    }


def _mixed_plan_dict() -> dict:
    raw = _music_plan_dict()
    raw["items"].insert(0, {
        "kind": "background",
        "bind": {"location": "车厂", "chapter_ids": ["chapter_01"]},
        "prompt": "车厂内景，无人、无文字",
        "priority": 1,
        "reason": "主场景",
    })
    return raw


def _project_with_audio(tmp: Path, *, with_plan: bool = True, with_cues: bool = True) -> Path:
    """按真实链路搭项目：pi_mode.audio 产 plan/cues，VN 生成器把 cues 复制成 data/audio.json"""
    proj = tmp / "proj"
    (proj / "assets").mkdir(parents=True, exist_ok=True)
    (proj / "data").mkdir(parents=True, exist_ok=True)
    if with_plan or with_cues:
        from pi_mode.audio import build_audio_plan

        result = build_audio_plan(STORY, ENDINGS, proj / "audio")
        if with_cues:
            (proj / "data" / "audio.json").write_text(
                json.dumps(result["cues"], ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if not with_plan:
            (proj / "audio" / "plan.json").unlink()
        if not with_cues and (proj / "audio" / "cues.json").exists():
            (proj / "audio" / "cues.json").unlink()
    return proj


def _tasks(proj: Path, raw: dict) -> dict:
    return plan_tasks(
        MediaPlan.from_dict(raw), project_path=proj,
        tier="full", max_images=5, max_videos=0, max_music=5,
    )


# ── 1. stem 与条目匹配 ────────────────────────────────────────
def test_stem_and_plan_matching():
    assert music.task_stem({"target": "res://audio/bed_bleak.ogg"}) == "bed_bleak"
    assert music.task_stem({"target": "res://resources/audio/stinger_good.ogg"}) == "stinger_good"
    assert music.task_stem({"target": ""}) == ""

    plan = {"items": [
        {"name": "bed_bleak_setup_60s", "prompt": "p1", "duration_s": 60},
        {"name": "bed_bleak_conflict_60s", "prompt": "p2", "duration_s": 60},
        {"name": "bed_bleaky_setup_60s", "prompt": "p3", "duration_s": 60},  # 不得误匹配
        {"name": "stinger_good_8s", "prompt": "p4", "duration_s": 8},
        {"prompt": "无 name 的条目"},
    ]}
    names = [i["name"] for i in music.match_plan_items(plan, "bed_bleak")]
    assert names == ["bed_bleak_setup_60s", "bed_bleak_conflict_60s"], names
    assert music.match_plan_items(plan, "stinger_good")[0]["duration_s"] == 8
    assert music.match_plan_items(None, "bed_bleak") == []
    assert music.match_plan_items({"items": "不是列表"}, "bed_bleak") == []


# ── 2. cues → 运行时落点 ──────────────────────────────────────
def test_cues_entries_and_chapters():
    cues = {
        "beds": {
            "bleak_setup": {"stem": "bed_bleak_setup_60s", "duration_s": 60},
            "warm_setup": {"stem": "bed_warm_setup_60s", "duration_s": 60},
        },
        "stingers": {"good": {"stem": "stinger_good_8s", "duration_s": 8}},
        "chapter_cues": {
            "prologue": "bleak_setup",
            "chapter_01": "bleak_setup",
            "chapter_02": "warm_setup",
        },
    }
    entries = music.match_cues_entries(cues, "bed_bleak")
    assert [e["stem"] for e in entries] == ["bed_bleak_setup_60s"], entries
    assert entries[0]["kind"] == "bed"
    assert entries[0]["path"] == "res://audio/bed_bleak_setup_60s.ogg", entries[0]
    assert music.chapters_for(cues, [e["key"] for e in entries]) == ["prologue", "chapter_01"]

    stinger = music.match_cues_entries(cues, "stinger_good")
    assert stinger[0]["kind"] == "stinger"
    assert music.match_cues_entries(None, "bed_bleak") == []
    assert music.chapters_for({}, ["bleak_setup"]) == []


# ── 3. 音乐任务永不构造后端 ───────────────────────────────────
def test_music_task_never_touches_backend():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp)
        doc = _tasks(proj, _music_plan_dict())
        assert doc["tasks"] and all(t["category"] == "music" for t in doc["tasks"])

        original = executor.get_backend
        calls = []

        def _boom(name, **kwargs):
            calls.append(name)
            raise AssertionError("音乐任务不得构造生成后端")

        executor.get_backend = _boom
        try:
            for backend_name in ("minimax", "mcode", "openai", "dryrun"):
                # 每次跑前清掉报告，保证断言看到的是"这一轮"的结果
                report_file = proj / "assets" / "media_report.json"
                if report_file.exists():
                    report_file.unlink()
                report = executor.run(
                    doc, project_path=proj, backend_name=backend_name,
                    only_category="music", confirm=False,
                )
                assert report["failed"] == [], report["failed"]
                assert len(music.music_hints_in_report(report)) == len(doc["tasks"])
        finally:
            executor.get_backend = original

        assert calls == [], f"后端被构造: {calls}"
        hints = music.music_hints_in_report(report)
        assert len(hints) == len(doc["tasks"]), hints
        assert all(h["plan_exists"] for h in hints), hints
        assert not list(proj.rglob("*.ogg")), "音乐路由不得产出任何音频文件"
        assert not list(proj.rglob("*.wav")), "音乐路由不得产出任何音频文件"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 4. 提示复用真实 plan / cues ───────────────────────────────
def test_hint_reuses_plan_and_cues():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp)
        doc = _tasks(proj, _music_plan_dict())
        bed = next(t for t in doc["tasks"] if t["kind"] == "music_bed")
        hint = music.music_hint(proj, bed)

        assert hint["stem"] == "bed_bleak", hint["stem"]
        assert hint["mood"] == "bleak", hint["mood"]
        assert hint["plan_exists"] is True
        assert hint["plan"].replace("\\", "/").endswith("audio/plan.json"), hint["plan"]
        assert hint["cues_exists"] is True
        assert hint["cues"].replace("\\", "/").endswith("data/audio.json"), hint["cues"]

        names = [i["name"] for i in hint["items"]]
        assert names and all(n.startswith("bed_bleak_") for n in names), names
        assert hint["items"][0]["duration_s"] == 60
        assert any("python -m mrtlib.batch" in c for c in hint["commands"]), hint["commands"]
        assert any("--dry-run" in c for c in hint["commands"]), hint["commands"]

        assert hint["runtime_entries"], "必须给出运行时真实落点"
        assert all(e["path"].startswith("res://audio/bed_bleak") for e in hint["runtime_entries"])

        # 章节映射与 cues 文件独立核对（mood 聚类由 pi_mode.audio 决定，不写死）
        cues = json.loads((proj / "data" / "audio.json").read_text(encoding="utf-8"))
        bed_keys = {e["key"] for e in hint["runtime_entries"] if e["kind"] == "bed"}
        expected = [cid for cid, key in cues["chapter_cues"].items() if key in bed_keys]
        assert hint["chapters"] == expected, (hint["chapters"], expected)
        assert expected, "bleak bed 必须被至少一个章节引用"
        assert hint["steps"] and "res://audio/" in hint["steps"][-1]
        assert isinstance(hint["reason"], str) and isinstance(hint["runtime"], str), hint
        assert "mrtlib.batch" in hint["reason"]
        assert "不调用生成后端" in hint["reason"]

        stinger = next(t for t in doc["tasks"] if t["kind"] == "music_stinger")
        s_hint = music.music_hint(proj, stinger)
        assert s_hint["stem"] == "stinger_good", s_hint["stem"]
        assert [i["name"] for i in s_hint["items"]] == ["stinger_good_8s"]
        assert s_hint["runtime_entries"][0]["kind"] == "stinger"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 5. 缺 plan 时指向 pi_mode.audio ───────────────────────────
def test_hint_without_plan_points_to_pi_mode_audio():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp, with_plan=False)
        doc = _tasks(proj, _music_plan_dict())
        hint = music.music_hint(proj, doc["tasks"][0])

        assert hint["plan_exists"] is False
        assert hint["plan"] == ""
        assert hint["commands"] == [], "没有 plan 就不该给 mrtlib 命令"
        assert "python -m pi_mode.audio" in hint["reason"], hint["reason"]
        assert "mrt-toolkit" in hint["reason"], hint["reason"]
        assert isinstance(hint["reason"], str) and isinstance(hint["runtime"], str), hint
        assert hint["cues_exists"] is True, "cues 仍在，运行时照常有映射"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_hint_without_cues_mentions_silence():
    """只有 plan、没有 cues：仍给生产命令，但说明运行时会静音降级"""
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp, with_cues=False)
        doc = _tasks(proj, _music_plan_dict())
        hint = music.music_hint(proj, doc["tasks"][0])

        assert hint["plan_exists"] is True and hint["commands"]
        assert hint["cues_exists"] is False
        assert hint["runtime_entries"] == [] and hint["chapters"] == []
        assert isinstance(hint["runtime"], str) and "静音" in hint["runtime"], hint["runtime"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 6. 后端音乐入口必须明确报错 ───────────────────────────────
def test_backends_refuse_music_explicitly():
    from pi_mode.media.backends import minimax as mm

    assert "mrtlib.batch" in mm.MUSIC_NOT_SUPPORTED
    try:
        mm.MiniMaxBackend.generate_music(object(), "低沉弦乐")
    except BackendNotAvailable as exc:
        assert "mrtlib.batch" in str(exc), str(exc)
    else:
        raise AssertionError("minimax 不得实现音乐生成")

    from pi_mode.media.backends.external import ExternalBackend

    backend = ExternalBackend()
    try:
        backend.generate_music("低沉弦乐")
    except BackendNotAvailable as exc:
        assert "音乐" in str(exc), str(exc)
    else:
        raise AssertionError("external 缺音乐入口时必须明确报错，不得静默产出空文件")


# ── 7. 目标已存在仍给提示 ─────────────────────────────────────
def test_existing_target_still_gets_hint():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp)
        doc = _tasks(proj, _music_plan_dict())
        task = next(t for t in doc["tasks"] if t["kind"] == "music_bed")
        dst = proj / task["target"][len("res://"):]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"placeholder")

        report = executor.run(doc, project_path=proj, backend_name="dryrun",
                              only_category="music")
        entry = next(s for s in report["skipped"] if s.get("id") == task["id"])
        assert "music" in entry, f"目标已存在时也要给本地生产提示: {entry}"
        assert entry["music"]["target_exists"] is True
        assert entry["music"]["runtime_entries"], "运行时落点仍要给出"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 8. 混合任务：后端只收到图片调用 ───────────────────────────
def test_mixed_tasks_backend_only_sees_non_music():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp)
        doc = _tasks(proj, _mixed_plan_dict())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            report = executor.run(doc, project_path=proj, backend_name="dryrun")
        out = buf.getvalue()

        assert "generate_image" in out, out
        assert "generate_music" not in out, f"音乐不得进入后端: {out}"
        hints = music.music_hints_in_report(report)
        assert len(hints) == 2, hints
        assert report["failed"] == [], report["failed"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 9. CLI ────────────────────────────────────────────────────
def test_cli_status_and_generate_music():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = _project_with_audio(tmp)
        doc = _tasks(proj, _music_plan_dict())
        (proj / "assets" / "media_tasks.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        env.pop("MINIMAX_API_KEY", None)

        def run(*args):
            return subprocess.run(
                [sys.executable, "-m", "pi_mode.media", str(proj), *args],
                cwd=str(PROJECT_ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=180, env=env,
            )

        r = run("status")
        assert r.returncode == 0, r.stderr
        assert "音乐" in r.stdout and "mrt-toolkit" in r.stdout, r.stdout
        assert "mrtlib.batch" in r.stdout, r.stdout
        assert "res://audio" in r.stdout, r.stdout

        r = run("generate", "--backend", "minimax", "--kind", "music")
        assert r.returncode == 0, (
            f"纯音乐任务不应因缺 API Key / --yes 而失败:\n{r.stdout}\n{r.stderr}"
        )
        assert "mrtlib.batch" in r.stdout, r.stdout
        assert "落点" in r.stdout and "res://audio/" in r.stdout, r.stdout
        assert "后处理" in r.stdout, r.stdout
        assert not list(proj.rglob("*.ogg")), "CLI 音乐路由不得产出音频文件"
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
