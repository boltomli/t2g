#!/usr/bin/env python3
"""
媒体骨架 - CLI

    python -m pi_mode.media <project> plan [--from-story] [--tier ...] [--max-images N]
    python -m pi_mode.media <project> status
    python -m pi_mode.media <project> generate --backend dryrun [--kind image|video|music]
    python -m pi_mode.media <project> register --task-id <id> --src <file>
    python -m pi_mode.media <project> placeholder-audio [--mood calm] [--seconds 30]

plan / status / dryrun / register / placeholder-audio 全部为纯本地操作，零生成成本。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from pi_mode.media import compat, executor, fallback
from pi_mode.media.bind import build_bind
from pi_mode.media.contracts import MediaPlan
from pi_mode.media.plan import derive_plan_from_story, plan_tasks, render_plan_markdown


# ── 读项目数据 ────────────────────────────────────────────────
def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _load_plan(project: Path, from_story: bool) -> Optional[MediaPlan]:
    raw = _read_json(project / "data" / "media_plan.json")
    if raw is not None:
        return MediaPlan.from_dict(raw, source=str(raw.get("source", "llm")))
    if not from_story:
        return None
    story = _read_json(project / "data" / "story.json") or {}
    return derive_plan_from_story(story)


def _load_tasks(project: Path) -> Optional[Dict[str, Any]]:
    return _read_json(project / "assets" / "media_tasks.json")


# ── 子命令 ────────────────────────────────────────────────────
def cmd_plan(args) -> int:
    project = Path(args.project)
    if not project.is_dir():
        print(f"错误: 项目目录不存在: {project}", file=sys.stderr)
        return 1

    plan = _load_plan(project, args.from_story)
    if plan is None:
        print("未找到 data/media_plan.json。")
        print("  - 用 `pi_mode.generate --with-media-plan` 重新生成计划；或")
        print("  - 加 `--from-story` 从 story.json 派生一个最小计划（仅用于验证管线）")
        return 1

    caps = compat.detect(project)
    doc = plan_tasks(
        plan,
        project_path=project,
        tier=args.tier,
        max_images=args.max_images,
        max_videos=args.max_videos,
        max_music=args.max_music,
        caps=caps,
    )

    assets = project / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "media_tasks.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (assets / "MEDIA_PLAN.md").write_text(render_plan_markdown(doc), encoding="utf-8")

    if args.write_bind:
        bind = build_bind(
            plan,
            story=_read_json(project / "data" / "story.json"),
            characters=_read_json(project / "data" / "characters.json"),
            endings=_read_json(project / "data" / "endings.json"),
            project_path=project,
            caps=caps,
        )
        (project / "data" / "media_bind.json").write_text(
            json.dumps(bind, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[OK] 已更新 data/media_bind.json（来源: {plan.source}）")

    print(f"[OK] 任务 {len(doc['tasks'])} 项，被闸门截断 {len(doc['dropped'])} 项，"
          f"需人工确认 {len(doc['needs_confirm'])} 项")
    print(f"  机器读: {assets / 'media_tasks.json'}")
    print(f"  人读版: {assets / 'MEDIA_PLAN.md'}")
    return 0


def cmd_status(args) -> int:
    project = Path(args.project)
    doc = _load_tasks(project)
    report = executor.load_report(project)
    caps = compat.detect(project)

    print(f"项目: {project}")
    if doc:
        used = doc.get("limits", {}).get("used", {})
        print(f"  任务表: {len(doc.get('tasks', []))} 项 "
              f"(图 {used.get('image', 0)} / 视频 {used.get('video', 0)} / 音乐 {used.get('music', 0)})")
        print(f"  需人工确认: {', '.join(doc.get('needs_confirm', [])) or '无'}")
    else:
        print("  任务表: 无（先跑 plan）")

    print(f"  报告: 已生成 {len(report.get('generated', []))} / "
          f"已登记 {len(report.get('registered', []))} / "
          f"跳过 {len(report.get('skipped', []))} / 失败 {len(report.get('failed', []))}")

    flags = [k for k, v in caps.to_dict().items() if isinstance(v, bool) and v]
    print(f"  外部能力: {', '.join(sorted(flags)) or '无'}")
    for note in caps.notes:
        print(f"    - {note}")
    return 0


def cmd_generate(args) -> int:
    project = Path(args.project)
    doc = _load_tasks(project)
    if not doc:
        print("错误: 未找到 assets/media_tasks.json，请先跑 plan", file=sys.stderr)
        return 1

    if args.kind == "video":
        missing = [
            flag for flag, value in (
                ("--video-model", args.video_model),
                ("--video-duration", args.video_duration),
                ("--video-resolution", args.video_resolution),
            ) if not value
        ]
        if missing or not args.yes:
            print("视频涉及计费，必须显式确认：", file=sys.stderr)
            print(f"  缺失参数: {', '.join(missing) or '无'}；--yes: {'已给' if args.yes else '未给'}",
                  file=sys.stderr)
            return 2

    video_params = None
    if args.kind == "video":
        video_params = {
            "model": args.video_model,
            "duration": args.video_duration,
            "resolution": args.video_resolution,
        }

    try:
        report = executor.run(
            doc,
            project_path=project,
            backend_name=args.backend,
            only_category=args.kind,
            force=args.force,
            video_params=video_params,
        )
    except Exception as exc:  # BackendNotAvailable 等
        print(f"后端不可用: {exc}", file=sys.stderr)
        return 2

    print(f"[OK] 完成（后端 {args.backend}）：跳过 {len(report['skipped'])} / 失败 {len(report['failed'])}")
    print(f"  报告: {executor.report_path(project)}")
    return 0


def cmd_register(args) -> int:
    project = Path(args.project)
    doc = _load_tasks(project)
    if not doc:
        print("错误: 未找到 assets/media_tasks.json，请先跑 plan", file=sys.stderr)
        return 1

    task = next((t for t in doc.get("tasks", []) if t.get("id") == args.task_id), None)
    if task is None:
        print(f"错误: 任务表中没有 id={args.task_id}", file=sys.stderr)
        return 1

    try:
        entry = executor.register(
            project,
            task=task,
            src=Path(args.src),
            node_id=args.node_id or "",
            keep_raw=not args.no_raw,
        )
    except Exception as exc:
        print(f"登记失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 已登记 {entry['id']} → {entry['target']}")
    if entry.get("raw"):
        print(f"  原件: {entry['raw']}")
    return 0


def cmd_placeholder_audio(args) -> int:
    project = Path(args.project)
    if not fallback.ffmpeg_available():
        print("错误: 未找到 ffmpeg，无法合成占位 BGM", file=sys.stderr)
        return 1

    bind = _read_json(project / "data" / "media_bind.json") or {}
    stems = (bind.get("audio") or {}).get("stems") or {}
    if not stems:
        stems = {f"bed_{args.mood}": f"res://resources/audio/bed_{args.mood}.ogg"}

    made = []
    for stem, target in stems.items():
        dst = project / str(target)[len("res://"):] if str(target).startswith("res://") else project / str(target)
        if dst.exists() and not args.force:
            print(f"  跳过（已存在）: {dst}")
            continue
        mood = args.mood
        for known in fallback.MOOD_SYNTH:
            if known in stem:
                mood = known
                break
        fallback.make_placeholder_bed(dst, seconds=args.seconds, mood=mood)
        made.append(str(dst))

    print(f"[OK] 占位 BGM {len(made)} 条")
    for m in made:
        print(f"  {m}")
    print("提示：占位音频只是为了让 cues 不空，正式音乐请走 S2 后端或外部实现。")
    return 0


# ── 入口 ─────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pi_mode.media", description="Text2Game 媒体骨架")
    parser.add_argument("project", help="已生成的 Godot 项目目录")
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="L2：出任务表与人读报告（不生成）")
    p_plan.add_argument("--from-story", action="store_true", help="无 media_plan.json 时从 story.json 派生")
    p_plan.add_argument("--tier", choices=["minimal", "standard", "full"], default=None)
    p_plan.add_argument("--max-images", type=int, default=None, help="0 = 禁止生成")
    p_plan.add_argument("--max-videos", type=int, default=None, help="0 = 禁止生成")
    p_plan.add_argument("--max-music", type=int, default=None, help="0 = 禁止生成")
    p_plan.add_argument("--write-bind", action="store_true", help="同时重写 data/media_bind.json")
    p_plan.set_defaults(func=cmd_plan)

    p_status = sub.add_parser("status", help="任务 / 报告 / 外部能力探测")
    p_status.set_defaults(func=cmd_status)

    p_gen = sub.add_parser("generate", help="L3：执行任务表（默认 dryrun）")
    p_gen.add_argument("--backend", default="dryrun", choices=["dryrun", "external", "mcode", "openai"])
    p_gen.add_argument("--kind", default=None, choices=["image", "video", "music"])
    p_gen.add_argument("--force", action="store_true", help="忽略已存在文件与缓存")
    p_gen.add_argument("--yes", action="store_true", help="确认提交（视频必需）")
    p_gen.add_argument("--video-model", default=None)
    p_gen.add_argument("--video-duration", type=int, default=None)
    p_gen.add_argument("--video-resolution", default=None)
    p_gen.set_defaults(func=cmd_generate)

    p_reg = sub.add_parser("register", help="登记外部已生成的产物（归一/转码 + 写报告）")
    p_reg.add_argument("--task-id", required=True)
    p_reg.add_argument("--src", required=True)
    p_reg.add_argument("--node-id", default="")
    p_reg.add_argument("--no-raw", action="store_true", help="不保留原件到 _media_raw/")
    p_reg.set_defaults(func=cmd_register)

    p_audio = sub.add_parser("placeholder-audio", help="用 ffmpeg 合成占位 BGM（纯本地）")
    p_audio.add_argument("--mood", default="calm")
    p_audio.add_argument("--seconds", type=int, default=30)
    p_audio.add_argument("--force", action="store_true")
    p_audio.set_defaults(func=cmd_placeholder_audio)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
