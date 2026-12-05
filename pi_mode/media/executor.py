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

from pi_mode.media.backends.base import BackendNotAvailable, get_backend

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
        return {"version": 1, "generated": [], "skipped": [], "failed": [], "registered": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("generated", "skipped", "failed", "registered"):
                data.setdefault(key, [])
            return data
    except Exception:
        pass
    return {"version": 1, "generated": [], "skipped": [], "failed": [], "registered": []}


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
) -> Dict[str, Any]:
    """把已生成的素材登记进项目：归一/转码到任务目标路径并写报告"""
    project_path = Path(project_path)
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"源文件不存在: {src}")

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
        raw_copy_path = raw_dir / src.name
        if raw_copy_path.resolve() != src.resolve():
            shutil.copy2(src, raw_copy_path)
        raw_copy = str(raw_copy_path)

    report = load_report(project_path)
    entry = {
        "id": task.get("id"),
        "kind": task.get("kind"),
        "target": target,
        "source": str(src),
        "raw": raw_copy,
        "node_id": node_id,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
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
) -> Dict[str, Any]:
    """按依赖顺序"执行"任务表。

    - dryrun：只打印调用与参数，状态记为 dryrun
    - 其他后端：未实现 / 需要第三方 API 时抛 BackendNotAvailable（不静默降级）
    """
    project_path = Path(project_path)
    backend = get_backend(backend_name)
    report = load_report(project_path)
    dryrun = getattr(backend, "name", "") == "dryrun"

    for task in tasks_doc.get("tasks", []):
        if only_category and task.get("category") != only_category:
            report["skipped"].append({"id": task.get("id"), "reason": f"only={only_category}"})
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

            raise BackendNotAvailable(
                f"后端 {backend_name} 未实现真实生成；请用 register 登记外部产物"
            )
        except BackendNotAvailable:
            raise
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
        backend.generate_music(prompt, instrumental=params.get("instrumental", True))


__all__ = [
    "cache_key",
    "load_report",
    "save_report",
    "normalize_image",
    "transcode_video",
    "convert_audio",
    "register",
    "run",
]
