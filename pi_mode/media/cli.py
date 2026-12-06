#!/usr/bin/env python3
"""
媒体骨架 - CLI

    python -m pi_mode.media <project> plan [--from-story] [--tier ...] [--max-images N]
    python -m pi_mode.media <project> status
    python -m pi_mode.media <project> generate --backend dryrun [--kind image|video|music]
    python -m pi_mode.media <project> register --task-id <id> --src <file> [--matte]
    python -m pi_mode.media <project> matte --src <file> [--dst <file>] [--key-color auto]
    python -m pi_mode.media <project> video-task --task-id <minimax_task_id> [--media-task-id <id>]
    python -m pi_mode.media <project> placeholder-audio [--mood calm] [--seconds 30]

plan / status / dryrun / register / matte / placeholder-audio 全部为纯本地操作，零生成成本。
`--backend minimax` 会发起真实生成并计费，必须同时给 `--yes`。
音乐任务**永不交给生成后端**：复用 pi_mode.audio 的 audio/plan.json + data/audio.json，
报告与本 CLI 会给出 `python -m mrtlib.batch` 生产命令。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from pi_mode.media import compat, executor, fallback, matting, music
from pi_mode.media.backends.base import BackendNotAvailable, BackendNotConfirmed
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

    plan_file = music.find_plan(project)
    cues_file = music.find_cues(project)
    print("  音乐: 本地 mrt-toolkit（不经生成后端）"
          f" plan={'有' if plan_file else '无'} cues={'有' if cues_file else '无'}")
    if plan_file:
        print(f'    生产: python -m mrtlib.batch "{plan_file}"')
    else:
        print(f"    先跑: python -m pi_mode.audio {project} 生成 mrt 批量计划")
    print(f"    落点: {music.RUNTIME_DIR}/<stem>（运行时读 data/audio.json）")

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
            "ratio": args.video_ratio,
            # 默认无声：运行时 BGM 独立，且转码会剥离音轨
            "generate_audio": bool(args.video_audio),
        }

    try:
        report = executor.run(
            doc,
            project_path=project,
            backend_name=args.backend,
            only_category=args.kind,
            force=args.force,
            video_params=video_params,
            confirm=args.yes,
        )
    except BackendNotConfirmed as exc:
        print(f"需要确认: {exc}", file=sys.stderr)
        return 2
    except BackendNotAvailable as exc:
        print(f"后端不可用: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"执行失败: {exc}", file=sys.stderr)
        return 2

    print(f"[OK] 完成（后端 {args.backend}）：跳过 {len(report['skipped'])} / 失败 {len(report['failed'])}")
    print(f"  报告: {executor.report_path(project)}")
    _print_music_hints(report)
    return 0


def _print_music_hints(report: Dict[str, Any]) -> None:
    """音乐任务不走生成后端：打印本地 mrt-toolkit 的生产命令与运行时落点"""
    hints = music.music_hints_in_report(report)
    if not hints:
        return
    print("音乐走本地 mrt-toolkit（不调用生成后端）：")
    commands: list = []
    for h in hints:
        print(f"  - {h.get('stem') or '(无 stem)'}（mood={h.get('mood') or '-'}）")
        if h.get("plan_exists"):
            print(f"    计划: {h['plan']}")
            for item in h.get("items", []):
                print(f"      · {item['name']}  {item.get('duration_s')}s")
        else:
            print(f"    {h.get('reason', '')}")
        for entry in h.get("runtime_entries", []):
            print(f"    落点: {entry['path']}（{entry['kind']} key={entry['key']}）")
        if h.get("chapters"):
            print(f"    章节: {', '.join(h['chapters'])}")
        if h.get("target_exists"):
            print(f"    注意: 任务 target 已存在（{h['target']}），但运行时按 cues 的 stem 在 {h.get('runtime_dir')}/ 查找，文件名可能对不上")
        print(f"    运行时: {h.get('runtime', '')}")
        for cmd in h.get("commands", []):
            if cmd not in commands:
                commands.append(cmd)
    if commands:
        print("  在 mrt-toolkit 仓库里跑（可续跑）：")
        for cmd in commands:
            print(f"    $ {cmd}")
    print("  后处理: " + " → ".join(music.POSTPROCESS_STEPS))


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
            matte=args.matte,
            matte_backend=args.matte_backend,
            key_color=args.key_color,
        )
    except Exception as exc:
        print(f"登记失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 已登记 {entry['id']} → {entry['target']}")
    if entry.get("raw"):
        print(f"  原件: {entry['raw']}")
    if entry.get("matting"):
        m = entry["matting"]
        print(f"  抠图: {'成功' if m.get('ok') else '未完成'}（{m.get('method') or '-'}）"
              f" {m.get('note', '')}")
    return 0


def cmd_matte(args) -> int:
    """纯本地：把一张纯色背景图抠成透明背景（零成本，不调用任何第三方 API）"""
    result = matting.apply_matting(
        Path(args.src),
        Path(args.dst) if args.dst else None,
        key_color=args.key_color,
        backend=args.backend,
        similarity=args.similarity,
        blend=args.blend,
    )
    print(f"抠图: {'成功' if result.ok else '未完成'}")
    print(f"  方法: {result.method or '-'}　色键: {result.key_color or '-'}")
    if result.transparent_ratio >= 0:
        print(f"  透明像素: {result.transparent_ratio:.1%}")
    print(f"  输出: {result.dst}")
    if result.note:
        print(f"  说明: {result.note}")
    return 0 if result.ok else 1


def cmd_video_task(args) -> int:
    """查询 / 等待异步视频任务；成功后可下载并登记到媒体任务目标路径"""
    project = Path(args.project)
    try:
        result = executor.poll_video_task(
            project,
            task_id=args.task_id,
            backend_name=args.backend,
            media_task_id=args.media_task_id,
            timeout=args.timeout,
            interval=args.interval,
            download=not args.no_download,
        )
    except Exception as exc:  # 后端不可用 / 任务失败 / 超时
        print(f"视频任务处理失败: {exc}", file=sys.stderr)
        return 2

    print(f"任务 {result['task_id']}: {result['status']}")
    if result.get("url"):
        print(f"  成片: {result['url']}")
    if result.get("registered"):
        print(f"  已登记 → {result['registered']['target']}")
        if result["registered"].get("raw"):
            print(f"  原件: {result['registered']['raw']}")
    if result.get("note"):
        print(f"  注意: {result['note']}")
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
    p_gen.add_argument(
        "--backend", default="dryrun",
        choices=["dryrun", "external", "minimax", "mcode", "openai"],
    )
    p_gen.add_argument("--kind", default=None, choices=["image", "video", "music"])
    p_gen.add_argument("--force", action="store_true", help="忽略已存在文件与缓存")
    p_gen.add_argument("--yes", action="store_true", help="确认提交（视频必需）")
    p_gen.add_argument("--video-model", default=None)
    p_gen.add_argument("--video-duration", type=int, default=None)
    p_gen.add_argument("--video-resolution", default=None)
    p_gen.add_argument(
        "--video-ratio", default=None,
        help="视频宽高比；图生视频恒为 adaptive，文生视频必填且不能为 adaptive",
    )
    p_gen.add_argument(
        "--video-audio", action="store_true",
        help="让视频带音轨（默认无声）",
    )
    p_gen.set_defaults(func=cmd_generate)

    p_reg = sub.add_parser("register", help="登记外部已生成的产物（归一/转码 + 写报告）")
    p_reg.add_argument("--task-id", required=True)
    p_reg.add_argument("--src", required=True)
    p_reg.add_argument("--node-id", default="")
    p_reg.add_argument("--no-raw", action="store_true", help="不保留原件到 _media_raw/")
    p_reg.add_argument("--matte", action="store_true", help="登记前先做本地抠图（立绘透明背景）")
    p_reg.add_argument(
        "--matte-backend", default="auto", choices=["auto", "ffmpeg", "external", "none"],
    )
    p_reg.add_argument("--key-color", default="auto", help="auto 或 #RRGGBB")
    p_reg.set_defaults(func=cmd_register)

    p_matte = sub.add_parser("matte", help="本地抠图：纯色背景 → 透明背景（零成本）")
    p_matte.add_argument("--src", required=True)
    p_matte.add_argument("--dst", default=None, help="默认 <src 同目录>/<stem>_matte.png")
    p_matte.add_argument("--key-color", default="auto", help="auto 或 #RRGGBB")
    p_matte.add_argument(
        "--backend", default="auto", choices=["auto", "ffmpeg", "external", "none"],
    )
    p_matte.add_argument("--similarity", type=float, default=matting.DEFAULT_SIMILARITY)
    p_matte.add_argument("--blend", type=float, default=matting.DEFAULT_BLEND)
    p_matte.set_defaults(func=cmd_matte)

    p_vtask = sub.add_parser("video-task", help="查询/等待异步视频任务，成功后下载并登记")
    p_vtask.add_argument("--task-id", required=True, help="MiniMax 返回的 task_id")
    p_vtask.add_argument(
        "--media-task-id", default=None,
        help="assets/media_tasks.json 里的任务 id；给了才会在成功后下载并登记",
    )
    p_vtask.add_argument(
        "--backend", default="minimax",
        choices=["dryrun", "external", "minimax", "mcode", "openai"],
    )
    p_vtask.add_argument("--timeout", type=float, default=1800.0)
    p_vtask.add_argument("--interval", type=float, default=10.0)
    p_vtask.add_argument("--no-download", action="store_true", help="只查状态，不下载")
    p_vtask.set_defaults(func=cmd_video_task)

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
