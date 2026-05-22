"""搜索模块 v3 —— 国内游戏截图的真实来源。

策略：
  1. DDGS/百度文本搜索 "游戏名 截图" → 找到包含截图的网页
  2. 访问每个网页 → 提取页面中所有大图
  3. Bilibili 视频搜索 → 抽帧获取游戏画面
  4. DDGS 图片搜索 → 英文关键词补充
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse, quote

import config

logger = logging.getLogger(__name__)


@dataclass
class ImageResult:
    image_url: str
    thumbnail_url: str = ""
    title: str = ""
    source_url: str = ""
    source_domain: str = ""
    width: int = 0
    height: int = 0


@dataclass
class VideoResult:
    video_url: str
    title: str = ""
    thumbnail: str = ""
    duration: int = 0
    platform: str = ""


# ──────────────────────────────────────────────────────
# 1. DDGS 图片搜索 — 直接搜图片链接（Bing 后端）
# ──────────────────────────────────────────────────────

def search_images_direct(keywords: list[str], max_results: int = 100) -> list[ImageResult]:
    """直接图片搜索，返回可下载的图片直链。"""
    from ddgs import DDGS

    results: list[ImageResult] = []
    queries = []
    for kw in keywords:
        queries.append(f"{kw} 游戏截图")
        queries.append(f"{kw} gameplay screenshot")

    seen: set[str] = set()
    with DDGS() as ddgs:
        for query in queries:
            try:
                raw = list(ddgs.images(query, max_results=max(20, max_results // len(queries))))
            except Exception as e:
                logger.warning("图片搜索失败 %s: %s", query, e)
                continue

            for item in raw:
                img = item.get("image", "")
                if not img or not img.startswith("http"):
                    continue
                if img in seen:
                    continue
                seen.add(img)

                w = int(item.get("width", 0) or 0)
                h = int(item.get("height", 0) or 0)
                if w >= 300 and h >= 300:
                    results.append(ImageResult(
                        image_url=img,
                        thumbnail_url=item.get("thumbnail", ""),
                        title=item.get("title", ""),
                        source_url=item.get("url", ""),
                        source_domain=urlparse(item.get("url", "")).netloc,
                        width=w, height=h,
                    ))

    logger.info("图片搜索: %d 张", len(results))
    return results[:max_results]


# ──────────────────────────────────────────────────────
# 2. 文本搜索 + 页面图片提取 — "游戏名 截图" → 网页 → 下载图
# ──────────────────────────────────────────────────────

def _search_pages(keywords: list[str], max_results: int = 20) -> list[dict]:
    """搜索可能包含游戏截图的网页。"""
    from ddgs import DDGS

    pages: list[dict] = []
    queries = []
    for kw in keywords:
        queries.append(f"{kw} 游戏截图")
        queries.append(f"{kw} 试玩截图")
        queries.append(f"{kw} 通关截图")

    with DDGS() as ddgs:
        for query in queries:
            try:
                raw = list(ddgs.text(query, max_results=max(5, max_results // len(queries))))
            except Exception as e:
                logger.warning("文本搜索失败 %s: %s", query, e)
                continue

            for item in raw:
                url = item.get("href", "")
                if url and url.startswith("http"):
                    pages.append({"url": url, "title": item.get("title", ""), "query": query})

    return pages[:max_results]


async def _extract_images_from_page(url: str, max_images: int = 20) -> list[ImageResult]:
    """访问一个网页，提取其中所有大图。"""
    from playwright.async_api import async_playwright

    images: list[ImageResult] = []
    domain = urlparse(url).netloc

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
            page = await browser.new_page(viewport={"width": 1366, "height": 768})
            await page.goto(url, wait_until="domcontentloaded", timeout=15_000)
            await asyncio.sleep(2)

            # 滚动加载
            for _ in range(3):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(0.5)

            imgs = await page.query_selector_all("img")
            for img in imgs[:max_images * 2]:
                try:
                    src = await img.get_attribute("src")
                    if not src or not src.startswith("http"):
                        continue

                    # 跳过明显的小图标
                    w_str = await img.get_attribute("width") or "0"
                    h_str = await img.get_attribute("height") or "0"
                    natural_w = await img.evaluate("el => el.naturalWidth")
                    natural_h = await img.evaluate("el => el.naturalHeight")

                    w = natural_w or int(w_str) if w_str.isdigit() else 0
                    h = natural_h or int(h_str) if h_str.isdigit() else 0

                    if w >= 300 and h >= 300 and not src.endswith(".svg"):
                        images.append(ImageResult(
                            image_url=src,
                            source_url=url,
                            source_domain=domain,
                            width=w, height=h,
                        ))
                except Exception:
                    continue

            await browser.close()
    except Exception as e:
        logger.debug("提取页面图片失败 %s: %s", url[:60], e)

    return images[:max_images]


def search_pages_extract_images(
    keywords: list[str], max_pages: int = 10, max_images: int = 100
) -> list[ImageResult]:
    """搜索网页 → 访问 → 提取图片。"""
    pages = _search_pages(keywords, max_results=max_pages)
    logger.info("网页搜索: %d 个页面待提取图片", len(pages))

    all_images: list[ImageResult] = []

    async def _run():
        for p in pages:
            imgs = await _extract_images_from_page(p["url"], max_images=max_images // max_pages)
            all_images.extend(imgs)
            logger.info("  %s → %d 张", p["url"][:50], len(imgs))
        return all_images

    try:
        return asyncio.run(_run())
    except Exception as e:
        logger.error("页面图片提取异常: %s", e)
        return all_images


# ──────────────────────────────────────────────────────
# 3. Bilibili 视频搜索
# ──────────────────────────────────────────────────────

def search_videos(keywords: list[str], max_results: int = 10) -> list[VideoResult]:
    """搜索游戏视频 — 用 DDGS 文本搜索找视频链接，覆盖 B站/YouTube 等。"""
    from ddgs import DDGS

    results: list[VideoResult] = []
    seen_urls: set[str] = set()

    for kw in keywords:
        queries = [
            f"site:bilibili.com {kw} 试玩",
            f"site:bilibili.com {kw} 游戏",
            f"site:youtube.com {kw} gameplay",
        ]
        for query in queries:
            try:
                with DDGS() as ddgs:
                    raw = list(ddgs.text(query, max_results=max(5, max_results // 3)))
            except Exception as e:
                logger.warning("视频搜索失败 %s: %s", query, e)
                continue

            for item in raw:
                url = item.get("href", "")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)

                platform = ""
                if "bilibili.com" in url:
                    platform = "bilibili"
                elif "youtube.com" in url or "youtu.be" in url:
                    platform = "youtube"
                else:
                    continue  # 只保留已知视频平台

                results.append(VideoResult(
                    video_url=url,
                    title=item.get("title", ""),
                    platform=platform,
                ))

    logger.info("视频搜索: %d 个", len(results))
    return results[:max_results]


def _parse_duration(dur_str: str) -> int:
    parts = dur_str.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    elif len(parts) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    return 0


# ──────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────

def search_all(
    keywords: list[str],
    max_images: int = 200,
    max_videos: int = 5,
) -> tuple[list[ImageResult], list[VideoResult]]:
    """全网聚合搜索。

    策略：
      - 50% 配额给直接图片搜索（DDGS/Bing，返回可下载图片直链）
      - 30% 配额给页面图片提取（搜"截图" → 访问网页 → 提取所有大图）
      - 20% 配额给视频（B站视频 → 后续抽帧）
    """
    logger.info("=" * 50)
    logger.info("全网搜索: %s", keywords)
    logger.info("=" * 50)

    all_images: list[ImageResult] = []
    all_videos: list[VideoResult] = []

    # 1. 直接图片搜索 (50%)
    logger.info("[1/3] 直接图片搜索...")
    img_direct = search_images_direct(keywords, max_results=max_images // 2)
    all_images.extend(img_direct)
    logger.info("  直接搜图: %d 张", len(img_direct))

    # 2. 页面图片提取 (30%)
    logger.info("[2/3] 网页搜索 + 图片提取...")
    img_from_pages = search_pages_extract_images(
        keywords,
        max_pages=8,
        max_images=max_images // 3,
    )
    all_images.extend(img_from_pages)
    logger.info("  页面提取: %d 张", len(img_from_pages))

    # 3. 视频搜索
    logger.info("[3/3] 视频搜索...")
    videos = search_videos(keywords, max_results=max_videos)
    all_videos.extend(videos)
    logger.info("  视频: %d 个", len(videos))

    # 去重
    seen: set[str] = set()
    unique: list[ImageResult] = []
    for r in all_images:
        if r.image_url not in seen:
            seen.add(r.image_url)
            unique.append(r)

    logger.info("汇总: %d 张图片 + %d 个视频 (B站/YouTube)", len(unique), len(all_videos))
    return unique[:max_images], all_videos[:max_videos]
