#!/usr/bin/env python3
"""VN 运行时脚本模板（生成物 scripts/*.gd）

模板以独立文件保存，避免在 Python 字符串里塞大段 GDScript 导致的转义/转义反转
问题（之前 game_scene.gd 模板用 f-string + {{ }} + 后置 replace 修复，既脆弱又曾
导致 `{text}` 未被替换的 bug）。
"""

SAVE_MANAGER_GD = r'''## 存档与归档（由 Text2Game 生成）
##
## 三个手动槽 + 一个自动槽，写入 user:// 目录；结局收集与已读行记录存在 meta.json，
## 跨存档共享（用于「已读快进」与结局收集）。
extends Node
class_name SaveManager

const SLOT_COUNT: int = 3
const META_PATH: String = "user://meta.json"

static var _instance: SaveManager

var meta: Dictionary = {"endings": [], "read_lines": []}

func _ready() -> void:
    _instance = self
    _load_meta()

static func get_instance() -> SaveManager:
    return _instance

# ── 槽位路径 ──
func slot_path(slot: int) -> String:
    if slot < 0:
        return "user://save_auto.json"
    return "user://save_%d.json" % slot

func has_save(slot: int) -> bool:
    return FileAccess.file_exists(slot_path(slot))

func save_game(slot: int, data: Dictionary) -> bool:
    data["saved_at"] = Time.get_datetime_string_from_system()
    return _write_json(slot_path(slot), data)

func load_game(slot: int) -> Dictionary:
    if not has_save(slot):
        return {}
    return _read_json(slot_path(slot))

func delete_save(slot: int) -> void:
    var path := slot_path(slot)
    if FileAccess.file_exists(path):
        DirAccess.remove_absolute(ProjectSettings.globalize_path(path))

## 存档摘要（用于存档界面列表）
func slot_summary(slot: int) -> String:
    if not has_save(slot):
        return "（空）"
    var data := load_game(slot)
    var chapter: String = str(data.get("chapter_title", data.get("chapter_id", "")))
    var when: String = str(data.get("saved_at", ""))
    return "%s  %s" % [chapter, when]

# ── 结局收集 / 已读 ──
func record_ending(ending_id: String) -> void:
    var list: Array = meta.get("endings", [])
    if ending_id not in list:
        list.append(ending_id)
        meta["endings"] = list
        _save_meta()

func unlocked_endings() -> Array:
    return meta.get("endings", [])

func mark_read(key: String) -> void:
    var list: Array = meta.get("read_lines", [])
    if key not in list:
        list.append(key)
        # 已读集合可能很大：只保留最近 5000 条
        if list.size() > 5000:
            list = list.slice(list.size() - 5000)
        meta["read_lines"] = list

func is_read(key: String) -> bool:
    return key in meta.get("read_lines", [])

func flush() -> void:
    _save_meta()

# ── IO ──
func _save_meta() -> void:
    _write_json(META_PATH, meta)

func _load_meta() -> void:
    var data := _read_json(META_PATH)
    if data is Dictionary and not data.is_empty():
        meta["endings"] = data.get("endings", [])
        meta["read_lines"] = data.get("read_lines", [])

func _write_json(path: String, data: Dictionary) -> bool:
    var file := FileAccess.open(path, FileAccess.WRITE)
    if file == null:
        return false
    file.store_string(JSON.stringify(data, "  "))
    file.close()
    return true

func _read_json(path: String) -> Dictionary:
    if not FileAccess.file_exists(path):
        return {}
    var file := FileAccess.open(path, FileAccess.READ)
    if file == null:
        return {}
    var json := JSON.new()
    if json.parse(file.get_as_text()) != OK:
        return {}
    return json.data if json.data is Dictionary else {}
'''


GAME_SCENE_GD = r'''## 视觉小说游戏场景（由 Text2Game 生成，数据驱动）
##
## 玩法系统：打字机、选择与状态、条件回响、数据驱动结局、知识碎片
## 便捷系统：backlog、auto、skip（已读快进）、多槽存档、流程图、结局收集、设置
## 所有面板程序化构建，场景文件保持最小。
extends Control

const AUTO_DELAY: float = 1.6
const SKIP_INTERVAL: float = 0.04
const SPEEDS: Array = [0.015, 0.03, 0.05]  # 快 / 中 / 慢

## ── 节点引用 ──
@onready var chapter_title = $StoryArea/ChapterTitle
@onready var text_box = $StoryArea/TextBox/MarginContainer/VBox/TextLabel
@onready var speaker_label = $StoryArea/TextBox/MarginContainer/VBox/SpeakerLabel
@onready var choice_container = $StoryArea/ChoiceContainer
@onready var choices_vbox = $StoryArea/ChoiceContainer/ChoicesVBox
@onready var knowledge_panel = $KnowledgePanel
@onready var knowledge_title = $KnowledgePanel/MarginContainer/VBox/KnowledgeTitle
@onready var knowledge_content = $KnowledgePanel/MarginContainer/VBox/KnowledgeContent
@onready var click_continue = $ClickContinue
@onready var typewriter_timer = $TypewriterTimer
@onready var background = $Background

## ── 游戏数据 ──
var story_data: Dictionary = {}
var characters_data: Dictionary = {}
var endings_data: Dictionary = {}
var knowledge_data: Array = []
var state_schema: Dictionary = {}
var design: Dictionary = {}

## ── 当前状态 ──
var current_chapter_id: String = ""
var current_lines: Array = []
var current_line_index: int = 0
var current_text: String = ""
var displayed_chars: int = 0
var is_typing: bool = false
var is_awaiting_choice: bool = false
var is_playing_branch: bool = false
var _is_ending_displayed: bool = false
var _is_showing_ending: bool = false

var flags: Dictionary = {}
var stats: Dictionary = {}
var relationship_values: Dictionary = {}
var ending_hints: Array = []
var choice_log: Array = []
var completed_chapters: Array = []
var unlocked_knowledge: Array = []

## ── 便捷系统状态 ──
var backlog: Array = []
var auto_mode: bool = false
var skip_mode: bool = false
var text_speed_index: int = 1
var volume_db: float = 0.0
var current_ending_id: String = ""

## ── UI（程序化创建） ──
var overlay: CanvasLayer
var menu_panel: PanelContainer
var backlog_panel: PanelContainer
var backlog_vbox: VBoxContainer
var flow_panel: PanelContainer
var flow_vbox: VBoxContainer
var settings_panel: PanelContainer
var toast_label: Label
var hud_label: Label
var auto_timer: Timer

var save_manager: Node = null
var audio: Node = null

## ── 表现层（无美术素材也能跑：色块背景 + 剪影立绘占位） ──
var portrait: ColorRect
var portrait_image: TextureRect
var portrait_label: Label
var background_tween: Tween
## 背景贴图节点只创建一次，切章时换 texture（避免每章叠加一个 TextureRect）
var background_art: TextureRect

## ── 初始化 ──
func _ready() -> void:
    _load_data()
    _init_state()
    _init_services()
    typewriter_timer.timeout.connect(_on_typewriter_tick)
    typewriter_timer.wait_time = SPEEDS[text_speed_index]
    click_continue.visible = true
    _build_ui()
    _style_dialogue_box()
    _start_prologue()

func _load_data() -> void:
    story_data = _load_json("res://data/story.json")
    characters_data = _load_json("res://data/characters.json")
    endings_data = _load_json("res://data/endings.json")
    var k = _load_json("res://data/knowledge.json")
    knowledge_data = k if k is Array else []
    state_schema = story_data.get("state", {})
    design = _load_json("res://data/design.json")

func _load_json(path: String):
    var file = FileAccess.open(path, FileAccess.READ)
    if file:
        var json = JSON.new()
        if json.parse(file.get_as_text()) == OK:
            return json.data
    return {}

func _init_services() -> void:
    if ResourceLoader.exists("res://scripts/save_manager.gd"):
        var sm = load("res://scripts/save_manager.gd")
        if sm != null:
            save_manager = sm.new()
            add_child(save_manager)
    if ResourceLoader.exists("res://scripts/audio_manager.gd"):
        var am = load("res://scripts/audio_manager.gd")
        if am != null:
            audio = am.new()
            add_child(audio)

func _init_state() -> void:
    for f in state_schema.get("flags", []):
        flags[f.get("name", "")] = false
    for s in state_schema.get("stats", []):
        stats[s.get("name", "")] = int(s.get("initial", 0))
    for r in state_schema.get("relations", []):
        relationship_values[r.get("key", "")] = int(r.get("initial", 0))

## ── 程序化 UI ──
func _build_ui() -> void:
    overlay = CanvasLayer.new()
    add_child(overlay)

    hud_label = Label.new()
    hud_label.position = Vector2(20, 12)
    hud_label.add_theme_font_size_override("font_size", 13)
    hud_label.add_theme_color_override("font_color", Color(0.62, 0.62, 0.72))
    overlay.add_child(hud_label)

    toast_label = Label.new()
    toast_label.anchor_left = 0.5
    toast_label.anchor_right = 0.5
    toast_label.anchor_top = 0.0
    toast_label.offset_top = 44
    toast_label.grow_horizontal = Control.GROW_DIRECTION_BOTH
    toast_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    toast_label.add_theme_color_override("font_color", Color(0.72, 0.9, 0.72))
    toast_label.visible = false
    overlay.add_child(toast_label)

    menu_panel = _make_panel(Vector2(360, 340))
    var menu_box := VBoxContainer.new()
    menu_panel.add_child(menu_box)
    var title := Label.new()
    title.text = "菜单"
    title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    menu_box.add_child(title)
    for item in [["继续", "_resume"], ["存档", "_open_save"], ["读档", "_open_load"],
                 ["流程图", "_open_flow"], ["结局收集", "_open_endings"],
                 ["设置", "_open_settings"], ["返回主菜单", "_back_to_menu"]]:
        var btn := Button.new()
        btn.text = item[0]
        btn.pressed.connect(Callable(self, item[1]))
        menu_box.add_child(btn)

    backlog_panel = _make_panel(Vector2(760, 480))
    var scroll := ScrollContainer.new()
    scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
    backlog_panel.add_child(scroll)
    backlog_vbox = VBoxContainer.new()
    backlog_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    scroll.add_child(backlog_vbox)

    flow_panel = _make_panel(Vector2(680, 460))
    var flow_scroll := ScrollContainer.new()
    flow_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
    flow_panel.add_child(flow_scroll)
    flow_vbox = VBoxContainer.new()
    flow_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    flow_scroll.add_child(flow_vbox)

    settings_panel = _make_panel(Vector2(520, 300))
    var sb := VBoxContainer.new()
    settings_panel.add_child(sb)
    sb.add_child(_label("文字速度"))
    var speed := HSlider.new()
    speed.min_value = 0
    speed.max_value = SPEEDS.size() - 1
    speed.step = 1
    speed.value = text_speed_index
    speed.value_changed.connect(_on_speed_changed)
    sb.add_child(speed)
    sb.add_child(_label("音量（dB）"))
    var vol := HSlider.new()
    vol.min_value = -40
    vol.max_value = 6
    vol.step = 1
    vol.value = volume_db
    vol.value_changed.connect(_on_volume_changed)
    sb.add_child(vol)
    var close := Button.new()
    close.text = "关闭"
    close.pressed.connect(func(): settings_panel.visible = false)
    sb.add_child(close)

    # 立绘占位：有素材就贴图，没素材用角色色块 + 名牌
    portrait = ColorRect.new()
    portrait.anchor_left = 0.0
    portrait.anchor_top = 0.5
    portrait.anchor_bottom = 0.5
    portrait.offset_left = 40
    portrait.offset_top = -180
    portrait.offset_right = 260
    portrait.offset_bottom = 60
    portrait.modulate = Color(1, 1, 1, 0.0)
    portrait.mouse_filter = Control.MOUSE_FILTER_IGNORE
    overlay.add_child(portrait)

    portrait_image = TextureRect.new()
    portrait_image.anchor_left = 0.0
    portrait_image.anchor_top = 0.5
    portrait_image.anchor_bottom = 0.5
    portrait_image.offset_left = 40
    portrait_image.offset_top = -300
    portrait_image.offset_right = 300
    portrait_image.offset_bottom = -30
    portrait_image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
    portrait_image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
    portrait_image.mouse_filter = Control.MOUSE_FILTER_IGNORE
    portrait_image.visible = false
    overlay.add_child(portrait_image)

    portrait_label = Label.new()
    portrait_label.anchor_left = 0.0
    portrait_label.anchor_top = 0.5
    portrait_label.anchor_bottom = 0.5
    portrait_label.offset_left = 40
    portrait_label.offset_top = 64
    portrait_label.offset_right = 260
    portrait_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    portrait_label.add_theme_font_size_override("font_size", 13)
    portrait_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
    overlay.add_child(portrait_label)

    auto_timer = Timer.new()
    auto_timer.one_shot = true
    auto_timer.timeout.connect(_on_auto_timeout)
    add_child(auto_timer)

    _update_hud()

## 对话框排版：压暗底板 + 收到屏幕底部 + 左侧留出立绘位
## （默认底板半透明且铺满全屏，亮背景上文字读不清；立绘会压住台词开头）
func _style_dialogue_box() -> void:
    var box := get_node_or_null("StoryArea/TextBox")
    if box == null:
        return
    box.size_flags_vertical = Control.SIZE_SHRINK_END
    box.custom_minimum_size = Vector2(0, 190)
    # 上方间隔吃掉剩余空间，把对话框压到屏幕底部
    var spacer := get_node_or_null("StoryArea/Spacer1")
    if spacer != null:
        spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
    var sb := StyleBoxFlat.new()
    sb.bg_color = Color(0.06, 0.06, 0.09, 0.78)
    sb.set_corner_radius_all(12)
    sb.border_color = Color(0.85, 0.78, 0.6, 0.35)
    sb.set_border_width_all(1)
    sb.content_margin_left = 280
    sb.content_margin_right = 18
    sb.content_margin_top = 12
    sb.content_margin_bottom = 12
    box.add_theme_stylebox_override("panel", sb)
    var label := get_node_or_null("StoryArea/TextBox/MarginContainer/VBox/TextLabel")
    if label != null:
        label.add_theme_color_override("default_color", Color(0.93, 0.93, 0.96))
    # 章节标题在亮背景上也要看得清
    var title := get_node_or_null("StoryArea/ChapterTitle")
    if title != null:
        title.add_theme_color_override("font_outline_color", Color(0, 0, 0, 0.85))
        title.add_theme_constant_override("outline_size", 6)


func _make_panel(min_size: Vector2) -> PanelContainer:
    var p := PanelContainer.new()
    p.custom_minimum_size = min_size
    p.anchor_left = 0.5
    p.anchor_right = 0.5
    p.anchor_top = 0.5
    p.anchor_bottom = 0.5
    p.grow_horizontal = Control.GROW_DIRECTION_BOTH
    p.grow_vertical = Control.GROW_DIRECTION_BOTH
    p.visible = false
    overlay.add_child(p)
    return p

func _clear(container: Node) -> void:
    for child in container.get_children():
        container.remove_child(child)
        child.queue_free()

func _label(text: String) -> Label:
    var l := Label.new()
    l.text = text
    return l

func _toast(text: String) -> void:
    toast_label.text = text
    toast_label.visible = true
    await get_tree().create_timer(1.2).timeout
    toast_label.visible = false

func _update_hud() -> void:
    var parts: Array = []
    if auto_mode:
        parts.append("AUTO")
    if skip_mode:
        parts.append("SKIP")
    parts.append("空格/点击 继续 · Tab 历史 · ESC 菜单 · A 自动 · S 快进 · F5 存档 · F9 读档")
    hud_label.text = "  ".join(parts)

## ── 游戏流程 ──
func _start_prologue() -> void:
    var prologue = story_data.get("prologue", {})
    # 序章通常没有地点：回落到第一章的地点，序章也能用上背景图
    if str(prologue.get("location", "")) == "":
        var chapters = story_data.get("chapters", [])
        if chapters is Array and chapters.size() > 0:
            prologue["location"] = str(chapters[0].get("location", ""))
    _load_chapter(prologue, "prologue")
    _show_chapter_title_and_start(prologue.get("title", ""))

func _load_chapter(chapter: Dictionary, chapter_id: String) -> void:
    current_chapter_id = chapter_id
    current_lines = (chapter.get("lines", []) as Array).duplicate()

    # 条件回响：之前的选择在这里被看见
    for block in chapter.get("conditional_lines", []):
        if _evaluate_condition(block.get("condition", {})):
            for line in block.get("lines", []):
                current_lines.append(line)

    current_line_index = 0
    _apply_background(chapter)
    _unlock_knowledge(chapter_id)
    if audio != null:
        audio.play_bed_for_chapter(chapter_id)

## ── 表现层：背景与立绘 ──
func _location_color(location: String) -> Color:
    if location == "":
        return Color(0.08, 0.08, 0.12, 1)
    # 由地点名派生稳定色相，保证同一地点每次都是同一种色调
    var h: float = float(abs(hash(location)) % 360) / 360.0
    return Color.from_hsv(h, 0.35, 0.22, 1.0)

func _apply_background(chapter: Dictionary) -> void:
    if background == null:
        return
    var location: String = str(chapter.get("location", ""))
    var target := _location_color(location)

    # 背景贴图节点只建一次：重复 add_child 会让旧章节的图一直叠在上面
    if background_art == null or not is_instance_valid(background_art):
        background_art = TextureRect.new()
        background_art.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
        background_art.set_anchors_preset(Control.PRESET_FULL_RECT)
        background_art.mouse_filter = Control.MOUSE_FILTER_IGNORE
        background_art.visible = false
        background.add_child(background_art)

    # 有背景素材就用素材，否则退回地点色块
    var texture: Texture2D = null
    var image_path := "res://images/bg_%s.png" % _safe_id(location)
    if location != "":
        texture = _load_texture(image_path)
    background_art.texture = texture
    background_art.visible = texture != null

    if background_tween != null and background_tween.is_valid():
        background_tween.kill()
    background_tween = create_tween()
    background_tween.tween_property(background, "color", target, 0.6)

## 素材加载双路径：优先用导入后的资源；没跑 --import 时 load() 找不到 loader，
## 直接读原始 PNG 兜底，保证未导入也能显示（导出 exe 前仍必须先 --import）
func _load_texture(path: String) -> Texture2D:
    if path == "":
        return null
    if ResourceLoader.exists(path):
        var res = load(path)
        if res is Texture2D:
            return res
    # 没跑 --import 时没有导入产物，直接读原始 PNG
    # 注意：Image.load_from_file 不认 res://，必须先转成绝对路径
    var abs_path := ProjectSettings.globalize_path(path)
    var img := Image.load_from_file(abs_path)
    if img == null:
        return null
    return ImageTexture.create_from_image(img)

func _safe_id(name: String) -> String:
    # 只替换路径不安全字符；中文必须保留（否则所有地点都会退化成 default）
    var unsafe := "\\/:*?\"<>| \t"
    var out := ""
    for i in range(name.length()):
        var c := name[i]
        if unsafe.contains(c):
            out += "_"
        else:
            out += c
    out = out.strip_edges()
    while out.begins_with("_") or out.ends_with("_"):
        out = out.trim_prefix("_").trim_suffix("_")
    return out if out != "" else "default"

func _update_portrait(speaker: String) -> void:
    if portrait == null:
        return
    if speaker == "" or speaker == "narrator":
        portrait.modulate.a = 0.0
        if portrait_image != null:
            portrait_image.visible = false
        portrait_label.text = ""
        return

    var data: Dictionary = characters_data.get(speaker, {})
    var sid: String = _safe_id(speaker)

    # 有立绘素材就贴图，没有就用角色色块剪影占位
    var texture: Texture2D = null
    for candidate in ["res://images/portrait_%s.png" % sid, "res://images/portrait_%s_neutral.png" % sid]:
        texture = _load_texture(candidate)
        if texture != null:
            break
    if portrait_image != null:
        portrait_image.texture = texture
        portrait_image.visible = texture != null
    portrait.visible = texture == null

    var tint := Color.html(data.get("color", "#8899AA"))
    tint.a = 1.0
    portrait.color = tint
    portrait.modulate.a = 0.22
    portrait_label.text = speaker

func _show_chapter_title_and_start(title: String) -> void:
    if title:
        chapter_title.text = title
        chapter_title.visible = true
        await get_tree().create_timer(1.2).timeout
        chapter_title.visible = false
    _show_current_line()

func _show_current_line() -> void:
    if current_line_index >= current_lines.size():
        _on_chapter_finished()
        return

    var line = current_lines[current_line_index]
    var speaker: String = line.get("speaker", "")
    var text: String = line.get("text", "")
    var effect: String = line.get("effect", "")
    var line_type: String = line.get("type", "")

    if effect == "chapter_title":
        chapter_title.text = text.replace("━━ ", "").replace(" ━━", "")
        chapter_title.visible = true
        await get_tree().create_timer(1.0).timeout
        chapter_title.visible = false
        current_line_index += 1
        _show_current_line()
        return

    if effect == "ending_title":
        _start_typewriter("[center][color=#E8D4B4]%s[/color][/center]" % text)
        _push_backlog(speaker, text)
        return

    if speaker == "narrator" or speaker == "":
        speaker_label.visible = false
    else:
        speaker_label.text = speaker
        speaker_label.visible = true
        var char_data: Dictionary = characters_data.get(speaker, {})
        speaker_label.add_theme_color_override("font_color", Color.html(char_data.get("color", "#FFFFFF")))
    _update_portrait(speaker)

    if line_type == "aside":
        _start_typewriter("[i]%s[/i]" % text)
    elif line_type == "stage":
        _start_typewriter("[color=#8A8A99][i]%s[/i][/color]" % text)
    else:
        _start_typewriter(text)

    _push_backlog(speaker, text)

func _push_backlog(speaker: String, text: String) -> void:
    backlog.append({"speaker": speaker, "text": text})
    if backlog.size() > 300:
        backlog = backlog.slice(backlog.size() - 300)

func _start_typewriter(text: String) -> void:
    current_text = text
    displayed_chars = 0
    is_typing = true
    text_box.text = ""
    click_continue.visible = false
    var base: float = SPEEDS[text_speed_index]
    if _chapter_tension() >= 7:
        base *= 1.5  # 高张力章节：慢一点，让压迫感成立
    typewriter_timer.wait_time = SKIP_INTERVAL if skip_mode else base
    typewriter_timer.start()

func _chapter_tension() -> int:
    return int(_get_chapter_data(current_chapter_id).get("tension", 0))

func _on_typewriter_tick() -> void:
    if displayed_chars < current_text.length():
        displayed_chars += 1
        text_box.text = current_text.substr(0, displayed_chars)
        if audio != null and displayed_chars % 4 == 0 and not skip_mode:
            audio.play_sfx("type")
    else:
        typewriter_timer.stop()
        is_typing = false
        click_continue.visible = true
        _mark_line_read()
        if auto_mode and not is_awaiting_choice:
            auto_timer.start(AUTO_DELAY)
        elif skip_mode and not is_awaiting_choice:
            auto_timer.start(SKIP_INTERVAL)

func _line_key() -> String:
    return "%s#%d" % [current_chapter_id, current_line_index]

func _mark_line_read() -> void:
    if save_manager != null:
        save_manager.mark_read(_line_key())

func _was_read() -> bool:
    return save_manager != null and save_manager.is_read(_line_key())

func _on_auto_timeout() -> void:
    if is_awaiting_choice or _is_ending_displayed:
        return
    if skip_mode and not _was_read():
        # 快进只跳已读内容
        _set_skip(false)
        return
    if is_typing:
        _skip_typewriter()
    else:
        _advance_line()

## ── 输入 ──
func _input(event: InputEvent) -> void:
    if event is InputEventKey and event.pressed and not event.echo:
        match event.keycode:
            KEY_ESCAPE:
                _toggle_menu()
                return
            KEY_TAB:
                _open_backlog()
                return
            KEY_A:
                _set_auto(not auto_mode)
                return
            KEY_S:
                _set_skip(not skip_mode)
                return
            KEY_F5:
                _save_slot(0)
                return
            KEY_F9:
                _load_slot(0)
                return

    if is_awaiting_choice or _is_panel_open():
        return

    var advance := false
    if event is InputEventMouseButton and event.pressed:
        advance = true
    elif event is InputEventKey and event.pressed and not event.echo:
        if event.keycode == KEY_SPACE or event.keycode == KEY_ENTER:
            advance = true
    if not advance:
        return

    if _is_ending_displayed and not is_typing:
        get_tree().change_scene_to_file("res://scenes/main_menu.tscn")
        return

    _set_auto(false)
    _set_skip(false)
    if audio != null:
        audio.play_sfx("click")
    if is_typing:
        _skip_typewriter()
    else:
        _advance_line()

func _skip_typewriter() -> void:
    typewriter_timer.stop()
    is_typing = false
    text_box.text = current_text
    click_continue.visible = true
    _mark_line_read()

func _advance_line() -> void:
    current_line_index += 1
    _show_current_line()

## ── 自动 / 快进 ──
func _set_auto(on: bool) -> void:
    auto_mode = on
    if on:
        skip_mode = false
        auto_timer.start(AUTO_DELAY)
    else:
        auto_timer.stop()
    _update_hud()

func _set_skip(on: bool) -> void:
    skip_mode = on
    if on:
        auto_mode = false
        auto_timer.start(SKIP_INTERVAL)
    else:
        auto_timer.stop()
    _update_hud()

## ── 章节完成与选择 ──
func _on_chapter_finished() -> void:
    if _is_ending_displayed:
        return
    if _is_showing_ending:
        _on_ending_lines_finished()
        return
    if is_playing_branch:
        _on_branch_finished()
        return

    if current_chapter_id not in completed_chapters:
        completed_chapters.append(current_chapter_id)

    _auto_save()

    var chapter = _get_chapter_data(current_chapter_id)
    var choices = chapter.get("choices", [])
    if choices.size() > 0:
        _show_choices(choices)
    else:
        _go_to_next_chapter()

func _get_chapter_data(chapter_id: String) -> Dictionary:
    if chapter_id == "prologue":
        return story_data.get("prologue", {})
    elif chapter_id == "epilogue":
        return story_data.get("epilogue", {})
    for ch in story_data.get("chapters", []):
        if ch.get("id") == chapter_id:
            return ch
    return {}

func _show_choices(choices: Array) -> void:
    is_awaiting_choice = true
    choice_container.visible = true
    click_continue.visible = false
    _set_auto(false)
    _set_skip(false)

    for child in choices_vbox.get_children():
        child.queue_free()

    for i in range(choices.size()):
        var choice: Dictionary = choices[i]
        var btn := Button.new()
        btn.text = choice.get("text", "选择" + str(i + 1))
        btn.custom_minimum_size = Vector2(600, 40)
        btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
        btn.pressed.connect(_on_choice_made.bind(choice))
        choices_vbox.add_child(btn)

        var sub_text: String = choice.get("sub_text", "")
        if sub_text:
            var label := Label.new()
            label.text = "    " + sub_text
            label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
            label.add_theme_font_size_override("font_size", 13)
            label.add_theme_color_override("font_color", Color(0.6, 0.6, 0.7, 1))
            choices_vbox.add_child(label)

func _on_choice_made(choice: Dictionary) -> void:
    is_awaiting_choice = false
    choice_container.visible = false
    if audio != null:
        audio.play_sfx("choice")

    var consequences: Dictionary = choice.get("consequences", {})
    var feedback := _apply_consequences(consequences)

    choice_log.append({"chapter": current_chapter_id, "text": choice.get("text", "")})

    var hint: String = choice.get("ending_hint", "none")
    if hint != "none":
        ending_hints.append(hint)

    var branch_lines: Array = choice.get("branch_lines", [])
    if branch_lines.size() > 0:
        _play_branch_lines(branch_lines, feedback)
    else:
        if feedback != "":
            await _show_feedback(feedback)
        _go_to_next_chapter()

func _apply_consequences(consequences: Dictionary) -> String:
    var parts: Array = []

    for key in consequences.get("flags", {}):
        flags[key] = consequences["flags"][key]

    for key in consequences.get("stats", {}):
        var delta: int = int(consequences["stats"][key])
        var value: int = int(stats.get(key, 0)) + delta
        for s in state_schema.get("stats", []):
            if s.get("name", "") == key:
                value = max(value, int(s.get("min", value)))
                value = min(value, int(s.get("max", value)))
                parts.append("%s %+d" % [s.get("label", key), delta])
                break
        stats[key] = value

    for key in consequences.get("relationship_changes", {}):
        var delta: int = int(consequences["relationship_changes"][key])
        relationship_values[key] = int(relationship_values.get(key, 0)) + delta
        parts.append("%s %+d" % [str(key).replace("_", " → "), delta])

    return "　".join(parts)

func _show_feedback(text: String) -> void:
    if text == "":
        return
    chapter_title.text = text
    chapter_title.add_theme_color_override("font_color", Color(0.7, 0.9, 0.7, 1))
    chapter_title.visible = true
    await get_tree().create_timer(1.1).timeout
    chapter_title.visible = false
    chapter_title.add_theme_color_override("font_color", Color(0.9, 0.85, 0.7, 1))

func _play_branch_lines(branch_lines: Array, feedback: String = "") -> void:
    is_playing_branch = true
    current_lines = branch_lines
    current_line_index = 0
    if feedback != "":
        await _show_feedback(feedback)
    _show_current_line()

func _on_branch_finished() -> void:
    is_playing_branch = false
    _go_to_next_chapter()

## ── 条件表达式 ──
func _evaluate_condition(cond: Dictionary) -> bool:
    var ctype: String = cond.get("type", "")
    if ctype == "and":
        for child in cond.get("conditions", []):
            if not _evaluate_condition(child):
                return false
        return true
    if ctype == "or":
        for child in cond.get("conditions", []):
            if _evaluate_condition(child):
                return true
        return false

    match ctype:
        "flag":
            return flags.get(cond.get("key", ""), false) == cond.get("value", true)
        "flag_count":
            var prefix: String = cond.get("prefix", "")
            var count := 0
            for key in flags:
                if str(key).begins_with(prefix) and flags[key]:
                    count += 1
            return count >= int(cond.get("min", 1))
        "stat":
            return _compare(int(stats.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "relation":
            return _compare(int(relationship_values.get(cond.get("key", ""), 0)), cond.get("op", ">="), int(cond.get("value", 0)))
        "hint_count":
            var hint: String = cond.get("hint", "good")
            var n := 0
            for h in ending_hints:
                if h == hint:
                    n += 1
            return n >= int(cond.get("min", 1))
        "min_chapters":
            return completed_chapters.size() >= int(cond.get("value", 0))
    return false

func _compare(left: int, op: String, right: int) -> bool:
    match op:
        ">=":
            return left >= right
        "<=":
            return left <= right
        ">":
            return left > right
        "<":
            return left < right
        "==":
            return left == right
        "!=":
            return left != right
    return false

## ── 知识碎片 ──
func _unlock_knowledge(chapter_id: String) -> void:
    for item in knowledge_data:
        if item.get("unlock_condition", "") != chapter_id:
            continue
        var kid: String = item.get("id", "")
        if kid == "" or kid in unlocked_knowledge:
            continue
        unlocked_knowledge.append(kid)
        _show_knowledge(item)

func _show_knowledge(item: Dictionary) -> void:
    knowledge_title.text = item.get("title", "知识碎片")
    knowledge_content.text = item.get("content", "")
    knowledge_panel.visible = true
    if audio != null:
        audio.play_sfx("unlock")
    await get_tree().create_timer(2.6).timeout
    knowledge_panel.visible = false

## ── 章节导航 ──
func _go_to_next_chapter() -> void:
    var chapters = story_data.get("chapters", [])
    var current_order := -1

    for ch in chapters:
        if ch.get("id") == current_chapter_id:
            current_order = ch.get("order", 0)
            break

    for ch in chapters:
        if ch.get("order", 0) > current_order and ch.get("id") not in completed_chapters:
            _load_chapter(ch, ch.get("id", ""))
            _show_chapter_title_and_start(ch.get("title", ""))
            return

    _determine_ending()

func _determine_ending() -> String:
    var ordered: Array = endings_data.values()
    ordered.sort_custom(func(a, b): return int(a.get("priority", 0)) > int(b.get("priority", 0)))

    var ending_id := ""
    var fallback := ""
    for ending in ordered:
        if ending.get("default", false):
            fallback = ending.get("id", "")
        if ending.has("trigger") and _evaluate_condition(ending["trigger"]):
            ending_id = ending.get("id", "")
            break

    if ending_id == "":
        ending_id = fallback if fallback != "" else "normal"
    _show_ending(ending_id)
    return ending_id

## ── 结局 ──
func _show_ending(ending_id: String) -> void:
    var ending: Dictionary = endings_data.get(ending_id, {})
    var ending_lines: Array = ending.get("lines", [])
    if ending_lines.is_empty():
        return

    current_ending_id = ending_id
    if audio != null:
        audio.play_stinger(ending_id)
    if save_manager != null:
        save_manager.record_ending(ending_id)
        save_manager.flush()

    current_lines = _build_choice_summary() + ending_lines
    current_line_index = 0
    _is_ending_displayed = false
    _is_showing_ending = true
    _show_current_line()

func _on_ending_lines_finished() -> void:
    _is_ending_displayed = true
    _is_showing_ending = false
    click_continue.text = "点击返回主菜单（或 ESC 查看流程图/结局收集）"
    click_continue.visible = true

func _build_choice_summary() -> Array:
    var lines: Array = []
    lines.append({"speaker": "narrator", "text": "━━ 你的选择 ━━", "effect": "chapter_title"})

    for entry in choice_log:
        var chapter = _get_chapter_data(entry.get("chapter", ""))
        var title: String = chapter.get("title", entry.get("chapter", ""))
        lines.append({
            "type": "narration",
            "speaker": "narrator",
            "text": "%s —— 你选择了「%s」" % [title, entry.get("text", "")],
        })

    for s in state_schema.get("stats", []):
        var key: String = s.get("name", "")
        var value: int = int(stats.get(key, 0))
        if value != int(s.get("initial", 0)):
            lines.append({
                "type": "narration",
                "speaker": "narrator",
                "text": "%s：%+d" % [s.get("label", key), value - int(s.get("initial", 0))],
            })

    for key in relationship_values:
        var value: int = int(relationship_values[key])
        if value != 0:
            lines.append({
                "type": "narration",
                "speaker": "narrator",
                "text": "%s：%+d" % [str(key).replace("_", " → "), value],
            })

    lines.append({"type": "narration", "speaker": "narrator", "text": "最终结局……"})
    return lines

## ── 面板 ──
func _is_panel_open() -> bool:
    return menu_panel.visible or backlog_panel.visible or flow_panel.visible or settings_panel.visible

func _toggle_menu() -> void:
    menu_panel.visible = not menu_panel.visible
    if menu_panel.visible:
        _set_auto(false)
        _set_skip(false)

func _resume() -> void:
    menu_panel.visible = false

func _open_backlog() -> void:
    menu_panel.visible = false
    _clear(backlog_vbox)
    var start: int = max(0, backlog.size() - 60)
    for i in range(start, backlog.size()):
        var entry: Dictionary = backlog[i]
        var who: String = str(entry.get("speaker", ""))
        var text: String = str(entry.get("text", ""))
        var l := Label.new()
        l.text = text if who == "" or who == "narrator" else "%s：%s" % [who, text]
        l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
        l.add_theme_font_size_override("font_size", 14)
        backlog_vbox.add_child(l)
    backlog_panel.visible = true

func _open_flow() -> void:
    menu_panel.visible = false
    _clear(flow_vbox)
    var chapters = story_data.get("chapters", [])
    for ch in chapters:
        var cid: String = ch.get("id", "")
        var done: bool = cid in completed_chapters
        var l := Label.new()
        var mark := "✔" if done else "…"
        l.text = "%s %s" % [mark, ch.get("title", cid)]
        l.add_theme_color_override("font_color", Color(0.85, 0.85, 0.9) if done else Color(0.45, 0.45, 0.55))
        flow_vbox.add_child(l)
        for entry in choice_log:
            if entry.get("chapter") == cid:
                var c := Label.new()
                c.text = "      → %s" % entry.get("text", "")
                c.add_theme_font_size_override("font_size", 13)
                c.add_theme_color_override("font_color", Color(0.62, 0.72, 0.85))
                flow_vbox.add_child(c)
    var close := Button.new()
    close.text = "关闭"
    close.pressed.connect(func(): flow_panel.visible = false)
    flow_vbox.add_child(close)
    flow_panel.visible = true

func _open_endings() -> void:
    menu_panel.visible = false
    _clear(flow_vbox)
    var unlocked: Array = save_manager.unlocked_endings() if save_manager != null else []
    for eid in endings_data:
        var ending: Dictionary = endings_data[eid]
        var l := Label.new()
        var got: bool = eid in unlocked
        l.text = ("★ %s" % ending.get("title", eid)) if got else "☆ ???"
        l.add_theme_color_override("font_color", Color(0.9, 0.85, 0.7) if got else Color(0.4, 0.4, 0.5))
        flow_vbox.add_child(l)
    var close := Button.new()
    close.text = "关闭"
    close.pressed.connect(func(): flow_panel.visible = false)
    flow_vbox.add_child(close)
    flow_panel.visible = true

func _open_settings() -> void:
    menu_panel.visible = false
    settings_panel.visible = true

func _on_speed_changed(value: float) -> void:
    text_speed_index = int(value)
    typewriter_timer.wait_time = SPEEDS[text_speed_index]

func _on_volume_changed(value: float) -> void:
    volume_db = value
    if audio != null and audio.has_method("set_master_volume"):
        audio.set_master_volume(value)

func _back_to_menu() -> void:
    _auto_save()
    if save_manager != null:
        save_manager.flush()
    get_tree().change_scene_to_file("res://scenes/main_menu.tscn")

## ── 存档 / 读档 ──
func _serialize() -> Dictionary:
    return {
        "chapter_id": current_chapter_id,
        "chapter_title": _get_chapter_data(current_chapter_id).get("title", ""),
        "line_index": current_line_index,
        "flags": flags,
        "stats": stats,
        "relationship_values": relationship_values,
        "ending_hints": ending_hints,
        "choice_log": choice_log,
        "completed_chapters": completed_chapters,
        "unlocked_knowledge": unlocked_knowledge,
        "backlog": backlog.slice(-80),
        "text_speed_index": text_speed_index,
        "volume_db": volume_db,
    }

func _deserialize(data: Dictionary) -> void:
    if data.is_empty():
        return
    flags = data.get("flags", flags)
    # JSON 读回来的数字是 float，统一转回 int（比较与 "%+d" 格式化都要求整型）
    # 注意：GDScript 的 `or` 返回 bool，不能写 `dict or {}`（会得到 true）
    var raw_stats = data.get("stats", {})
    if raw_stats is Dictionary and not raw_stats.is_empty():
        var loaded_stats := {}
        for key in raw_stats:
            loaded_stats[key] = int(raw_stats[key])
        stats = loaded_stats
    var raw_rels = data.get("relationship_values", {})
    if raw_rels is Dictionary and not raw_rels.is_empty():
        var loaded_rels := {}
        for key in raw_rels:
            loaded_rels[key] = int(raw_rels[key])
        relationship_values = loaded_rels
    ending_hints = data.get("ending_hints", [])
    choice_log = data.get("choice_log", [])
    completed_chapters = data.get("completed_chapters", [])
    unlocked_knowledge = data.get("unlocked_knowledge", [])
    backlog = data.get("backlog", [])
    text_speed_index = int(data.get("text_speed_index", text_speed_index))
    volume_db = float(data.get("volume_db", volume_db))
    typewriter_timer.wait_time = SPEEDS[text_speed_index]

    var cid: String = str(data.get("chapter_id", ""))
    var chapter := _get_chapter_data(cid)
    if chapter.is_empty():
        _start_prologue()
        return
    _load_chapter(chapter, cid)
    current_line_index = int(data.get("line_index", 0))
    _is_showing_ending = false
    _is_ending_displayed = false
    click_continue.text = "点击继续 ▼"
    chapter_title.text = chapter.get("title", "")
    _show_current_line()

func _auto_save() -> void:
    if save_manager != null:
        save_manager.save_game(-1, _serialize())

func _save_slot(slot: int) -> void:
    if save_manager == null:
        return
    if save_manager.save_game(slot, _serialize()):
        _toast("已存档：槽位 %d" % (slot + 1))
    else:
        _toast("存档失败")

func _load_slot(slot: int) -> void:
    if save_manager == null:
        return
    var data: Dictionary = save_manager.load_game(slot)
    if data.is_empty():
        _toast("槽位 %d 是空的" % (slot + 1))
        return
    menu_panel.visible = false
    _deserialize(data)
    _toast("已读档：槽位 %d" % (slot + 1))

func _open_save() -> void:
    menu_panel.visible = false
    _clear(flow_vbox)
    for i in range(3):
        var btn := Button.new()
        btn.text = "槽位 %d：%s" % [i + 1, save_manager.slot_summary(i) if save_manager else "（无存档模块）"]
        btn.pressed.connect(_save_slot.bind(i))
        flow_vbox.add_child(btn)
    var close := Button.new()
    close.text = "关闭"
    close.pressed.connect(func(): flow_panel.visible = false)
    flow_vbox.add_child(close)
    flow_panel.visible = true

func _open_load() -> void:
    menu_panel.visible = false
    _clear(flow_vbox)
    for i in range(3):
        var btn := Button.new()
        btn.text = "槽位 %d：%s" % [i + 1, save_manager.slot_summary(i) if save_manager else "（无存档模块）"]
        btn.pressed.connect(_load_slot.bind(i))
        flow_vbox.add_child(btn)
    var close := Button.new()
    close.text = "关闭"
    close.pressed.connect(func(): flow_panel.visible = false)
    flow_vbox.add_child(close)
    flow_panel.visible = true
'''
