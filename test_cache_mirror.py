#!/usr/bin/env python3
"""
缓存镜像与素材运行时兜底测试

背景：真实 LLM 缓存在 .cache/vn，任何"顺手清一下缓存"的动作都会让下一次
生成重新调 LLM（一次十几分钟）。这里守护两件事：
1) 写缓存时在 generated_games/_cache_backup/ 留镜像，主目录被清空后能自愈回填；
2) 素材运行时兜底：没跑 --import 时图片/音频也要能加载。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def test_cache_backup_mirror():
    """主目录被外部清理掉后，从镜像回填，不必重新调 LLM"""
    import tempfile
    from pi_mode.generators.base import CacheManager, cache_backup_dir

    with tempfile.TemporaryDirectory() as tmp:
        main = Path(tmp) / "main"
        backup = Path(tmp) / "backup"
        cache = CacheManager(main, backup_dir=backup)
        key = cache.get_cache_key({"story": "夏天"}, prefix="mirror")
        cache.save_to_cache(key, {"ok": True}, preview="镜像")

        assert (backup / f"{key}.json").exists(), "镜像文件未写入"

        # 模拟外部清理工具把主目录扫空
        for f in main.glob("*.json"):
            f.unlink()

        loaded = cache.load_from_cache(key)
        assert loaded == {"ok": True}, "镜像回填后应能取到结果"
        assert (main / f"{key}.json").exists(), "回填后主目录应重新有文件"

        # clear_cache 两边一起清
        cache.clear_cache()
        assert not list(main.glob("*.json")), "主目录未清干净"
        assert not list(backup.glob("*.json")), "镜像未清干净"

    # 镜像目录默认不与 .cache 同级，避免同一次清理把两边一起扫掉
    parts = Path(cache_backup_dir("vn")).parts[-3:]
    assert parts == ("generated_games", "_cache_backup", "vn"), f"镜像目录位置不对: {parts}"


def test_generator_cache_has_backup():
    """生成器实例自带的缓存必须带镜像目录"""
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    gen = VisualNovelGenerator("test_output")
    assert gen.cache.backup_dir is not None, "生成器缓存未配置镜像目录"
    info = gen.cache.get_cache_info()
    assert "backup_dir" in info, "缓存信息缺少镜像字段"


def test_media_fallback_globalize_path():
    """兜底必须先转绝对路径：Image/AudioStream 的静态加载器不认 res://"""
    import inspect
    from pi_mode.generators.vn_templates import GAME_SCENE_GD
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    assert "ProjectSettings.globalize_path(path)" in GAME_SCENE_GD, "图片兜底未转绝对路径"
    src = inspect.getsource(VisualNovelGenerator._write_audio_manager_script)
    assert "ProjectSettings.globalize_path(res_path)" in src, "音频兜底未转绝对路径"


def test_media_fallback_templates():
    """没跑 --import 时，图片与音频都要有运行时兜底"""
    import inspect
    from pi_mode.generators.vn_templates import GAME_SCENE_GD
    from pi_mode.generators.visual_novel import VisualNovelGenerator

    assert "func _load_texture" in GAME_SCENE_GD, "模板缺少 _load_texture 兜底"
    assert "Image.load_from_file" in GAME_SCENE_GD, "模板缺少 PNG 直接解码兜底"
    assert "_load_texture(image_path)" in GAME_SCENE_GD, "背景未走兜底加载"
    assert "_load_texture(candidate)" in GAME_SCENE_GD, "立绘未走兜底加载"

    src = inspect.getsource(VisualNovelGenerator._write_audio_manager_script)
    assert "AudioStreamOggVorbis.load_from_file" in src, "音频兜底缺少 ogg 解流"
    assert "AudioStreamMP3.load_from_file" in src, "音频兜底缺少 mp3 解流"
