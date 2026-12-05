## 存档与归档（由 Text2Game 生成）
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
