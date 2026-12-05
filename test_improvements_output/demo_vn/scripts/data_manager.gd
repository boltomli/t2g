## 数据管理器 - 加载和管理所有游戏数据
extends Node
class_name DataManager

static var _instance: DataManager

var story: Dictionary = {}
var characters: Dictionary = {}
var relationships: Dictionary = {}
var endings: Dictionary = {}
var knowledge: Array = []
var world_info: Dictionary = {}
var state_schema: Dictionary = {}

## 游戏状态
var current_chapter_id: String = ""
var completed_chapters: Array = []
var flags: Dictionary = {}
var stats: Dictionary = {}
var relationship_values: Dictionary = {}
var ending_hints: Array = []
var discovered_knowledge: Array = []

func _ready() -> void:
    _instance = self
    load_all_data()
    init_state()

static func get_instance() -> DataManager:
    return _instance

func load_all_data() -> void:
    story = _load_json("res://data/story.json")
    characters = _load_json("res://data/characters.json")
    relationships = _load_json("res://data/relationships.json")
    endings = _load_json("res://data/endings.json")
    var k = _load_json("res://data/knowledge.json")
    knowledge = k if k is Array else []
    world_info = _load_json("res://data/world.json")
    state_schema = story.get("state", {})

func _load_json(path: String) -> Dictionary:
    var file = FileAccess.open(path, FileAccess.READ)
    if file:
        var json = JSON.new()
        var result = json.parse(file.get_as_text())
        if result == OK:
            return json.data
    return {}

## 按 schema 初始化状态（flags / stats / relations）
func init_state() -> void:
    for f in state_schema.get("flags", []):
        flags[f.get("name", "")] = false
    for s in state_schema.get("stats", []):
        stats[s.get("name", "")] = int(s.get("initial", 0))
    for r in state_schema.get("relations", []):
        relationship_values[r.get("key", "")] = int(r.get("initial", 0))

func get_chapter(chapter_id: String) -> Dictionary:
    if chapter_id == "prologue":
        return story.get("prologue", {})
    elif chapter_id == "epilogue":
        return story.get("epilogue", {})
    for ch in story.get("chapters", []):
        if ch.get("id") == chapter_id:
            return ch
    return {}

func complete_chapter(chapter_id: String) -> void:
    if chapter_id not in completed_chapters:
        completed_chapters.append(chapter_id)

func set_flag(key: String, value) -> void:
    flags[key] = value

func get_flag(key: String, default = null):
    return flags.get(key, default)

func change_stat(key: String, delta: int) -> void:
    var meta: Dictionary = {}
    for s in state_schema.get("stats", []):
        if s.get("name", "") == key:
            meta = s
            break
    var value: int = int(stats.get(key, 0)) + delta
    if meta.has("min"):
        value = max(value, int(meta["min"]))
    if meta.has("max"):
        value = min(value, int(meta["max"]))
    stats[key] = value

func change_relationship(rel_key: String, delta: int) -> void:
    relationship_values[rel_key] = int(relationship_values.get(rel_key, 0)) + delta

func get_relationship_value(rel_key: String) -> int:
    return int(relationship_values.get(rel_key, 0))

func unlock_knowledge(knowledge_id: String) -> void:
    if knowledge_id not in discovered_knowledge:
        discovered_knowledge.append(knowledge_id)

## 数据驱动的结局判定：按 priority 从高到低，第一个命中的结局生效
func check_ending_conditions() -> String:
    var ordered: Array = endings.values()
    ordered.sort_custom(func(a, b): return int(a.get("priority", 0)) > int(b.get("priority", 0)))
    var fallback := ""
    for ending in ordered:
        if ending.get("default", false):
            fallback = ending.get("id", "")
        if ending.has("trigger") and evaluate_condition(ending["trigger"]):
            return ending.get("id", "")
    return fallback if fallback != "" else "normal"

func evaluate_condition(cond: Dictionary) -> bool:
    var ctype: String = cond.get("type", "")
    if ctype == "and":
        for child in cond.get("conditions", []):
            if not evaluate_condition(child):
                return false
        return true
    if ctype == "or":
        for child in cond.get("conditions", []):
            if evaluate_condition(child):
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
