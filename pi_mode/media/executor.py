#!/usr/bin/env python3
"""
媒体骨架 - L3 执行层（骨架）

S0 范围：
- 缓存 key、失败隔离、media_report.json —— 完整
- 本地 ffmpeg 归一 / 转码 / 登记（register）—— 完整（纯本地，无第三方 API）
- 真实生成调用 —— 由后端决定；dryrun 只打印，mcode/openai 未实现

设计约束：单项失败不影响其他项；任何缺失素材都不影响游戏可玩。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pi_mode.media import music
from pi_mode.media.backends.base import (
    BackendNotAvailable,
    BackendNotConfirmed,
    get_backend,
)

REPORT_NAME = "media_report.json"


# ── 缓存 ──────────────────────────────────────────────────────
def cache_key(*parts: Any) -> str:
    """缓存 key = hash(prompt + model + params + size)"""
    payload = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def cache_path(project_path: Path, key: str) -> Path:
    return Path(project_path) / "assets" / "cache" / f"{key}.json"


def cache_get(project_path: Path, key: str) -> Optional[Dict[str, Any]]:
    p = cache_path(project_path, key)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def cache_put(project_path: Path, key: str, value: Dict[str, Any]) -> None:
    p = cache_path(project_path, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


# ── 报告 ──────────────────────────────────────────────────────
def report_path(project_path: Path) -> Path:
    return Path(project_path) / "assets" / REPORT_NAME


def load_report(project_path: Path) -> Dict[str, Any]:
    p = report_path(project_path)
    if not p.exists():
        return {"version": 1, "generated": [], "skipped": [], "failed": [], "registered": [], "submitted": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("generated", "skipped", "failed", "registered", "submitted"):
                data.setdefault(key, [])
            return data
    except Exception:
        pass
    return {"version": 1, "generated": [], "skipped": [], "failed": [], "registered": [], "submitted": []}


def save_report(project_path: Path, report: Dict[str, Any]) -> Path:
    p = report_path(project_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    report["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# ── 本地归一 / 转码（纯本地，ffmpeg）───────────────────────────
def _ffmpeg(args: List[str]) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", *args],
            capture_output=True, text=True, timeout=1800,
        )
    except FileNotFoundError:
        return False, "ffmpeg 不存在"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or "").strip()[-500:]
    return True, ""


def normalize_image(src: Path, dst: Path, size: Tuple[int, int]) -> Path:
    """缩放 + 居中裁剪到清单尺寸（保留 alpha）"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    ok, err = _ffmpeg([
        "-i", str(src),
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
        "-frames:v", "1",
        str(dst),
    ])
    if not ok:
        raise RuntimeError(f"图片归一失败: {err}")
    return dst


def transcode_video(
    src: Path,
    dst: Path,
    *,
    fps: int = 30,
    strip_audio: bool = True,
    width: int = 1280,
) -> Path:
    """转 Ogg Theora（Godot 4 唯一稳妥的视频格式）；默认剥离音轨避免与 BGM 打架"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    args = ["-i", str(src)]
    if strip_audio:
        args.append("-an")
    args += [
        "-c:v", "libtheora", "-q:v", "6",
        "-r", str(fps),
        "-vf", f"scale={width}:-2",
        str(dst),
    ]
    ok, err = _ffmpeg(args)
    if not ok:
        raise RuntimeError(f"视频转码失败: {err}")
    return dst


def convert_audio(src: Path, dst: Path) -> Path:
    """统一成 Ogg Vorbis（循环 bed 由调用方决定是否做 loop 点）"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ok, err = _ffmpeg(["-i", str(src), "-c:a", "libvorbis", "-q:a", "4", str(dst)])
    if not ok:
        raise RuntimeError(f"音频转换失败: {err}")
    return dst


# ── 登记外部产物（Agent 技能 / 外部实现生成后调用）──────────────
def register(
    project_path: Path,
    *,
    task: Dict[str, Any],
    src: Path,
    node_id: str = "",
    keep_raw: bool = True,
    matte: bool = False,
    matte_backend: str = "auto",
    key_color: str = "auto",
) -> Dict[str, Any]:
    """把已生成的素材登记进项目：归一/转码到任务目标路径并写报告

    `matte=True` 时先做本地抠图（立绘透明背景）；抠图失败保留不透明原图并记录原因。
    """
    project_path = Path(project_path)
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"源文件不存在: {src}")
    original = src

    matting_info: Optional[Dict[str, Any]] = None
    if matte and task.get("category") == "image":
        from pi_mode.media import matting

        result = matting.apply_matting(src, key_color=key_color, backend=matte_backend)
        matting_info = result.to_dict()
        if result.ok:
            src = result.dst

    target = str(task.get("target", ""))
    if not target.startswith("res://"):
        raise ValueError(f"任务缺少合法 target: {target!r}")
    dst = project_path / target[len("res://"):]
    dst.parent.mkdir(parents=True, exist_ok=True)

    category = task.get("category", "image")
    if category == "image":
        size = tuple(task.get("params", {}).get("normalize_to", (1280, 720)))
        normalize_image(src, dst, size)
    elif category == "video":
        transcode_video(src, dst)
    else:
        convert_audio(src, dst)

    raw_copy = ""
    if keep_raw:
        raw_dir = project_path.parent / "_media_raw" / project_path.name
        raw_dir.mkdir(parents=True, exist_ok=True)
        raw_copy_path = raw_dir / original.name
        if raw_copy_path.resolve() != original.resolve():
            shutil.copy2(original, raw_copy_path)
        raw_copy = str(raw_copy_path)

    report = load_report(project_path)
    entry = {
        "id": task.get("id"),
        "kind": task.get("kind"),
        "target": target,
        "source": str(original),
        "raw": raw_copy,
        "node_id": node_id,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if matting_info is not None:
        entry["matting"] = matting_info
    report["registered"].append(entry)
    save_report(project_path, report)
    return entry


# ── 执行（骨架）───────────────────────────────────────────────
def run(
    tasks_doc: Dict[str, Any],
    *,
    project_path: Path,
    backend_name: str = "dryrun",
    only_category: Optional[str] = None,
    force: bool = False,
    video_params: Optional[Dict[str, Any]] = None,
    confirm: bool = False,
) -> Dict[str, Any]:
    """按依赖顺序"执行"任务表。

    - 音乐：**不走任何生成后端**，复用 pi_mode.audio 的 plan/cues，只在报告里给
      mrtlib.batch 生产命令与运行时落点（见 pi_mode.media.music）；
      纯音乐任务不会构造后端，也不会因缺 API Key / 缺 --yes 而失败
    - dryrun：只打印调用与参数，状态记为 dryrun
    - 真实后端：必须 `confirm=True`（CLI 的 `--yes`）才允许发起；
      图片「生成 → 下载 → register」；视频「提交任务 → 记入 submitted」，不等待
    - 单项能力缺失记入 failed（附原因），不静默降级；后端整体不可用仍抛 BackendNotAvailable
    """
    project_path = Path(project_path)
    report = load_report(project_path)
    tasks = tasks_doc.get("tasks", [])

    # 只有非音乐任务才需要生成后端：音乐走本地 mrt-toolkit，不应因缺 API Key 而失败
    needs_backend = any(
        t.get("category") != "music"
        and (only_category is None or t.get("category") == only_category)
        for t in tasks
    )
    backend = None
    dryrun = True
    if needs_backend:
        backend = get_backend(backend_name, project_path=project_path)
        dryrun = getattr(backend, "name", "") == "dryrun"
        if not dryrun and not confirm:
            raise BackendNotConfirmed(
                f"后端 {backend_name} 会发起真实生成并计费，必须显式确认（CLI: --yes）"
            )

    for task in tasks:
        if only_category and task.get("category") != only_category:
            report["skipped"].append({"id": task.get("id"), "reason": f"only={only_category}"})
            continue

        # 音乐：永不交给生成后端，也不看缓存（缓存只对后端生成有意义）。
        # 无论目标文件是否已存在，都把"本地 mrt-toolkit 生产"提示写进报告。
        if task.get("category") == "music":
            hint = music.music_hint(project_path, task)
            report["skipped"].append(
                {"id": task.get("id"), "reason": hint["reason"], "music": hint}
            )
            continue

        target = str(task.get("target", ""))
        dst = project_path / target[len("res://"):] if target.startswith("res://") else None
        if dst is not None and dst.exists() and not force:
            report["skipped"].append({"id": task.get("id"), "reason": "目标已存在"})
            continue

        params = dict(task.get("params", {}))
        key = cache_key(task.get("prompt"), params, task.get("target"))
        if not force and cache_get(project_path, key):
            report["skipped"].append({"id": task.get("id"), "reason": "缓存命中"})
            continue

        if task.get("category") == "video":
            vp = dict(video_params or {})
            missing = [k for k in ("model", "duration", "resolution") if not vp.get(k)]
            if missing:
                report["skipped"].append(
                    {"id": task.get("id"), "reason": f"视频需人工确认参数: {', '.join(missing)}"}
                )
                continue
            params.update(vp)

        try:
            if dryrun:
                _dryrun_call(backend, task, params, project_path)
                report["skipped"].append({"id": task.get("id"), "reason": "dryrun"})
                continue

            _generate(backend, task, params, project_path, report, tasks_doc)
            cache_put(
                project_path,
                key,
                {"id": task.get("id"), "at": time.strftime("%Y-%m-%d %H:%M:%S")},
            )
        except BackendNotAvailable as exc:
            report["failed"].append(
                {"id": task.get("id"), "error": f"后端未实现该能力: {exc}"}
            )
        except NotImplementedError:
            report["skipped"].append({"id": task.get("id"), "reason": "dryrun"})
        except Exception as exc:  # 单项失败不影响其他项
            report["failed"].append({"id": task.get("id"), "error": str(exc)})

    save_report(project_path, report)
    return report


def _dryrun_call(backend, task: Dict[str, Any], params: Dict[str, Any], project_path: Path) -> None:
    category = task.get("category")
    prompt = task.get("prompt", "")
    if category == "image":
        post = params.get("postprocess") or []
        if "remove_background" in post:
            cfg = params.get("matting") if isinstance(params.get("matting"), dict) else {}
            print(
                f"  [dryrun] matting: backend={cfg.get('backend', 'auto')} "
                f"key_color={cfg.get('key_color', 'auto')} "
                f"solid_background={bool(cfg.get('solid_background', False))}"
            )
        backend.generate_image(
            prompt,
            aspect_ratio=params.get("aspect_ratio", "auto"),
            area=params.get("area", "2K"),
            references=params.get("references", []),
        )
    elif category == "video":
        backend.image_to_video(
            Path(params.get("first_frame", project_path)),
            prompt,
            model=params.get("model"),
            duration=params.get("duration"),
            resolution=params.get("resolution"),
        )
    else:
        # 音乐任务在 run() 里已被路由到本地 mrt-toolkit，到不了这里
        raise BackendNotAvailable(
            f"{category} 生成：音乐走本地 mrt-toolkit（见 pi_mode.media.music），后端不参与"
        )


# ── 真实生成（后端能力 + 本地归一/登记）──────────────────────
def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _first_frame_path(
    task: Dict[str, Any], tasks_doc: Dict[str, Any], project_path: Path
) -> Optional[Path]:
    """取视频任务依赖的首帧图片（depends_on 指向的图片任务目标）"""
    deps = task.get("depends_on") or []
    if not deps:
        return None
    by_id = {t.get("id"): t for t in tasks_doc.get("tasks", [])}
    for dep_id in deps:
        dep = by_id.get(dep_id)
        if not isinstance(dep, dict):
            continue
        target = str(dep.get("target", ""))
        if not target.startswith("res://"):
            continue
        candidate = Path(project_path) / target[len("res://"):]
        if candidate.exists():
            return candidate
    return None


def _maybe_matte(
    src: Path,
    task: Dict[str, Any],
    params: Dict[str, Any],
    report: Dict[str, Any],
) -> Tuple[Path, Optional[Dict[str, Any]]]:
    """立绘透明背景：postprocess 含 remove_background 时做本地抠图。

    失败不抛异常：保留不透明原图（立绘仍可用），并把原因记进报告 —— 不静默降级。
    """
    post = params.get("postprocess") or []
    if "remove_background" not in post:
        return src, None

    from pi_mode.media import matting

    cfg = params.get("matting") if isinstance(params.get("matting"), dict) else {}
    result = matting.apply_matting(
        src,
        key_color=str(cfg.get("key_color", "auto") or "auto"),
        backend=str(cfg.get("backend", "auto") or "auto"),
    )
    info = result.to_dict()
    if not result.ok:
        report["skipped"].append(
            {
                "id": task.get("id"),
                "reason": f"抠图未完成，保留不透明原图: {result.note}",
            }
        )
        return src, info
    return result.dst, info


def _generate(
    backend,
    task: Dict[str, Any],
    params: Dict[str, Any],
    project_path: Path,
    report: Dict[str, Any],
    tasks_doc: Dict[str, Any],
) -> None:
    """真实生成一项：图片落盘并登记，视频只提交任务"""
    category = task.get("category")
    prompt = task.get("prompt", "")
    task_id = task.get("id")
    backend_name = getattr(backend, "name", "")
    is_minimax = backend_name == "minimax"

    if category == "image":
        kwargs: Dict[str, Any] = {
            "aspect_ratio": params.get("aspect_ratio", "auto"),
            "area": params.get("area", "2K"),
            "references": params.get("references", []),
        }
        matting_cfg = params.get("matting") if isinstance(params.get("matting"), dict) else {}
        if is_minimax:
            kwargs.update(
                size=params.get("size"),
                output_format=params.get("output_format", "png"),
                disable_prompt_enhanced=bool(params.get("disable_prompt_enhanced", False)),
                stem=str(task_id or "image"),
                solid_background=bool(matting_cfg.get("solid_background", False)),
                key_color=str(matting_cfg.get("key_color", "auto") or "auto"),
            )
        src = Path(backend.generate_image(prompt, **kwargs))
        src, matte_info = _maybe_matte(src, task, params, report)
        entry = register(project_path, task=task, src=src, node_id=backend_name)
        if matte_info:
            entry["matting"] = matte_info
        report["generated"].append(entry)
        return

    if category == "video":
        first_frame = _first_frame_path(task, tasks_doc, project_path)
        if first_frame is None:
            report["skipped"].append(
                {"id": task_id, "reason": "首帧缺失：依赖的图片尚未生成或已不在目标路径"}
            )
            return
        kwargs = {
            "model": params.get("model"),
            "duration": params.get("duration"),
            "resolution": params.get("resolution"),
        }
        if is_minimax:
            kwargs.update(
                ratio=params.get("ratio"),
                generate_audio=bool(params.get("generate_audio", False)),
                last_frame=params.get("last_frame"),
            )
        remote_id = backend.image_to_video(first_frame, prompt, **kwargs)
        report["submitted"].append(
            {
                "id": task_id,
                "kind": task.get("kind"),
                "target": task.get("target"),
                "task_id": str(remote_id),
                "backend": backend_name,
                "model": params.get("model"),
                "duration": params.get("duration"),
                "resolution": params.get("resolution"),
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        return

    # 音乐已在 run() 里路由到本地 mrt-toolkit；这里只兜住未知类别
    raise BackendNotAvailable(
        f"{category} 生成：音乐走本地 mrt-toolkit（见 pi_mode.media.music），后端不参与"
    )


def poll_video_task(
    project_path: Path,
    *,
    task_id: str,
    backend_name: str = "minimax",
    media_task_id: Optional[str] = None,
    timeout: float = 1800.0,
    interval: float = 10.0,
    download: bool = True,
) -> Dict[str, Any]:
    """轮询已提交的异步视频任务；成功且给了 media_task_id 时下载并登记到目标路径"""
    project_path = Path(project_path)
    backend = get_backend(backend_name, project_path=project_path)

    if hasattr(backend, "wait_video"):
        info = backend.wait_video(task_id, interval=interval, timeout=timeout)
    else:
        info = backend.query_video(task_id)
    info = info if isinstance(info, dict) else {"status": str(info)}

    result: Dict[str, Any] = {
        "task_id": str(task_id),
        "status": str(info.get("status", "")),
        "url": str(info.get("url", "") or ""),
    }
    if result["status"] != "succeeded" or not download or not media_task_id:
        return result

    doc = _read_json(project_path / "assets" / "media_tasks.json") or {}
    task = next(
        (t for t in doc.get("tasks", []) if t.get("id") == media_task_id), None
    )
    if task is None:
        result["note"] = f"任务表中没有 id={media_task_id}，未登记"
        return result
    if not hasattr(backend, "fetch_video"):
        result["note"] = f"后端 {backend_name} 不支持下载，请手动下载后用 register 登记"
        return result

    src = backend.fetch_video(task_id)
    entry = register(
        project_path, task=task, src=Path(src), node_id=getattr(backend, "name", "")
    )
    report = load_report(project_path)
    report["generated"].append(entry)
    save_report(project_path, report)
    result["registered"] = entry
    return result


__all__ = [
    "cache_key",
    "load_report",
    "save_report",
    "normalize_image",
    "transcode_video",
    "convert_audio",
    "register",
    "run",
    "poll_video_task",
]
