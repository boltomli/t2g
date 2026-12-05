## 主菜单
extends Control

func _ready() -> void:
    $CenterContainer/VBox/StartButton.pressed.connect(_on_start)
    $CenterContainer/VBox/SettingsButton.pressed.connect(_on_settings)

func _on_start() -> void:
    get_tree().change_scene_to_file("res://scenes/game.tscn")

func _on_settings() -> void:
    pass  # TODO: 设置界面
