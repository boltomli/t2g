#!/usr/bin/env python3
"""媒体骨架 - 后端集合（默认 dryrun）"""

from pi_mode.media.backends.base import BackendNotAvailable, MediaBackend, get_backend

__all__ = ["MediaBackend", "BackendNotAvailable", "get_backend"]
