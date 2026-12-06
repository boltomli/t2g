#!/usr/bin/env python3
"""
媒体骨架 - 立绘透明背景链路（纯色背景约束 + 本地抠图后端框架）

问题：MiniMax-H3-Image 明确「暂不支持透明背景」，而 L2 给 portrait 排了
postprocess=["remove_background", "normalize"]。本模块补齐两段：

1. **生成前**：给立绘 prompt 追加"均匀纯色（色键）背景"硬约束，并固定一个色键颜色
2. **生成后**：用本地 ffmpeg 色键把纯色背景抠成 alpha（不引入 Pillow 等新依赖）

抠图后端可插拔（存在即复用）：
    external  委托 pi_mode.assets.remove_background（若外部已实现）
    ffmpeg    本模块实现：四角/边缘采样定色键 → colorkey → despill → alpha 校验
    none      不抠图（保留不透明原图）

设计约束：
- 抠图失败**不抛异常**：返回 ok=False + note，由调用方保留不透明原图并写进报告
  （立绘带纯色背景仍可用；游戏照常可玩）
- 只对"背景是均匀纯色"的图做色键；背景不均匀或接近中性色时明确拒绝，
  避免把主体一起抠掉
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple, runtime_checkable

# ── 色键 ──────────────────────────────────────────────────────
# 只用绿 / 品红 / 蓝：远离肤色与常见暖色服饰，降低误伤主体概率
KEY_COLOR_PALETTE: Tuple[str, ...] = ("#00FF00", "#FF00FF", "#0000FF")

DEFAULT_SIMILARITY = 0.20
DEFAULT_BLEND = 0.08

# 采样点：四角 + 四边中点（表达式用 iw/ih，取 5% 边长的小块缩成 1 像素）
_PATCH = 0.05
_SAMPLE_POINTS: Tuple[Tuple[str, str], ...] = (
    ("tl", "0:0"),
    ("tr", "iw*0.95:0"),
    ("bl", "0:ih*0.95"),
    ("br", "iw*0.95:ih*0.95"),
    ("ml", "0:ih*0.475"),
    ("mr", "iw*0.95:ih*0.475"),
    ("tm", "iw*0.475:0"),
    ("bm", "iw*0.475:ih*0.95"),
)

_CLUSTER_TOLERANCE = 28      # 采样点之间允许的最大通道差
_MIN_CLUSTER = 3             # 至少几个采样点一致才认为背景是纯色
_NEUTRAL_SPREAD = 40         # max-min 小于该值视为中性色（黑/白/灰），拒绝做色键
_MIN_TRANSPARENT = 0.02      # 透明像素占比下限（低于此说明几乎没抠掉）
_MAX_TRANSPARENT = 0.98      # 透明像素占比上限（高于此说明主体被抠掉了）

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


class MattingError(RuntimeError):
    """抠图过程中的硬错误（由 apply_matting 兜底成 ok=False）"""


class MattingNotAvailable(MattingError):
    """抠图后端不可用 / 未实现"""


# ── 结果 ──────────────────────────────────────────────────────
@dataclass
class MatteResult:
    src: Path
    dst: Path
    ok: bool = False
    method: str = ""
    key_color: str = ""
    similarity: float = 0.0
    blend: float = 0.0
    transparent_ratio: float = -1.0
    note: str = ""
    samples: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "src": str(self.src),
            "dst": str(self.dst),
            "ok": self.ok,
            "method": self.method,
            "key_color": self.key_color,
            "similarity": self.similarity,
            "blend": self.blend,
            "transparent_ratio": self.transparent_ratio,
            "note": self.note,
        }


# ── 色键工具 ──────────────────────────────────────────────────
def normalize_key_color(value: Any) -> str:
    """'auto' / 空 → 'auto'；'#RRGGBB' / 'RRGGBB' → '#RRGGBB'；其他抛 ValueError"""
    text = str(value or "").strip()
    if not text or text.lower() == "auto":
        return "auto"
    m = _HEX_RE.match(text)
    if not m:
        raise ValueError(f"色键颜色必须是 #RRGGBB 或 auto，当前 {value!r}")
    return "#" + m.group(1).upper()


def pick_key_color(prompt: str, override: Any = "auto") -> str:
    """确定色键颜色：显式指定优先；否则按 prompt 稳定地选一个调色板颜色。

    稳定（同一 prompt 同一颜色）是为了让缓存 key 与重跑结果一致。
    """
    try:
        explicit = normalize_key_color(override)
    except ValueError:
        explicit = "auto"
    if explicit != "auto":
        return explicit
    import hashlib

    digest = hashlib.md5(str(prompt or "").encode("utf-8")).hexdigest()
    return KEY_COLOR_PALETTE[int(digest[:2], 16) % len(KEY_COLOR_PALETTE)]


def solid_background_suffix(key_color: str) -> str:
    """追加到立绘 prompt 末尾的"纯色背景"硬约束（中英双语，提高遵循度）"""
    color = normalize_key_color(key_color)
    if color == "auto":
        color = KEY_COLOR_PALETTE[0]
    return (
        f"背景必须是均匀的纯色 {color}（色键背景），无渐变、无阴影、无地面、无道具、无场景；"
        f"人物边缘清晰完整；不要透明背景，不要文字与水印。"
        f" | flat solid {color} chroma-key background, no gradient, no shadow, "
        f"no props, no scenery, crisp subject edges, no text, no watermark"
    )


def with_solid_background(prompt: str, key_color: str) -> str:
    """给 prompt 追加纯色背景约束（已含同样约束时不重复追加）"""
    text = str(prompt or "").strip()
    suffix = solid_background_suffix(key_color)
    if "色键背景" in text or "chroma-key background" in text:
        return text
    return f"{text}；{suffix}" if text else suffix


def key_sidecar_path(src: Any) -> Path:
    """色键旁注文件：记录生成时要求的背景色，供抠图在采样失败时兜底"""
    p = Path(str(src))
    return p.with_name(p.name + ".key.json")


def write_key_sidecar(src: Any, key_color: str, **extra: Any) -> Path:
    path = key_sidecar_path(src)
    payload = {"key_color": normalize_key_color(key_color)}
    payload.update(extra)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_key_sidecar(src: Any) -> str:
    path = key_sidecar_path(src)
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    try:
        return normalize_key_color(data.get("key_color")) if isinstance(data, dict) else ""
    except ValueError:
        return ""


# ── ffmpeg 基础 ───────────────────────────────────────────────
def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _run_bytes(cmd: Sequence[str], timeout: int = 600) -> bytes:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise MattingNotAvailable("ffmpeg 不存在（PATH 中未找到）") from exc
    except subprocess.TimeoutExpired as exc:
        raise MattingError("ffmpeg 超时") from exc
    except Exception as exc:  # noqa: BLE001
        raise MattingError(f"ffmpeg 调用失败: {exc}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()[-500:]
        raise MattingError(f"ffmpeg 退出码 {proc.returncode}: {err}")
    return proc.stdout or b""


def sample_background(src: Any) -> List[Tuple[str, Tuple[int, int, int]]]:
    """在四角与四边中点各取 5% 小块并缩成 1 像素，返回 [(name, (r,g,b)), ...]"""
    chains: List[str] = []
    labels: List[str] = []
    for i, (_, pos) in enumerate(_SAMPLE_POINTS):
        x, y = pos.split(":")
        chains.append(
            f"[0:v]crop=iw*{_PATCH}:ih*{_PATCH}:{x}:{y},scale=1:1,format=rgb24[s{i}]"
        )
        labels.append(f"[s{i}]")
    graph = ";".join(chains) + ";" + "".join(labels) + f"hstack=inputs={len(labels)}"
    out = _run_bytes([
        "ffmpeg", "-v", "error", "-i", str(src),
        "-filter_complex", graph,
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ])
    need = 3 * len(_SAMPLE_POINTS)
    if len(out) < need:
        raise MattingError(f"背景采样输出不足（{len(out)} < {need} 字节）")
    return [
        (name, (out[i * 3], out[i * 3 + 1], out[i * 3 + 2]))
        for i, (name, _) in enumerate(_SAMPLE_POINTS)
    ]


def _channel_distance(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def dominant_key(
    samples: Sequence[Tuple[str, Tuple[int, int, int]]],
    *,
    tolerance: int = _CLUSTER_TOLERANCE,
    min_cluster: int = _MIN_CLUSTER,
) -> Tuple[Optional[Tuple[int, int, int]], int]:
    """找"彼此最接近"的一簇采样点，返回 (平均色, 簇大小)。

    半身像常有一两个采样点落在头发/肩膀上，所以不要求全部一致，
    只要有 >= min_cluster 个点互相接近就认为背景是纯色。
    """
    best: List[Tuple[int, int, int]] = []
    for _, base in samples:
        cluster = [c for _, c in samples if _channel_distance(base, c) <= tolerance]
        if len(cluster) > len(best):
            best = cluster
    if len(best) < min_cluster:
        return None, len(best)
    mean = tuple(int(round(sum(c[i] for c in best) / len(best))) for i in range(3))
    return mean, len(best)  # type: ignore[return-value]


def is_neutral(rgb: Tuple[int, int, int], spread: int = _NEUTRAL_SPREAD) -> bool:
    """接近黑/白/灰的颜色不适合做色键（会误伤主体）"""
    return max(rgb) - min(rgb) < spread


def to_hex(rgb: Tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % rgb


def alpha_ratio(path: Any, grid: int = 64) -> float:
    """抽检透明像素占比（把 alpha 平面缩到 grid×grid 后统计 < 128 的像素）"""
    out = _run_bytes([
        "ffmpeg", "-v", "error", "-i", str(path),
        "-vf", f"alphaextract,scale={grid}:{grid}",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ])
    if not out:
        return -1.0
    return sum(1 for b in out if b < 128) / len(out)


def _despill_for(rgb: Tuple[int, int, int]) -> str:
    """绿幕 / 蓝幕才加 despill（ffmpeg 的 despill 只支持 green / blue）"""
    r, g, b = rgb
    if g > r + 30 and g > b + 30:
        return "despill=type=green:mix=0.5:expand=0.1"
    if b > r + 30 and b > g + 30:
        return "despill=type=blue:mix=0.5:expand=0.1"
    return ""


# ── 后端 ──────────────────────────────────────────────────────
@runtime_checkable
class MattingBackend(Protocol):
    name: str

    def remove_background(
        self,
        src: Path,
        dst: Path,
        *,
        key_color: str = "auto",
        similarity: float = DEFAULT_SIMILARITY,
        blend: float = DEFAULT_BLEND,
    ) -> MatteResult: ...


class NoopMattingBackend:
    """不抠图：保留不透明原图（显式选择或无任何可用后端时的兜底）"""

    name = "none"

    def remove_background(
        self,
        src: Path,
        dst: Path,
        *,
        key_color: str = "auto",
        similarity: float = DEFAULT_SIMILARITY,
        blend: float = DEFAULT_BLEND,
    ) -> MatteResult:
        return MatteResult(
            src=Path(src), dst=Path(src), ok=False, method="none",
            note="抠图后端为 none：保留不透明原图",
        )


class ExternalMattingBackend:
    """委托外部已实现的 pi_mode.assets.remove_background（存在即复用）"""

    name = "external"
    ENTRYPOINTS = ("remove_background", "remove_image_background")

    def __init__(self) -> None:
        import importlib

        from pi_mode.media import compat

        if not compat.module_available("pi_mode.assets"):
            raise MattingNotAvailable("未探测到 pi_mode.assets，无法委托外部抠图")
        module = importlib.import_module("pi_mode.assets")
        fn = None
        for entry in self.ENTRYPOINTS:
            candidate = getattr(module, entry, None)
            if callable(candidate):
                fn = candidate
                break
        if fn is None:
            raise MattingNotAvailable(
                f"pi_mode.assets 未提供抠图入口（尝试过: {', '.join(self.ENTRYPOINTS)}）"
            )
        self._fn = fn

    def remove_background(
        self,
        src: Path,
        dst: Path,
        *,
        key_color: str = "auto",
        similarity: float = DEFAULT_SIMILARITY,
        blend: float = DEFAULT_BLEND,
    ) -> MatteResult:
        src, dst = Path(src), Path(dst)
        out = Path(str(self._fn(src)))
        if not out.is_file():
            raise MattingError(f"外部抠图未产出文件: {out}")
        if out.resolve() != dst.resolve():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(out, dst)
        ratio = alpha_ratio(dst) if ffmpeg_available() else -1.0
        return MatteResult(
            src=src, dst=dst, ok=True, method="external",
            key_color=str(key_color), transparent_ratio=ratio,
            note="委托 pi_mode.assets 抠图",
        )


class FfmpegChromaKeyBackend:
    """本地色键抠图：采样定色键 → colorkey → despill → alpha 校验"""

    name = "ffmpeg"

    def remove_background(
        self,
        src: Path,
        dst: Path,
        *,
        key_color: str = "auto",
        similarity: float = DEFAULT_SIMILARITY,
        blend: float = DEFAULT_BLEND,
    ) -> MatteResult:
        src, dst = Path(src), Path(dst)
        samples = sample_background(src)
        sample_info = [{"point": n, "rgb": list(c)} for n, c in samples]

        detected, cluster_size = dominant_key(samples)
        explicit = normalize_key_color(key_color)
        sidecar = read_key_sidecar(src)

        if detected is not None and not is_neutral(detected):
            rgb = detected
            source = f"采样（{cluster_size}/{len(samples)} 个点一致）"
        elif explicit != "auto":
            rgb = tuple(int(explicit[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[assignment]
            source = "显式指定"
        elif sidecar and sidecar != "auto":
            rgb = tuple(int(sidecar[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[assignment]
            source = "生成时记录的色键（旁注文件）"
        elif detected is not None:
            return MatteResult(
                src=src, dst=src, ok=False, method=self.name,
                key_color=to_hex(detected), samples=sample_info,
                note="背景接近中性色（黑/白/灰），色键会误伤主体，已拒绝抠图",
            )
        else:
            return MatteResult(
                src=src, dst=src, ok=False, method=self.name, samples=sample_info,
                note=(
                    f"背景不是均匀纯色（最多只有 {cluster_size} 个采样点一致），"
                    "无法色键抠图；请重新生成并要求纯色背景"
                ),
            )

        color = to_hex(rgb)
        chain = [
            "format=rgba",
            f"colorkey=0x{color[1:]}:similarity={similarity}:blend={blend}",
        ]
        despill = _despill_for(rgb)
        if despill:
            chain.append(despill)
        chain.append("format=rgba")

        dst.parent.mkdir(parents=True, exist_ok=True)
        _run_bytes([
            "ffmpeg", "-v", "error", "-y", "-i", str(src),
            "-vf", ",".join(chain),
            "-frames:v", "1", str(dst),
        ])

        ratio = alpha_ratio(dst)
        if ratio < 0:
            return MatteResult(
                src=src, dst=src, ok=False, method=self.name, key_color=color,
                similarity=similarity, blend=blend, samples=sample_info,
                note="产物缺少 alpha 通道，无法确认抠图结果",
            )
        if ratio < _MIN_TRANSPARENT:
            return MatteResult(
                src=src, dst=src, ok=False, method=self.name, key_color=color,
                similarity=similarity, blend=blend, transparent_ratio=ratio,
                samples=sample_info,
                note=f"透明像素仅 {ratio:.1%}，背景几乎没被抠掉；请调大 similarity 或换色键",
            )
        if ratio > _MAX_TRANSPARENT:
            return MatteResult(
                src=src, dst=src, ok=False, method=self.name, key_color=color,
                similarity=similarity, blend=blend, transparent_ratio=ratio,
                samples=sample_info,
                note=f"透明像素 {ratio:.1%}，主体可能被一起抠掉；请调小 similarity 或换色键",
            )

        return MatteResult(
            src=src, dst=dst, ok=True, method=self.name, key_color=color,
            similarity=similarity, blend=blend, transparent_ratio=ratio,
            samples=sample_info,
            note=f"色键 {color}（{source}），透明像素 {ratio:.1%}",
        )


def get_matte_backend(name: str = "auto") -> MattingBackend:
    """按名字取抠图后端；auto = 外部已实现优先 → ffmpeg → none"""
    key = (name or "auto").strip().lower()
    if key == "none":
        return NoopMattingBackend()
    if key == "ffmpeg":
        if not ffmpeg_available():
            raise MattingNotAvailable("未找到 ffmpeg，无法本地抠图")
        return FfmpegChromaKeyBackend()
    if key == "external":
        return ExternalMattingBackend()
    if key == "auto":
        try:
            return ExternalMattingBackend()
        except MattingNotAvailable:
            pass
        if ffmpeg_available():
            return FfmpegChromaKeyBackend()
        return NoopMattingBackend()
    raise MattingNotAvailable(
        f"未知抠图后端: {name}（可选: auto | ffmpeg | external | none）"
    )


def apply_matting(
    src: Any,
    dst: Any = None,
    *,
    key_color: str = "auto",
    similarity: float = DEFAULT_SIMILARITY,
    blend: float = DEFAULT_BLEND,
    backend: str = "auto",
) -> MatteResult:
    """把 src 抠成透明背景并写到 dst（默认 src 同目录 <stem>_matte.png）。

    **不抛异常**：任何失败都返回 ok=False + note，dst 回落到 src，
    由调用方保留不透明原图并把 note 写进报告。
    """
    src_path = Path(str(src))
    if not src_path.is_file():
        return MatteResult(
            src=src_path, dst=src_path, ok=False, method="none",
            note=f"源文件不存在: {src_path}",
        )
    dst_path = Path(str(dst)) if dst else src_path.with_name(f"{src_path.stem}_matte.png")

    try:
        impl = get_matte_backend(backend)
    except MattingNotAvailable as exc:
        return MatteResult(
            src=src_path, dst=src_path, ok=False, method="none", note=str(exc)
        )

    try:
        return impl.remove_background(
            src_path, dst_path,
            key_color=key_color, similarity=similarity, blend=blend,
        )
    except MattingNotAvailable as exc:
        return MatteResult(
            src=src_path, dst=src_path, ok=False, method="none", note=str(exc)
        )
    except Exception as exc:  # noqa: BLE001 - 抠图失败不影响素材可用
        return MatteResult(
            src=src_path, dst=src_path, ok=False,
            method=getattr(impl, "name", ""), note=f"抠图失败: {exc}",
        )


__all__ = [
    "KEY_COLOR_PALETTE",
    "DEFAULT_SIMILARITY",
    "DEFAULT_BLEND",
    "MatteResult",
    "MattingBackend",
    "MattingError",
    "MattingNotAvailable",
    "NoopMattingBackend",
    "ExternalMattingBackend",
    "FfmpegChromaKeyBackend",
    "normalize_key_color",
    "pick_key_color",
    "solid_background_suffix",
    "with_solid_background",
    "key_sidecar_path",
    "write_key_sidecar",
    "read_key_sidecar",
    "sample_background",
    "dominant_key",
    "is_neutral",
    "to_hex",
    "alpha_ratio",
    "ffmpeg_available",
    "get_matte_backend",
    "apply_matting",
]
