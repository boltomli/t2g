# MiniMax 多媒体能力接入规划（S2 框架）

> 状态：**仅规划 + 代码框架，未做任何联调/测试**。默认仍是 `dryrun`，`MEDIA_MAX_*=0`，
> 不改任何既有默认行为；真实调用必须显式 `--backend minimax --yes`。

依据文档（2026-12-06 查阅）：

- 图片生成指南 <https://platform.minimax.cn/docs/guides/image-generation>
- 视频生成指南 <https://platform.minimax.cn/docs/guides/video-generation>
- 接口参考：`/v1/images/generations`、`/v1/images/edits`、`/v1/h3_image_context_ir`、
  `/v2/video_generation`、`/v2/query/video_generation[/{task_id}]`、
  `/v2/video_generation/{task_id}`（DELETE）、`/v2/h3_context_ir`、`/v2/video_regeneration`、
  `/v1/files/upload`

## 1. 目标与范围

**做**：把 MiniMax-H3-Image（文生图 / 图片编辑 / Prompt 增强 / 流式）与
MiniMax-H3（文生视频 / 首尾帧 / 多模态参考 / H3-Context-IR / 2K 再生成 / 任务管理）
封装成可插拔 provider，并接进现有四层媒体骨架的 L3 执行层。

**不做（本期）**：

- 音乐 / 音频：给定文档只覆盖图像与视频；音乐**永久走本地 mrt-toolkit**
  （`pi_mode/audio.py` → `audio/plan.json` → `python -m mrtlib.batch`），执行层在构造后端之前就把音乐任务
  路由过去（见 §4 / §8）；`generate_music` 保留 `BackendNotAvailable` 仅作显式报错
- 抠图 / 超分 / 图片问答：H3-Image 明确「暂不支持透明背景」，仍走外部实现或 ffmpeg
- 任何真实调用与验收（用户要求暂不测试）
- 改动 L1 提示词、运行时 `t2g_media_layer.gd`、既有 dryrun / external 后端行为

## 2. 能力矩阵

| 能力 | 接口 | 形态 | 关键约束 |
|---|---|---|---|
| 文生图 | `POST /v1/images/generations` | 同步（可 SSE） | prompt ≤ 32000 字符；n 1~10；`size` 与 `aspect_ratio`/`area` 二选一；面积 655,360~20,000,000 px；宽高比 1:3~3:1 |
| 图片编辑 | `POST /v1/images/edits` | 同步（可 SSE） | 参考图 1~16 张；请求体 ≤ 64 MiB；**始终开启 Prompt 增强** |
| 图片 Prompt 增强 | `POST /v1/h3_image_context_ir` | 同步 | 仅 `MiniMax-H3-Image`（Highspeed 不支持）；只返回 `revised_prompt` |
| 创建视频任务 | `POST /v2/video_generation` | 异步 | `content` 必含非空 `text`（≤ 7000 字符）；`resolution` + `duration` 必填；首尾帧与参考素材**互斥** |
| 查询任务 | `GET /v2/query/video_generation/{task_id}` | 同步 | 仅最近 7 天；成功取 `content.url`（或 IR 的 `content.prompt`） |
| 查询任务列表 | `GET /v2/query/video_generation` | 同步 | `page_num` / `page_size` / `filter.status` / `filter.task_ids` / `filter.model` / `filter.task_type` |
| 取消或删除 | `DELETE /v2/video_generation/{task_id}` | 同步 | queued→取消；succeeded/failed→删除；running/cancelled 不可操作 |
| 视频 Prompt 增强 | `POST /v2/h3_context_ir` | 异步 | 只返回增强 prompt，`task_type=h3_context_ir` |
| 视频再生成（2K） | `POST /v2/video_regeneration` | 异步 | 仅 `MiniMax-H3`；源须为 768P 规格；`source_task_id` 与 `content(base_video)` 二选一 |
| 文件上传 | `POST /v1/files/upload` | 同步 | `purpose=image_generation_input` / `video_generation_input`；引用为 `mm_file://{file_id}`，有效期 7 天 |

模型规格：

| 模型 | 分辨率 | 时长 |
|---|---|---|
| `MiniMax-H3` | 768P / 2K | 4~15 s |
| `MiniMax-H3-Highspeed` | 480P / 768P | 4~15 s |
| `MiniMax-H3-Lite` | 480P / 768P（参考模式不支持 `adaptive`） | 4~15 s |
| `MiniMax-H3-Max` | 480P / 768P | 5~15 s |

图片模型：`MiniMax-H3-Image`、`MiniMax-H3-Image-Highspeed`（参数与限制相同）。

## 3. 模块划分

```
pi_mode/media/providers/minimax/
├── config.py       环境变量 → MiniMaxConfig（key / base_url / 模型 / 超时）
├── errors.py       HTTP 状态码 → 异常类型（401/402/422/429/5xx 分类）
├── transport.py    Bearer 鉴权、JSON 请求、错误解析、SSE 迭代、下载
├── validators.py   本地预检：尺寸/宽高比/模型能力/时长/比例/content 组合
├── files.py        文件上传、mm_file:// 引用、data URI
├── images.py       文生图 / 图片编辑 / Prompt 增强 / 流式事件 / 落盘
└── videos.py       创建 / 查询 / 列表 / 取消删除 / Context-IR / 再生成 / 轮询 / 下载
pi_mode/media/backends/minimax.py   适配现有 MediaBackend 协议
pi_mode/media/music.py              音乐路由：复用 audio/plan.json + data/audio.json，给 mrtlib 生产命令（不调用 mrtlib）
```

设计要点：

- **零重试**：图片接口不幂等，超时或断开后服务端仍会计费；框架不做自动重试
- **预检优先**：能在本地判定的 400（尺寸、比例、模型能力、content 组合）先拦下，避免白花钱
- **同步/异步分层**：图片同步等结果；视频只提交任务并把 `task_id` 记进报告，轮询与下载是独立步骤
- **产物先落原件再归一**：下载到 `_media_raw/<project>/`，再走既有 `executor.register` 做 ffmpeg 归一/转码

## 4. 与现有骨架的接入点

| 位置 | 改动 |
|---|---|
| `backends/base.py` | `get_backend(name, project_path=None)` 增加 `minimax`；缺 API Key 时抛 `BackendNotAvailable` |
| `backends/minimax.py` | 实现 `generate_image` / `image_to_video` / `query_video`；音乐（指向本地 mrt-toolkit）、抠图、超分、问答明确报未实现 |
| `executor.py` | 非 dryrun 分支：图片「生成 → 下载 → register」；视频「提交 → 记 `submitted`」；新增 `poll_video_task`；音乐任务在构造后端之前就被路由掉（纯音乐任务不构造后端、不需要 `--yes`） |
| `media/music.py` | 音乐路由：找 `audio/plan.json` / `data/audio.json`，匹配 plan 条目与运行时 stem（`res://audio/<stem>`），给 `mrtlib.batch` 生产命令与后处理步骤 |
| `cli.py` | `--backend minimax`；真实后端强制 `--yes`；新增 `video-task` 子命令（查询 / 下载 / 登记） |

L1（`prompts/media_plan.txt`）、L2（`plan.py`）、L4（Godot 运行时）**不改**。

## 5. 安全与计费闸门

1. 默认 `MEDIA_BACKEND=dryrun`、`MEDIA_MAX_IMAGES/VIDEOS/MUSIC=0`，即「禁止任何生成」
2. 真实后端必须同时满足：`--backend minimax` + `--yes` + tier/max 闸门放行
3. 视频仍需显式 `--video-model` / `--video-duration` / `--video-resolution`
4. 视频默认 `generate_audio=false`（运行时 BGM 独立，且既有转码会剥离音轨）
5. 报告 `assets/media_report.json` 增加 `submitted` 列表，记录 `task_id` 便于事后对账

## 6. 配置（`.env`）

```
MINIMAX_API_KEY=                 # 必填，仅真实调用时读取
MINIMAX_BASE_URL=https://api.minimax.cn
MINIMAX_IMAGE_MODEL=MiniMax-H3-Image
MINIMAX_VIDEO_MODEL=MiniMax-H3
MINIMAX_IMAGE_TIMEOUT=660        # 服务端最长等待 600s，客户端超时需不低于 600
MINIMAX_VIDEO_TIMEOUT=120
MINIMAX_QUERY_TIMEOUT=60
MINIMAX_DOWNLOAD_TIMEOUT=600
MINIMAX_UPLOAD_TIMEOUT=300
```

## 7. 待验证清单（下一阶段，需要 API Key 与预算）

- [ ] 文生图：`aspect_ratio` + `area` 组合的实际输出宽高；`disable_prompt_enhanced` 分支
- [ ] 图片编辑：本地文件走 data URI 与 `mm_file://` 两种引用方式
- [ ] SSE：`partial_succeeded` / `partial_failed` / `completed` / `error` 事件与 `image_index` 归并
- [ ] 视频：首帧图生视频（i2va）`ratio=adaptive` 的实际比例；`generate_audio` 行为
- [ ] 视频任务生命周期：queued → running → succeeded/failed，7 天查询窗口
- [ ] 再生成：`source_task_id`（需白名单）与 `base_video`（须含音轨）两条路径
- [ ] 失败语义：422 内容安全、402 余额、429 限流、部分失败时 `data[].error`
- [ ] 端到端：生成 → 下载 → `register` 归一/转码 → Godot `--import` 后运行时加载

## 8. 已知缺口与风险

- **音乐不走 MiniMax（已定案）**：MiniMax 文档只覆盖图像与视频，音乐交给仓库已有的本地 mrt-toolkit 链路。
  执行层 `executor.run()` 在**构造后端之前**就把音乐任务路由到 `pi_mode/media/music.py`，把生产命令
  （`python -m mrtlib.batch "<plan.json>"`）、运行时落点（`res://audio/<cues 里的 stem>`）与后处理步骤
  写进 `media_report.json` 的 `skipped[].music`；`status` / `generate` 都会打印。因此纯音乐任务不会因缺
  `MINIMAX_API_KEY` 或缺 `--yes` 而失败，本仓库也不调用 mrtlib（未安装）。
- **立绘透明背景（已补齐框架，未联调）**：H3-Image 不支持透明背景，所以改成两段式 ——
  生成时在 prompt 末尾追加「均匀纯色色键背景」硬约束并写色键旁注（`pi_mode/media/matting.py`），
  生成后用本地 ffmpeg 色键抠图（`colorkey` + `despill` + alpha 校验）。抠图后端可插拔：
  `external`（委托 `pi_mode.assets`）→ `ffmpeg` → `none`。抠图失败保留不透明原图并写进报告。
  剩余限制见 §8.1。
- **视频不等待**：`generate` 只提交任务并把 `task_id` 记进 `media_report.json` 的 `submitted`；
  轮询 / 下载 / 登记由 `video-task` 子命令单独完成（视频通常要几分钟）。
- **无自动重试**：429 限流、5xx 都直接抛错，由调用方决定是否退避重试（图片接口重试会重复计费）。
- **时效性**：图片链接 24 小时、视频链接有时效、`mm_file://` 引用 7 天、任务查询窗口 7 天；
  框架的做法是「拿到就下载到 `_media_raw/` 再转存」。
- **再生成**：`source_task_id` 模式需开通白名单；`base_video` 必须含音轨且符合 768P 输出规格，
  返回 `task_id` 不代表校验通过。
- **未联调**：所有请求字段均来自文档，可能与实际响应有出入（见 §7 待验证清单）。
- **图片数量**：框架每项素材默认只取第一张成功的图（`n=1`）；多张候选需在 provider 层自行调用。

### 8.1 抠图链路的剩余限制

- **依赖模型听话**：色键只在背景是均匀纯色时成立；若模型画了渐变 / 场景 / 地面，
  采样会判定"非纯色"并拒绝抠图（保留不透明原图）—— 宁可不做也不误伤主体。
- **中性色背景被拒绝**：黑 / 白 / 灰背景做色键会误伤主体，模块直接拒绝；色键调色板只用绿 / 品红 / 蓝。
- **发丝与半透明边缘**：色键 + despill 对头发、半透明衣物会有残留或缺口，需要人工验收；
  `similarity` / `blend` 可调（CLI `matte --similarity --blend`）。
- **未联调**：色键参数（similarity=0.20 / blend=0.08）与阈值均未用真实立绘验证过。

## 9. 阶段

| 阶段 | 内容 | 状态 |
|---|---|---|
| S2-a | provider 框架（配置 / 传输 / 校验 / 图片 / 视频 / 文件） | 本次已落地（未测试） |
| S2-b | 后端适配 + 执行层真实分支 + CLI | 本次已落地（未测试） |
| S2-c | 联调与验收（见 §7） | 待做 |
| S3 | 视频转码打磨（首尾交叉淡化 / ping-pong） | 待做 |
| S4 | Twine / Quiz 媒体（音乐已定为本地 mrt-toolkit，不做音乐后端） | 待做 |
