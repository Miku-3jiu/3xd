"""网页截图模块 —— Playwright 异步浏览器 + 游戏页面截图。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

import config
from utils import retry

logger = logging.getLogger(__name__)

# 全局浏览器实例（模块级别单例）
_browser: Optional[Browser] = None
_context: Optional[BrowserContext] = None
_semaphore: asyncio.Semaphore = asyncio.Semaphore(config.BROWSER_CONCURRENCY)


async def _get_context() -> BrowserContext:
    """获取或创建浏览器上下文（延迟初始化）。"""
    global _browser, _context
    if _context is None:
        pw = await async_playwright().start()
        _browser = await pw.chromium.launch(
            headless=config.BROWSER_HEADLESS,
            args=[
                "--use-gl=swiftshader",  # 解决 WebGL 黑屏
                "--no-sandbox",
                "--disable-web-security",
                "--disable-features=VizDisplayCompositor",
            ],
        )
        _context = await _browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=1,
            locale="en-US",
        )
        logger.info("浏览器已启动 (headless=%s)", config.BROWSER_HEADLESS)
    return _context


async def close_browser() -> None:
    """关闭浏览器，释放资源。"""
    global _browser, _context
    if _context:
        await _context.close()
        _context = None
    if _browser:
        await _browser.close()
        _browser = None
        logger.info("浏览器已关闭")


async def _dismiss_popups(page: Page) -> None:
    """尝试关闭常见的 Cookie / 广告弹窗。"""
    for selector in config.POPUP_SELECTORS:
        try:
            btn = page.locator(selector).first
            if await btn.is_visible(timeout=500):
                await btn.click(timeout=1000)
                logger.debug("关闭弹窗: %s", selector)
                await asyncio.sleep(0.3)
        except Exception:
            continue

    # 额外尝试：按 ESC 关闭一些 modal
    try:
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.2)
    except Exception:
        pass


async def _try_click_play(page: Page) -> None:
    """尝试自动点击游戏开始按钮。"""
    play_selectors = [
        "button:has-text('Play')",
        "button:has-text('PLAY')",
        "button:has-text('Start')",
        "button:has-text('开始')",
        "button:has-text('开始游戏')",
        ".play-btn",
        ".start-btn",
        "#play-button",
        "[data-action='play']",
        ".game-play-btn",
    ]
    for selector in play_selectors:
        try:
            btn = page.locator(selector).first
            if await btn.is_visible(timeout=500):
                await btn.click(timeout=1000)
                logger.debug("点击开始按钮: %s", selector)
                await asyncio.sleep(2)  # 等游戏加载
                return
        except Exception:
            continue


async def _find_canvas(page: Page) -> Optional[dict]:
    """检测页面中的 Canvas / WebGL 元素。"""
    try:
        canvases = page.locator("canvas")
        count = await canvases.count()
        if count > 0:
            # 找面积最大的 canvas
            best = None
            best_area = 0
            for i in range(count):
                box = await canvases.nth(i).bounding_box()
                if box and box["width"] * box["height"] > best_area:
                    best_area = box["width"] * box["height"]
                    best = box
            return best
    except Exception:
        pass
    return None


async def capture_page(url: str, output_dir: Path, filename_prefix: str = "") -> list[Path]:
    """打开 URL 并截图，返回保存的截图路径列表。

    自动处理：
    - Cookie / 广告弹窗关闭
    - 游戏开始按钮点击
    - Canvas 元素单独截图
    - 全页滚动截图
    """
    async with _semaphore:
        ctx = await _get_context()
        page = await ctx.new_page()
        saved: list[Path] = []

        try:
            logger.info("打开页面: %s", url)
            await page.goto(url, wait_until="networkidle", timeout=config.BROWSER_TIMEOUT)
            await asyncio.sleep(1)

            # 关闭弹窗
            await _dismiss_popups(page)
            await asyncio.sleep(0.5)

            # 对于游戏门户，尝试点开始
            await _try_click_play(page)
            await asyncio.sleep(1)

            # 再检查一次弹窗
            await _dismiss_popups(page)

            # ── 截图 1: 当前视口 ──
            viewport_path = output_dir / f"{filename_prefix}_viewport.{config.SCREENSHOT_FORMAT}"
            await page.screenshot(
                path=str(viewport_path),
                full_page=False,
                type=config.SCREENSHOT_FORMAT,
                quality=config.SCREENSHOT_QUALITY,
            )
            saved.append(viewport_path)
            logger.debug("视口截图: %s", viewport_path.name)

            # ── 截图 2: 全页截图 ──
            fullpage_path = output_dir / f"{filename_prefix}_fullpage.{config.SCREENSHOT_FORMAT}"
            await page.screenshot(
                path=str(fullpage_path),
                full_page=True,
                type=config.SCREENSHOT_FORMAT,
                quality=config.SCREENSHOT_QUALITY,
            )
            saved.append(fullpage_path)
            logger.debug("全页截图: %s", fullpage_path.name)

            # ── 截图 3: Canvas 元素（如果有）──
            canvas_box = await _find_canvas(page)
            if canvas_box and canvas_box["width"] >= 400 and canvas_box["height"] >= 300:
                canvas_path = output_dir / f"{filename_prefix}_canvas.{config.SCREENSHOT_FORMAT}"
                await page.screenshot(
                    path=str(canvas_path),
                    clip=canvas_box,
                    type=config.SCREENSHOT_FORMAT,
                    quality=config.SCREENSHOT_QUALITY,
                )
                saved.append(canvas_path)
                logger.debug("Canvas 截图: %s (%.0fx%.0f)",
                             canvas_path.name, canvas_box["width"], canvas_box["height"])

            # ── 滚动截图（对长页面）──
            scroll_height = await page.evaluate("document.body.scrollHeight")
            viewport_height = await page.evaluate("window.innerHeight")
            if scroll_height > viewport_height * 2:
                for scroll_idx, scroll_y in enumerate(
                    range(viewport_height, scroll_height, viewport_height), start=1
                ):
                    if scroll_idx >= 5:  # 最多滚 4 次
                        break
                    await page.evaluate(f"window.scrollTo(0, {scroll_y})")
                    await asyncio.sleep(0.5)
                    scroll_path = output_dir / f"{filename_prefix}_scroll{scroll_idx}.{config.SCREENSHOT_FORMAT}"
                    await page.screenshot(
                        path=str(scroll_path),
                        full_page=False,
                        type=config.SCREENSHOT_FORMAT,
                        quality=config.SCREENSHOT_QUALITY,
                    )
                    saved.append(scroll_path)

        except Exception as e:
            logger.error("截图失败 %s: %s", url, e)
        finally:
            await page.close()

        return saved


async def capture_urls(
    urls: list[str],
    output_dir: Path,
    filename_prefix: str = "",
    *,
    max_concurrent: int = config.BROWSER_CONCURRENCY,
) -> list[Path]:
    """并发截图多个 URL。"""
    all_saved: list[Path] = []
    sem = asyncio.Semaphore(max_concurrent)

    async def _capture_one(url: str, idx: int) -> list[Path]:
        async with sem:
            prefix = f"{filename_prefix}_{idx:03d}" if filename_prefix else f"page_{idx:03d}"
            return await capture_page(url, output_dir, prefix)

    tasks = [_capture_one(url, i) for i, url in enumerate(urls)]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    for i, result in enumerate(results):
        if isinstance(result, Exception):
            logger.error("URL %d (%s) 截图异常: %s", i, urls[i] if i < len(urls) else "?", result)
        elif result:
            all_saved.extend(result)

    logger.info("批量截图完成: %d 张", len(all_saved))
    return all_saved
