## 音频管理器（由 Text2Game 生成）
##
## 层结构：bed（循环底噪，交叉淡化）+ stinger（一次性）+ sfx（程序化合成）。
## 三级兜底：目标 bed → 通用 fallback bed → 静音；任何缺失都不得报错。
## BGM 素材由 pi_mode/audio.py 生成的 plan.json 经 mrt-toolkit 预生成，
## 见 docs/IMPROVEMENTS.md §6。
extends Node
class_name AudioManager

var cues: Dictionary = {}
var enabled: bool = false
var bed_volume_db: float = -10.0
var sfx_volume_db: float = -20.0

var _bed_a: AudioStreamPlayer
var _bed_b: AudioStreamPlayer
var _active: AudioStreamPlayer
var _stinger: AudioStreamPlayer
var _sfx: AudioStreamPlayer
var _current_key: String = ""
var _sfx_streams: Dictionary = {}
var _extensions: Array = [".ogg", ".wav", ".opus", ".mp3"]

func _ready() -> void:
    cues = _load_json("res://data/audio.json")
    enabled = not cues.is_empty() and bool(cues.get("enabled", true))
    bed_volume_db = float(cues.get("bed_volume_db", -10.0))
    sfx_volume_db = float(cues.get("sfx_volume_db", -20.0))
    if cues.get("extensions", null) is Array:
        _extensions = cues["extensions"]

    _bed_a = _make_player(bed_volume_db)
    _bed_b = _make_player(bed_volume_db)
    _stinger = _make_player(-6.0)
    _sfx = _make_player(sfx_volume_db)
    _bed_a.finished.connect(_on_bed_finished.bind(_bed_a))
    _bed_b.finished.connect(_on_bed_finished.bind(_bed_b))
    _active = _bed_a

    # 程序化 SFX：不需要任何素材文件
    _sfx_streams["type"] = _make_tone(880.0, 0.03, 0.25, 60.0)
    _sfx_streams["click"] = _make_tone(520.0, 0.05, 0.35, 40.0)
    _sfx_streams["choice"] = _make_tone(660.0, 0.12, 0.45, 18.0)
    _sfx_streams["unlock"] = _make_tone(990.0, 0.18, 0.4, 12.0)

func _make_player(volume_db: float) -> AudioStreamPlayer:
    var p := AudioStreamPlayer.new()
    p.volume_db = volume_db
    add_child(p)
    return p

func _load_json(path: String) -> Dictionary:
    if not FileAccess.file_exists(path):
        return {}
    var file = FileAccess.open(path, FileAccess.READ)
    if file == null:
        return {}
    var json = JSON.new()
    if json.parse(file.get_as_text()) == OK and json.data is Dictionary:
        return json.data
    return {}

func _load_stream(res_path: String) -> AudioStream:
    if res_path == "" or res_path.ends_with("/"):
        return null
    if ResourceLoader.exists(res_path):
        var s = load(res_path)
        if s is AudioStream:
            return s
    if FileAccess.file_exists(res_path) and ClassDB.class_has_method("AudioStreamWAV", "load_from_file"):
        var w = AudioStreamWAV.load_from_file(res_path)
        if w != null:
            return w
    return null

func _cue_stream(entry) -> AudioStream:
    var stem := ""
    if entry is Dictionary:
        stem = str(entry.get("stem", entry.get("file", "")))
    elif entry is String:
        stem = entry
    if stem == "":
        return null

    var base := stem
    for ext in _extensions:
        if base.ends_with(str(ext)):
            base = base.substr(0, base.length() - str(ext).length())
            break
    for ext in _extensions:
        var stream := _load_stream("res://audio/" + base + str(ext))
        if stream != null:
            return stream
    return null

## 按章节切换 bed（章节 → cues.chapter_cues 映射）
func play_bed_for_chapter(chapter_id: String) -> void:
    if not enabled:
        return
    var key: String = str(cues.get("chapter_cues", {}).get(chapter_id, ""))
    play_bed(key)

func play_bed(key: String) -> void:
    if not enabled or key == "" or key == _current_key:
        return
    var stream := _cue_stream(cues.get("beds", {}).get(key, null))
    if stream == null:
        stream = _cue_stream(cues.get("fallback_bed", null))
    if stream == null:
        _current_key = key  # 记住，避免反复尝试；保持静音
        return

    _current_key = key
    var incoming := _bed_b if _active == _bed_a else _bed_a
    var outgoing := _active
    incoming.stream = stream
    incoming.volume_db = -45.0
    incoming.play()

    var tw := create_tween()
    tw.set_parallel(true)
    tw.tween_property(incoming, "volume_db", bed_volume_db, 1.8)
    if outgoing.playing:
        tw.tween_property(outgoing, "volume_db", -45.0, 1.8)
        tw.chain().tween_callback(outgoing.stop)
    _active = incoming

func _on_bed_finished(player: AudioStreamPlayer) -> void:
    if player == _active and player.stream != null:
        player.play()

## 一次性 stinger（结局等），同时对 bed 做 ducking
func play_stinger(key: String) -> void:
    if not enabled:
        return
    var stream := _cue_stream(cues.get("stingers", {}).get(key, null))
    if stream == null:
        return
    _stinger.stream = stream
    _stinger.play()
    if _active != null and _active.playing:
        var tw := create_tween()
        tw.tween_property(_active, "volume_db", bed_volume_db - 12.0, 0.4)
        tw.tween_interval(max(1.0, _stinger.stream.get_length() - 0.8))
        tw.tween_property(_active, "volume_db", bed_volume_db, 1.0)

func play_sfx(name: String) -> void:
    if not enabled:
        return
    var stream: AudioStream = _sfx_streams.get(name, null)
    if stream == null:
        return
    _sfx.stream = stream
    _sfx.play()

## 程序化合成一个带指数衰减的正弦音（16bit 单声道）
func _make_tone(freq: float, duration: float, volume: float, decay: float) -> AudioStreamWAV:
    var rate := 22050
    var count := int(duration * rate)
    var data := PackedByteArray()
    data.resize(count * 2)
    for i in count:
        var t := float(i) / float(rate)
        var sample := sin(TAU * freq * t) * exp(-decay * t) * volume
        data.encode_s16(i * 2, int(clamp(sample, -1.0, 1.0) * 32767.0))
    var stream := AudioStreamWAV.new()
    stream.format = AudioStreamWAV.FORMAT_16_BITS
    stream.mix_rate = rate
    stream.stereo = false
    stream.data = data
    return stream
