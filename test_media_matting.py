#!/usr/bin/env python3
"""
立绘透明背景链路测试（纯本地，零 API 调用）

覆盖：
1. 色键工具：归一化 / 稳定选色 / 纯色背景约束不重复追加
2. L2 计划：portrait 声明 solid_background + matting
3. ffmpeg 色键抠图：纯色背景 → 透明；非均匀 / 中性色背景明确拒绝
4. 色键旁注文件读写
5. executor.register --matte：抠图后归一，登记项带 matting，原件保留未抠版本
6. CLI matte 子命令冒烟
7. dryrun 只声明抠图意图，不产生任何文件

运行: uv run python -m pytest test_media_matting.py -v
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

from pi_mode.media import executor, matting
from pi_mode.media.contracts import MediaPlan
from pi_mode.media.plan import plan_tasks

PROJECT_ROOT = Path(__file__).parent


# ── 测试素材（纯 ffmpeg 合成）──────────────────────────────────
def _make_image(dst, *, bg="0x00FF00", size=(256, 512), box="red"):
    """纯色背景 + 居中色块（模拟"纯色背景上的主体"）"""
    w, h = size
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c={bg}:s={w}x{h}",
        "-vf", f"drawbox=x={w // 4}:y={h // 4}:w={w // 2}:h={h // 2}:color={box}:t=fill",
        "-frames:v", "1", str(dst),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return Path(dst)


def _make_noise(dst, size=(256, 512)):
    """噪声背景：模拟背景不是纯色的情况"""
    w, h = size
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=0x808080:s={w}x{h},noise=alls=100:allf=u",
        "-frames:v", "1", str(dst),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return Path(dst)


def _rgb(hex_color: str):
    return tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))


def _near(a: str, b: str, tolerance: int = 4) -> bool:
    return max(abs(x - y) for x, y in zip(_rgb(a), _rgb(b))) <= tolerance


def _need_ffmpeg() -> bool:
    if matting.ffmpeg_available():
        return True
    print("  (跳过：无 ffmpeg)")
    return False


def _portrait_plan() -> dict:
    return {
        "style": "写实电影感",
        "tier": "standard",
        "chapter_locations": [{"chapter": "chapter_01", "location": "车厂"}],
        "items": [
            {"kind": "portrait", "bind": {"character": "祥子"},
             "prompt": "车夫半身像", "priority": 1, "reason": "主角"},
        ],
        "skipped": [],
    }


# ── 1. 色键工具 ───────────────────────────────────────────────
def test_key_color_helpers():
    assert matting.normalize_key_color("auto") == "auto"
    assert matting.normalize_key_color("") == "auto"
    assert matting.normalize_key_color("#00ff00") == "#00FF00"
    assert matting.normalize_key_color("0000FF") == "#0000FF"
    try:
        matting.normalize_key_color("green")
    except ValueError:
        pass
    else:
        raise AssertionError("非法色键必须报错")

    a = matting.pick_key_color("车夫半身像")
    b = matting.pick_key_color("车夫半身像")
    assert a == b, "同一 prompt 必须选同一色键（保证缓存与重跑一致）"
    assert a in matting.KEY_COLOR_PALETTE, a
    assert matting.pick_key_color("x", "#FF00FF") == "#FF00FF", "显式指定优先"

    suffix = matting.solid_background_suffix("#00FF00")
    assert "#00FF00" in suffix and "色键背景" in suffix
    once = matting.with_solid_background("车夫半身像", "#00FF00")
    assert once.startswith("车夫半身像")
    twice = matting.with_solid_background(once, "#00FF00")
    assert twice == once, "已含约束时不得重复追加"


# ── 2. L2 计划声明 ────────────────────────────────────────────
def test_plan_portrait_declares_matting():
    doc = plan_tasks(MediaPlan.from_dict(_portrait_plan()),
                     tier="full", max_images=5, max_videos=0, max_music=0)
    task = next(t for t in doc["tasks"] if t["kind"] == "portrait")
    assert "remove_background" in task["params"]["postprocess"]
    cfg = task["params"]["matting"]
    assert cfg["solid_background"] is True, "立绘必须要求纯色背景"
    assert cfg["key_color"] == "auto"
    assert cfg["backend"] == "auto"


# ── 3. 色键抠图 ───────────────────────────────────────────────
def test_chroma_key_makes_transparent():
    if not _need_ffmpeg():
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        src = _make_image(tmp / "green.png")
        result = matting.apply_matting(src, backend="ffmpeg")
        assert result.ok, f"纯色背景应能抠图: {result.note}"
        # 采样经 YUV→RGB 转换会有 ±1~2 的误差，色键相似度足以覆盖
        assert _near(result.key_color, "#00FF00"), result.key_color
        assert 0.3 < result.transparent_ratio < 0.95, result.transparent_ratio
        assert result.dst.exists() and result.dst != src
        # 产物必须真的带 alpha（透明像素占比复测一致）
        assert abs(matting.alpha_ratio(result.dst) - result.transparent_ratio) < 0.05
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_non_uniform_background_rejected():
    if not _need_ffmpeg():
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        src = _make_noise(tmp / "noise.png")
        result = matting.apply_matting(src, backend="ffmpeg")
        assert not result.ok, "非纯色背景必须拒绝，而不是硬抠"
        assert result.dst == src, "失败时不得产出半成品"
        assert "纯色" in result.note or "中性色" in result.note, result.note
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_neutral_background_rejected():
    if not _need_ffmpeg():
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        src = _make_image(tmp / "white.png", bg="0xFFFFFF")
        result = matting.apply_matting(src, backend="ffmpeg")
        assert not result.ok, "白/灰/黑背景做色键会误伤主体，必须拒绝"
        assert "中性色" in result.note, result.note
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_missing_source_is_not_fatal():
    result = matting.apply_matting(Path("does-not-exist.png"), backend="ffmpeg")
    assert not result.ok and "不存在" in result.note


# ── 4. 色键旁注 ───────────────────────────────────────────────
def test_key_sidecar_roundtrip():
    tmp = Path(tempfile.mkdtemp())
    try:
        src = tmp / "img.png"
        src.write_bytes(b"x")
        path = matting.write_key_sidecar(src, "#ff00ff", model="MiniMax-H3-Image")
        assert path.name == "img.png.key.json", path.name
        assert matting.read_key_sidecar(src) == "#FF00FF"
        assert matting.read_key_sidecar(tmp / "other.png") == ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 5. register --matte ───────────────────────────────────────
def test_register_with_matte_keeps_original_raw():
    if not _need_ffmpeg():
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = tmp / "proj"
        (proj / "assets").mkdir(parents=True)
        task = {
            "id": "portrait_祥子",
            "kind": "portrait",
            "category": "image",
            "target": "res://resources/images/portrait_祥子.png",
            "params": {"normalize_to": [512, 1024]},
        }
        src = _make_image(tmp / "raw.png", size=(512, 1024))
        entry = executor.register(
            proj, task=task, src=src, keep_raw=True, matte=True, matte_backend="ffmpeg"
        )
        assert entry["matting"]["ok"] is True, entry["matting"]
        dst = proj / entry["target"][len("res://"):]
        assert dst.exists(), f"目标文件应存在: {dst}"
        assert matting.alpha_ratio(dst) > 0.3, "登记后的立绘必须带透明背景"
        assert Path(entry["raw"]).name == "raw.png", "原件应是未抠图的原图"
        assert entry["source"] == str(src)
        report = executor.load_report(proj)
        assert any(r["id"] == task["id"] for r in report["registered"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 6. CLI ────────────────────────────────────────────────────
def test_cli_matte_smoke():
    if not _need_ffmpeg():
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        src = _make_image(tmp / "green.png")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        r = subprocess.run(
            [sys.executable, "-m", "pi_mode.media", str(tmp), "matte",
             "--src", str(src), "--backend", "ffmpeg"],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180, env=env,
        )
        assert r.returncode == 0, r.stderr
        assert "成功" in r.stdout, r.stdout
        assert (tmp / "green_matte.png").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 7. dryrun ─────────────────────────────────────────────────
def test_dryrun_declares_matting_without_files():
    tmp = Path(tempfile.mkdtemp())
    try:
        proj = tmp / "proj"
        (proj / "assets").mkdir(parents=True)
        doc = plan_tasks(MediaPlan.from_dict(_portrait_plan()), project_path=proj,
                         tier="full", max_images=5, max_videos=0, max_music=0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            report = executor.run(doc, project_path=proj, backend_name="dryrun")
        assert report["skipped"], "dryrun 应全部记为 skipped"
        assert "matting" in buf.getvalue(), "dryrun 必须声明抠图意图"
        assert not list(proj.rglob("*.png")), "dryrun 不得产生任何图片"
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
