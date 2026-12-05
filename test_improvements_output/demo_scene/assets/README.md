# 素材清单

本目录由 `pi_mode/assets.py` 生成，只描述**需要什么素材**，不含图片。所有素材都可选：缺失时运行时用色块/剪影占位，游戏照常可玩。

- 背景 2 张 · 立绘 2 张

## 放置位置

```
<project>/images/bg_<location_id>.png       # 1920x1080，无人物无文字
<project>/images/portrait_<name_id>.png     # 512x1024，透明背景
<project>/audio/<stem>.ogg                  # 见 audio/README.md
```

`<id>` 的规则：非字母数字字符转下划线（与运行时 `_safe_id` 一致），具体值见 `manifest.json` 的 `path` 字段。

## 生成建议

`manifest.json` 里每项都带 `prompt`，可直接喂给图像模型；也可以手绘或买素材。建议先只做**主要角色 1–2 张 + 主要地点 2–3 张**，其余保持占位，风格统一比数量重要。

## 清单

- `res://images/bg_鲁镇酒店柜台.png` — background（背景：鲁镇酒店柜台）
- `res://images/bg_鲁镇街头.png` — background（背景：鲁镇街头）
- `res://images/portrait_孔乙己.png` — portrait（立绘：孔乙己）
- `res://images/portrait_掌柜.png` — portrait（立绘：掌柜）
