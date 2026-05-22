"""图片下载模块 —— 异步批量下载，带进度回调。"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Callable, Awaitable

import httpx

import config

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], Awaitable[None]]
# (completed, total, current_filename)


async def download_images(
    image_urls: list[str],
    output_dir: Path,
    filename_prefix: str = "",
    *,
    max_concurrent: int = 8,
    on_progress: ProgressCallback | None = None,
) -> list[Path]:
    """异步批量下载图片。

    Args:
        image_urls: 图片 URL 列表
        output_dir: 输出目录
        filename_prefix: 文件名前缀
        max_concurrent: 最大并发数
        on_progress: 进度回调 (done, total, filename)

    Returns:
        成功下载的文件路径列表
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(max_concurrent)
    saved: list[Path] = []
    total = len(image_urls)
    done = 0

    async def _download_one(url: str, idx: int) -> Path | None:
        nonlocal done
        async with sem:
            ext = _guess_ext(url)
            filename = f"{filename_prefix}_{idx:05d}.{ext}" if filename_prefix else f"{uuid.uuid4().hex[:8]}.{ext}"
            filepath = output_dir / filename

            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200 and len(resp.content) > 1024:
                        filepath.write_bytes(resp.content)
                        done += 1
                        if on_progress:
                            await on_progress(done, total, filename)
                        return filepath
            except Exception as e:
                logger.debug("下载失败 %s: %s", url[:80], e)

            done += 1
            if on_progress:
                await on_progress(done, total, "")
            return None

    tasks = [_download_one(url, i) for i, url in enumerate(image_urls)]
    results = await asyncio.gather(*tasks)

    for r in results:
        if r is not None:
            saved.append(r)

    logger.info("下载完成: %d/%d 张", len(saved), total)
    return saved


def _guess_ext(url: str) -> str:
    """从 URL 猜测文件扩展名。"""
    url_lower = url.lower().split("?")[0]
    for ext in ("jpg", "jpeg", "png", "webp", "gif", "bmp"):
        if f".{ext}" in url_lower:
            return "jpg" if ext == "jpeg" else ext
    return "jpg"
