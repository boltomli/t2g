#!/usr/bin/env python3
"""媒体骨架 - 第三方服务 provider（可插拔）

每个 provider 只负责"把一次生成请求翻译成 HTTP 调用并把结果取回本地"，
不涉及预算闸门、路径换算与运行时绑定 —— 那些仍在 L2 / L3 / L4。
"""

__all__: list = []
