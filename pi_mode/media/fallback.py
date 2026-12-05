#!/usr/bin/env python3
"""
媒体骨架 - 代码兜底素材（无需任何外部服务）

- 占位 BGM：ffmpeg 合成低频氛围 pad + 淡入淡出（保证 audio cues 不空）
- 剪影 PNG：ffmpeg 画带 alpha 的头肩剪影（运行时程序化剪影才是主路径，此项可选）

全部只用 ffmpeg，不引入 Pillow 等新依赖。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Dict, Optional, Tuple

# mood → 合成参数（外部若已有 pi_mode.audio 的 mood 词库，以外部为准）
MOOD_SYNTH: Dict[str, Dict[str, float]] = {
    "calm": {"freq": 110.0, "noise": 0.015, "cutoff": 380.0},
    "bleak": {"freq": 82.0, "noise": 0.030, "cutoff": 300.0},
    "tense": {"freq": 146.0, "noise": 0.045, "cutoff": 620.0},
    "sorrow": {"freq": 98.0, "noise": 0.020, "cutoff": 340.0},
    "warm": {"freq": 130.0, "noise": 0.012, "cutoff": 460.0},
    "mystic": {"freq": 123.0, "noise": 0.035, "cutoff": 520.0},
}


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _run(cmd: list) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        return False, "ffmpeg 不存在（PATH 中未找到）"
    except subprocess.TimeoutExpired:
        return False, "ffmpeg 超时"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or "").strip()[-500:]
    return True, ""


def make_placeholder_bed(
    dst: Path,
    *,
    seconds: int = 30,
    mood: str = "calm",
) -> Path:
    """合成一段占位氛围音乐（纯本地、零成本）"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    params = MOOD_SYNTH.get(mood, MOOD_SYNTH["calm"])
    fade = min(2.0, max(0.5, seconds / 15))
    graph = (
        f"[0]lowpass=f={params['cutoff']},volume=0.4[a];"
        f"[a][1]amix=inputs=2,afade=t=in:d={fade},"
        f"afade=t=out:st={max(0, seconds - fade)}:d={fade}[o]"
    )
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency={params['freq']}:duration={seconds}",
        "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:a={params['noise']}",
        "-filter_complex", graph,
        "-map", "[o]",
        "-c:a", "libvorbis", "-q:a", "3",
        str(dst),
    ]
    ok, err = _run(cmd)
    if not ok:
        raise RuntimeError(f"占位 BGM 合成失败: {err}")
    return dst


def make_silhouette(
    dst: Path,
    *,
    size: Tuple[int, int] = (512, 1024),
    color: str = "black@0.85",
) -> Path:
    """生成带 alpha 的头肩剪影 PNG（可选；运行时程序化剪影优先）"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    head = int(w * 0.34)
    head_x = (w - head) // 2
    head_y = int(h * 0.10)
    body_w = int(w * 0.72)
    body_x = (w - body_w) // 2
    body_y = int(h * 0.30)
    filters = (
        f"drawbox=x={head_x}:y={head_y}:w={head}:h={head}:color={color}:t=fill,"
        f"drawbox=x={head_x + head // 6}:y={head_y - head // 8}:w={head - head // 3}:h={head}:color={color}:t=fill,"
        f"drawbox=x={body_x}:y={body_y}:w={body_w}:h={h - body_y}:color={color}:t=fill"
    )
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=black@0.0:s={w}x{h},format=rgba",
        "-filter_complex", f"[0]{filters}",
        "-frames:v", "1",
        str(dst),
    ]
    ok, err = _run(cmd)
    if not ok:
        raise RuntimeError(f"剪影生成失败: {err}")
    return dst


def placeholder_bed_for_mood(mood: Optional[str]) -> Dict[str, float]:
    return MOOD_SYNTH.get((mood or "calm").strip().lower(), MOOD_SYNTH["calm"])


__all__ = [
    "MOOD_SYNTH",
    "ffmpeg_available",
    "make_placeholder_bed",
    "make_silhouette",
    "placeholder_bed_for_mood",
]
