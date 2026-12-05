extends Node
## T2G 可选媒体层（骨架 / autoload）
##
## 零侵入：只观察当前场景，不修改任何既有脚本；探测不到预期字段就静默 no-op。
## 降级链：
##   背景  视频(.ogv) → 图片(.png) → 地点派生色块 → 既有 ColorRect
##   立绘  图片(.png) → 程序化剪影（无素材）
##   音频  stem 存在则播放 → 静音
##
## 数据来源：res://data/media_bind.json（由 pi_mode.media 生成，存完整 res:// 路径）。
## 素材缺失一律降级，绝不报错中断游戏。

const LAYER_VERSION := 1
const BIND_PATH := "res://data/media_bind.json"
const CHARACTERS_PATH := "res://data/characters.json"

var _bind: Dictionary = {}
var _characters: Dictionary = {}
var _enabled: bool = false

var _scene: Node = null
var _chapter_id: String = ""
var _speaker: String = ""

var _bg_image: TextureRect = null
var _bg_video: VideoStreamPlayer = null
var _portrait: Control = null
var _portrait_image: TextureRect = null
var _portrait_color: Color = Color(0.35, 0.35, 0.42, 0.9)
var _audio: AudioStreamPlayer = null
var _audio_stem: String = ""


func _ready() -> void:
	_bind = _load_json(BIND_PATH)
	if _bind.is_empty():
		# 没有绑定文件 = 纯色块 + 剪影兜底，不需要任何处理
		set_process(false)
		return
	_characters = _load_json(CHARACTERS_PATH)
	_enabled = true


func _process(_delta: float) -> void:
	if not _enabled:
		return
	var scene := get_tree().current_scene
	if scene == null:
		return
	if scene != _scene:
		_scene = scene
		_chapter_id = ""
		_speaker = ""
		_attach(scene)
	if _scene == null or not is_instance_valid(_scene):
		return
	if not ("current_chapter_id" in _scene):
		return  # 非 VN 场景（例如主菜单）

	var cid := str(_scene.get("current_chapter_id"))
	if cid != _chapter_id:
		_chapter_id = cid
		_apply_background(cid)
		_apply_audio(cid)

	var sp := _current_speaker()
	if sp != _speaker:
		_speaker = sp
		_apply_portrait(sp)


# ── 节点挂载 ─────────────────────────────────────────────────
func _attach(scene: Node) -> void:
	_bg_image = null
	_bg_video = null
	_portrait = null
	_portrait_image = null
	_audio = null
	_audio_stem = ""

	if not scene.has_method("add_child"):
		return
	if scene.get_node_or_null("Background") == null and scene.get_node_or_null("StoryArea") == null:
		return  # 不是 VN 场景

	var bg := TextureRect.new()
	bg.name = "T2GBackgroundImage"
	bg.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	bg.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bg.visible = false
	scene.add_child(bg)
	scene.move_child(bg, 0)
	_bg_image = bg

	var holder := Control.new()
	holder.name = "T2GPortrait"
	holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	holder.visible = false
	holder.draw.connect(_on_portrait_draw)
	scene.add_child(holder)
	var story_area := scene.get_node_or_null("StoryArea")
	if story_area != null:
		scene.move_child(holder, story_area.get_index())
	_portrait = holder

	var pimg := TextureRect.new()
	pimg.name = "Image"
	pimg.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pimg.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	pimg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	pimg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	pimg.visible = false
	holder.add_child(pimg)
	_portrait_image = pimg


# ── 背景：视频 → 图片 → 色块 ────────────────────────────────
func _apply_background(chapter_id: String) -> void:
	if _bg_image == null or not is_instance_valid(_bg_image):
		return
	var entry: Dictionary = {}
	var backgrounds = _bind.get("backgrounds", {})
	if typeof(backgrounds) == TYPE_DICTIONARY:
		entry = backgrounds.get(chapter_id, {})

	_stop_video()

	var video_path := str(entry.get("video", ""))
	if video_path != "":
		var stream = _load_video(video_path)
		if stream != null:
			_play_video(stream)
			_bg_image.visible = false
			_paint_fallback(entry)
			return

	var image_path := str(entry.get("image", ""))
	var tex: Texture2D = null
	if image_path != "":
		tex = _load_texture(image_path)
	if tex != null:
		_bg_image.texture = tex
		_bg_image.visible = true
	else:
		_bg_image.visible = false
	_paint_fallback(entry)


func _paint_fallback(entry: Dictionary) -> void:
	var bg := _scene.get_node_or_null("Background") if _scene != null else null
	if bg is ColorRect:
		var c := str(entry.get("color", ""))
		if c != "" and Color.html_is_valid(c):
			(bg as ColorRect).color = Color.from_string(c, Color(0.08, 0.08, 0.12, 1))


func _play_video(stream) -> void:
	_stop_video()
	var player := VideoStreamPlayer.new()
	player.name = "T2GBackgroundVideo"
	player.stream = stream
	player.loop = true
	player.expand = true
	player.mouse_filter = Control.MOUSE_FILTER_IGNORE
	player.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_scene.add_child(player)
	_scene.move_child(player, 0)
	player.play()
	_bg_video = player


func _stop_video() -> void:
	if _bg_video != null and is_instance_valid(_bg_video):
		_bg_video.stop()
		_bg_video.queue_free()
	_bg_video = null


# ── 立绘：图片 → 程序化剪影 ─────────────────────────────────
func _apply_portrait(speaker: String) -> void:
	if _portrait == null or not is_instance_valid(_portrait):
		return
	if speaker == "":
		_portrait.visible = false
		return

	var entry: Dictionary = {}
	var portraits = _bind.get("portraits", {})
	if typeof(portraits) == TYPE_DICTIONARY:
		entry = portraits.get(speaker, {})

	var tex: Texture2D = null
	var path := str(entry.get("image", ""))
	if path != "":
		tex = _load_texture(path)

	_portrait.visible = true
	_layout_portrait()
	if tex != null:
		_portrait_image.texture = tex
		_portrait_image.visible = true
	else:
		_portrait_image.visible = false
		var c := str(entry.get("color", ""))
		if c == "" and typeof(_characters) == TYPE_DICTIONARY:
			var ch = _characters.get(speaker, {})
			if typeof(ch) == TYPE_DICTIONARY:
				c = str((ch as Dictionary).get("color", ""))
		_portrait_color = _silhouette_color(c)
		_portrait.queue_redraw()


func _layout_portrait() -> void:
	var vp := get_viewport().get_visible_rect().size
	var h := vp.y * 0.72
	var w := h * 0.5
	_portrait.position = Vector2((vp.x - w) * 0.5, vp.y - h)
	_portrait.size = Vector2(w, h)


func _silhouette_color(raw: String) -> Color:
	var base := Color(0.35, 0.35, 0.42)
	if raw != "" and Color.html_is_valid(raw):
		base = Color.from_string(raw, base)
	base = base.darkened(0.45)
	base.a = 0.9
	return base


func _on_portrait_draw() -> void:
	if _portrait == null or not is_instance_valid(_portrait):
		return
	if _portrait_image != null and is_instance_valid(_portrait_image) and _portrait_image.visible:
		return  # 有真实立绘时不画剪影
	var s := _portrait.size
	if s.x <= 1.0 or s.y <= 1.0:
		return
	var c := _portrait_color
	_portrait.draw_circle(Vector2(s.x * 0.5, s.y * 0.24), s.x * 0.19, c)
	var body := PackedVector2Array([
		Vector2(s.x * 0.08, s.y),
		Vector2(s.x * 0.14, s.y * 0.60),
		Vector2(s.x * 0.34, s.y * 0.42),
		Vector2(s.x * 0.66, s.y * 0.42),
		Vector2(s.x * 0.86, s.y * 0.60),
		Vector2(s.x * 0.92, s.y),
	])
	_portrait.draw_colored_polygon(body, c)


# ── 音频：stem 存在则播，否则静音 ───────────────────────────
func _apply_audio(chapter_id: String) -> void:
	var audio = _bind.get("audio", {})
	if typeof(audio) != TYPE_DICTIONARY:
		_stop_audio()
		return
	var cues = (audio as Dictionary).get("cues", {})
	var stems = (audio as Dictionary).get("stems", {})
	if typeof(cues) != TYPE_DICTIONARY or typeof(stems) != TYPE_DICTIONARY:
		_stop_audio()
		return

	var stem := str((cues as Dictionary).get(chapter_id, (audio as Dictionary).get("default", "")))
	if stem == "" or not (stems as Dictionary).has(stem):
		_stop_audio()
		return
	if stem == _audio_stem:
		return

	var path := str((stems as Dictionary)[stem])
	if not ResourceLoader.exists(path):
		_stop_audio()
		return
	var stream = load(path)
	if not (stream is AudioStream):
		_stop_audio()
		return

	if _audio == null or not is_instance_valid(_audio):
		_audio = AudioStreamPlayer.new()
		_audio.name = "T2GAudio"
		add_child(_audio)
	_audio.stream = stream
	_audio.play()
	_audio_stem = stem


func _stop_audio() -> void:
	if _audio != null and is_instance_valid(_audio):
		_audio.stop()
	_audio_stem = ""


# ── 工具 ────────────────────────────────────────────────────
func _current_speaker() -> String:
	var lines = _scene.get("current_lines")
	var idx = _scene.get("current_line_index")
	if typeof(lines) != TYPE_ARRAY or typeof(idx) != TYPE_INT:
		return ""
	var arr: Array = lines
	if idx < 0 or idx >= arr.size():
		return ""
	var line = arr[idx]
	if typeof(line) != TYPE_DICTIONARY:
		return ""
	var sp := str((line as Dictionary).get("speaker", ""))
	if sp == "narrator":
		return ""
	return sp


func _load_texture(path: String) -> Texture2D:
	if ResourceLoader.exists(path):
		var res = load(path)
		if res is Texture2D:
			return res
	# 素材未 import 时的兜底（导出后会失效，仅保证编辑器/直接运行可用）
	# 先确认文件真存在，避免对缺失素材刷错日志
	if not FileAccess.file_exists(path):
		return null
	var img := Image.new()
	if img.load(path) == OK:
		return ImageTexture.create_from_image(img)
	return null


func _load_video(path: String):
	if not ResourceLoader.exists(path):
		return null
	var res = load(path)
	if res is VideoStream:
		return res
	return null


func _load_json(path: String):
	if not FileAccess.file_exists(path):
		return {}
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null:
		return {}
	var json := JSON.new()
	if json.parse(f.get_as_text()) != OK:
		return {}
	if typeof(json.data) != TYPE_DICTIONARY:
		return {}
	return json.data
