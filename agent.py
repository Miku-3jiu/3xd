#!/usr/bin/env python3
"""游戏截图采集 Agent —— 主入口。

用法:
    python agent.py --keywords "羊了个羊, tile match" --limit 50
    python agent.py --keywords "match 3d" --no-video --max-pages 10
    python agent.py --keywords "merge game" --video-only --max-videos 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import config
from config import OUTPUT_DIR, TMP_DIR
from utils import setup_logging, safe_filename, ensure_dirs
from searcher import search
from page_capture import capture_urls, close_browser
from video_processor import process_videos
from quality_filter import QualityFilter

logger = logging.getLogger("agent")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="游戏截图采集 Agent —— 自动搜索并截取重叠三消类游戏画面",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python agent.py -k "羊了个羊, tile match" -n 50
  python agent.py -k "羊了个羊" --no-video
  python agent.py -k "match 3d game" --video-only --max-videos 5
  python agent.py -k "merge game" --google  # 使用 Google CSE
        """,
    )
    p.add_argument(
        "-k", "--keywords",
        required=True,
        help="搜索关键词，多个用逗号分隔，如 '羊了个羊, tile match'",
    )
    p.add_argument(
        "-n", "--limit",
        type=int,
        default=50,
        help="搜索结果上限 (默认 50)",
    )
    p.add_argument(
        "--no-video",
        action="store_true",
        help="跳过视频处理",
    )
    p.add_argument(
        "--no-web",
        action="store_true",
        help="跳过网页截图",
    )
    p.add_argument(
        "--video-only",
        action="store_true",
        help="仅处理视频",
    )
    p.add_argument(
        "--max-pages",
        type=int,
        default=20,
        help="最多截图网页数 (默认 20)",
    )
    p.add_argument(
        "--max-videos",
        type=int,
        default=5,
        help="最多处理视频数 (默认 5)",
    )
    p.add_argument(
        "--google",
        action="store_true",
        help="使用 Google CSE 搜索（需要配置 API key）",
    )
    p.add_argument(
        "-o", "--output",
        type=str,
        default=None,
        help="输出目录 (默认 output/)",
    )
    p.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="详细日志",
    )
    p.add_argument(
        "--headful",
        action="store_true",
        help="显示浏览器窗口（调试用）",
    )
    return p.parse_args()


async def run(args: argparse.Namespace) -> dict:
    """主流水线。"""
    setup_logging(args.verbose)
    start_time = time.time()

    # 解析关键词
    keywords = [kw.strip() for kw in args.keywords.split(",") if kw.strip()]
    game_name = safe_filename(keywords[0]) if keywords else "unnamed"

    # 输出目录
    base_output = Path(args.output) if args.output else OUTPUT_DIR / game_name
    web_output = base_output / "web"
    video_output = base_output / "video"
    final_output = base_output / "screenshots"
    ensure_dirs(web_output, video_output, final_output, TMP_DIR)

    logger.info("=" * 60)
    logger.info("游戏截图采集 Agent 启动")
    logger.info("关键词: %s", ", ".join(keywords))
    logger.info("输出目录: %s", base_output)
    logger.info("=" * 60)

    # 决定搜索范围
    include_video = not args.no_video or args.video_only
    include_web = not args.no_web or not args.video_only
    if args.video_only:
        include_web = False

    # ── 阶段 1: 搜索 ──
    logger.info("[1/4] 搜索中...")
    if args.google:
        from searcher import search_google_cse
        search_results = search_google_cse(keywords, max_results=args.limit)
    else:
        search_results = search(
            keywords,
            max_results=args.limit,
            include_video=include_video,
            include_web=include_web,
        )

    if not search_results:
        logger.error("未找到任何结果，请尝试其他关键词")
        return {"error": "no_results", "total": 0}

    # 分类
    web_urls = [r for r in search_results if r.source_type != "video"]
    video_urls = [r for r in search_results if r.source_type == "video"]

    # 限制数量
    web_urls = web_urls[:args.max_pages]
    video_urls = video_urls[:args.max_videos]

    logger.info(
        "搜索结果: %d 网页 + %d 视频 → 将处理 %d 网页 + %d 视频",
        sum(1 for r in search_results if r.source_type != "video"),
        sum(1 for r in search_results if r.source_type == "video"),
        len(web_urls),
        len(video_urls),
    )

    all_images: list[Path] = []

    # ── 阶段 2: 网页截图 ──
    if web_urls and include_web:
        logger.info("[2/4] 网页截图 (%d 个页面)...", len(web_urls))
        try:
            web_images = await capture_urls(
                [r.url for r in web_urls],
                web_output,
                filename_prefix="web",
            )
            all_images.extend(web_images)
            logger.info("网页截图: %d 张", len(web_images))
        finally:
            await close_browser()
    else:
        logger.info("[2/4] 跳过网页截图")

    # ── 阶段 3: 视频处理 ──
    if video_urls and include_video:
        logger.info("[3/4] 视频处理 (%d 个视频)...", len(video_urls))
        video_images = process_videos(
            [r.url for r in video_urls],
            video_output,
            filename_prefix="vid",
        )
        all_images.extend(video_images)
        logger.info("视频抽帧: %d 张", len(video_images))
    else:
        logger.info("[3/4] 跳过视频处理")

    # ── 阶段 4: 质量过滤 + 汇总 ──
    logger.info("[4/4] 质量过滤 (%d 张图片)...", len(all_images))
    qf = QualityFilter()
    passed, reports = qf.filter_batch(all_images)

    # 复制通过的图片到最终输出目录
    import shutil
    final_saved: list[Path] = []
    for i, img_path in enumerate(passed):
        dest = final_output / f"{game_name}_{i:04d}.{config.SCREENSHOT_FORMAT}"
        shutil.copy2(img_path, dest)
        final_saved.append(dest)

    # ── 生成元数据 ──
    metadata = {
        "game_name": game_name,
        "search_keywords": keywords,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_collected": len(all_images),
        "total_passed": len(passed),
        "elapsed_seconds": round(time.time() - start_time, 1),
        "sources": {
            "web_pages": len(web_urls),
            "videos": len(video_urls),
        },
        "quality_stats": {
            "duplicates_removed": sum(1 for r in reports if r.is_duplicate),
            "blurry_removed": sum(1 for r in reports if r.is_blurry),
            "low_content_removed": sum(1 for r in reports if r.is_low_content),
        },
        "screenshots": [
            {
                "filename": p.name,
                "phash": getattr(r, "phash", ""),
                "blur_score": round(getattr(r, "blur_score", 0), 1),
                "resolution": list(getattr(r, "resolution", (0, 0))),
            }
            for p, r in zip(final_saved, [r for r in reports if r.passed])
        ] if final_saved else [],
        "search_results": [
            {"url": r.url, "title": r.title, "source_type": r.source_type}
            for r in search_results
        ],
    }

    metadata_path = base_output / config.METADATA_FILENAME
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 打印汇总 ──
    logger.info("=" * 60)
    logger.info("采集完成!")
    logger.info("  总采集: %d 张", metadata["total_collected"])
    logger.info("  质量过滤后: %d 张", metadata["total_passed"])
    logger.info("  去重移除: %d", metadata["quality_stats"]["duplicates_removed"])
    logger.info("  模糊移除: %d", metadata["quality_stats"]["blurry_removed"])
    logger.info("  低内容移除: %d", metadata["quality_stats"]["low_content_removed"])
    logger.info("  耗时: %.1f 秒", metadata["elapsed_seconds"])
    logger.info("  输出: %s", final_output)
    logger.info("  元数据: %s", metadata_path)
    logger.info("=" * 60)

    return metadata


def main() -> None:
    args = parse_args()

    if args.headful:
        config.BROWSER_HEADLESS = False

    try:
        result = asyncio.run(run(args))
        if "error" in result:
            sys.exit(1)
    except KeyboardInterrupt:
        logger.info("用户中断")
        sys.exit(130)
    except Exception as e:
        logger.exception("致命错误: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
