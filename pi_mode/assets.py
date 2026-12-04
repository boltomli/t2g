#!/usr/bin/env python3
"""
素材清单（assets/manifest.json）

游戏能跑，但不"好看"——因为没有任何美术素材。本模块把「需要哪些图」显式列出来，
交给任何一种图像生成方式（本地模型 / 云 API / 手绘）去产出，命名与运行时约定一致，
丢进 res://images/ 就自动生效，没有素材时继续用色块/剪影占位。

约定（与 vn_templates.py 的运行时一致）：
  背景    res://images/bg_<safe(location)>.png   1920x1080，无人脸，无文字
  立绘    res://images/portrait_<safe(name)>.png  512x1024 透明背景，半身或全身
  可选表情 res://images/portrait_<safe(name)>_<emotion>.png

用法：
    python -m pi_mode.assets generated_games/xxx_vn
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).parent.parent))

EMOTIONS = ["neutral", "angry", "sad"]
BACKGROUND_HINTS = "cinematic, empty, no people, no text, muted palette"


# 路径不安全字符（Windows 文件名禁用集 + 空白）；中文等 Unicode 字符保留
_UNSAFE = re.compile(r'[\\/:*?"<>|\s]+')


def safe_id(name: str) -> str:
    """与 GDScript `_safe_id` 保持同一规则：只把路径不安全字符换成下划线。

    注意必须保留中文：地点/角色名大多是中文，若只留 ASCII 会全部退化成 default，
    导致所有地点共用一张背景。
    """
    out = _UNSAFE.sub("_", name or "").strip("_")
    return out or "default"


def build_manifest(story: Dict[str, Any], characters: Dict[str, Any],
                   design: Dict[str, Any] | None = None) -> Dict[str, Any]:
    design = design or {}
    world = story.get("title", "")
    atmosphere = story.get("atmosphere", "")

    backgrounds: List[Dict[str, Any]] = []
    seen = set()
    for chapter in story.get("chapters", []) or []:
        location = str(chapter.get("location", "") or "")
        if not location:
            continue
        sid = safe_id(location)
        if sid in seen:
            continue
        seen.add(sid)
        backgrounds.append({
            "id": f"bg_{sid}",
            "kind": "background",
            "path": f"res://images/bg_{sid}.png",
            "size": [1920, 1080],
            "location": location,
            "chapters": [c.get("id") for c in story.get("chapters", [])
                         if c.get("location") == location],
            "prompt": f"{location}, {world}, {atmosphere}, {BACKGROUND_HINTS}",
            "required": False,
            "fallback": "按地点名派生的纯色渐变块（运行时自动）",
        })

    portraits: List[Dict[str, Any]] = []
    for name, info in (characters or {}).items():
        sid = safe_id(name)
        role = info.get("role", "")
        traits = "、".join(info.get("traits", [])[:3])
        portraits.append({
            "id": f"portrait_{sid}",
            "kind": "portrait",
            "path": f"res://images/portrait_{sid}.png",
            "size": [512, 1024],
            "character": name,
            "variants": [{"emotion": e, "path": f"res://images/portrait_{sid}_{e}.png"}
                         for e in EMOTIONS],
            "prompt": f"{name}, {role}, {traits}, half-body portrait, transparent background, "
                      f"single consistent art style matching {world}",
            "required": False,
            "fallback": "角色色块剪影 + 名牌（运行时自动）",
        })

    audio = {
        "beds": "audio/plan.json 的 bed_* 项（mrt-toolkit 预生成）",
        "stingers": "audio/plan.json 的 stinger_* 项",
        "sfx": "程序化合成（打字/选择/解锁），无需素材",
        "target_dir": "res://audio/",
    }

    summary = {
        "backgrounds": len(backgrounds),
        "portraits": len(portraits),
        "required": 0,
        "optional": len(backgrounds) + len(portraits),
    }

    return {
        "version": 1,
        "story": world,
        "generated_by": "Text2Game assets manifest",
        "textures_dir": "res://images/",
        "conventions": {
            "background": "1920x1080，无人物、无文字；按地点命名 bg_<id>.png",
            "portrait": "512x1024，透明背景；按角色命名 portrait_<id>.png，可选表情 _neutral/_angry/_sad",
            "naming": "非字母数字字符转下划线（与运行时 _safe_id 一致）",
        },
        "assets": backgrounds + portraits,
        "audio": audio,
        "summary": summary,
        "note": "所有素材都是可选的：缺失时运行时用色块/剪影占位，游戏照常可玩。",
    }


def write_manifest(project_path: Path, story: Dict[str, Any], characters: Dict[str, Any],
                   design: Dict[str, Any] | None = None) -> Path:
    out_dir = Path(project_path) / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(story, characters, design)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_readme(out_dir, manifest)
    return out_dir / "manifest.json"


def _write_readme(out_dir: Path, manifest: Dict[str, Any]) -> None:
    lines = [
        "# 素材清单",
        "",
        "本目录由 `pi_mode/assets.py` 生成，只描述**需要什么素材**，不含图片。"
        "所有素材都可选：缺失时运行时用色块/剪影占位，游戏照常可玩。",
        "",
        f"- 背景 {manifest['summary']['backgrounds']} 张 · 立绘 {manifest['summary']['portraits']} 张",
        "",
        "## 放置位置",
        "",
        "```",
        "<project>/images/bg_<location_id>.png       # 1920x1080，无人物无文字",
        "<project>/images/portrait_<name_id>.png     # 512x1024，透明背景",
        "<project>/audio/<stem>.ogg                  # 见 audio/README.md",
        "```",
        "",
        "`<id>` 的规则：非字母数字字符转下划线（与运行时 `_safe_id` 一致），"
        "具体值见 `manifest.json` 的 `path` 字段。",
        "",
        "## 生成建议",
        "",
        "`manifest.json` 里每项都带 `prompt`，可直接喂给图像模型；也可以手绘或买素材。"
        "建议先只做**主要角色 1–2 张 + 主要地点 2–3 张**，其余保持占位，风格统一比数量重要。",
        "",
        "## 清单",
        "",
    ]
    for asset in manifest["assets"]:
        lines.append(f"- `{asset['path']}` — {asset['kind']}"
                     f"（{'背景' if asset['kind'] == 'background' else '立绘'}："
                     f"{asset.get('location') or asset.get('character')}）")
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="生成素材清单（assets/manifest.json）")
    parser.add_argument("project", help="VN 项目目录")
    args = parser.parse_args()

    project = Path(args.project)
    data = project / "data"
    story = json.loads((data / "story.json").read_text(encoding="utf-8"))
    characters = json.loads((data / "characters.json").read_text(encoding="utf-8"))
    design_path = data / "design.json"
    design = json.loads(design_path.read_text(encoding="utf-8")) if design_path.exists() else {}

    path = write_manifest(project, story, characters, design)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    print(f"[assets] 背景 {manifest['summary']['backgrounds']} 张 · 立绘 {manifest['summary']['portraits']} 张")
    print(f"[assets] 清单: {path}")


if __name__ == "__main__":
    main()
