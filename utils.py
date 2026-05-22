"""工具函数：日志、重试、文件命名、URL 校验。"""

import logging
import re
import time
import asyncio
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse
from config import OUTPUT_DIR, TMP_DIR


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        level=level,
    )


def retry(max_attempts: int = 3, delay: float = 1.0, backoff: float = 2.0):
    """异步重试装饰器。"""

    def deco(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            _delay = delay
            for attempt in range(1, max_attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt == max_attempts:
                        raise
                    logging.getLogger(func.__module__).warning(
                        "%s 第 %d/%d 次失败: %s — %s 秒后重试",
                        func.__name__, attempt, max_attempts, e, _delay,
                    )
                    await asyncio.sleep(_delay)
                    _delay *= backoff
            return None

        return wrapper

    return deco


def sync_retry(max_attempts: int = 3, delay: float = 1.0, backoff: float = 2.0):
    """同步重试装饰器。"""

    def deco(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            _delay = delay
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    if attempt == max_attempts:
                        raise
                    logging.getLogger(func.__module__).warning(
                        "%s 第 %d/%d 次失败: %s — %s 秒后重试",
                        func.__name__, attempt, max_attempts, e, _delay,
                    )
                    time.sleep(_delay)
                    _delay *= backoff
            return None

        return wrapper

    return deco


def safe_filename(name: str, max_len: int = 80) -> str:
    """将字符串转为安全的文件名片段。"""
    name = re.sub(r"[^\w\s\-_]", "", name, flags=re.UNICODE)
    name = re.sub(r"\s+", "_", name).strip("_")
    return name[:max_len]


def ensure_dirs(*dirs: Path) -> None:
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)


def is_video_url(url: str) -> bool:
    """判断 URL 是否指向视频平台。"""
    domain = urlparse(url).netloc.lower()
    video_domains = {
        "youtube.com", "www.youtube.com", "youtu.be",
        "bilibili.com", "www.bilibili.com", "b23.tv",
        "vimeo.com", "dailymotion.com",
    }
    return any(d in domain for d in video_domains)


def is_game_portal(url: str) -> bool:
    """判断 URL 是否来自已知游戏门户。"""
    domain = urlparse(url).netloc.lower()
    portal_patterns = [
        "crazygames", "poki", "coolmathgames", "kongregate",
        "addictinggames", "armorgames", "miniclip", "y8",
        "4399", "7k7k", "17yy",
    ]
    return any(p in domain for p in portal_patterns)


def is_app_store(url: str) -> bool:
    """判断 URL 是否来自应用商店。"""
    domain = urlparse(url).netloc.lower()
    store_patterns = [
        "play.google.com", "apps.apple.com",
        "appgallery.huawei.com",
    ]
    return any(p in domain for p in store_patterns)
