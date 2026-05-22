"""Web 服务 v3 —— 百度图片 + B站视频 + 游戏论坛 + 质量过滤。"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from sse_starlette.sse import EventSourceResponse

import config
from config import OUTPUT_DIR, TMP_DIR
from searcher import search_all, ImageResult, VideoResult
from downloader import download_images
from video_processor import process_video
from quality_filter import QualityFilter
from utils import setup_logging, safe_filename, ensure_dirs

logger = logging.getLogger("server")

app = FastAPI(title="游戏截图采集系统 v3", version="3.0")
STATIC_DIR = Path(__file__).parent / "static"

_tasks: dict[str, dict] = {}
_task_events: dict[str, asyncio.Queue] = {}


def _emit(task_id: str, event: str, data: dict) -> None:
    if task_id in _task_events:
        try:
            _task_events[task_id].put_nowait({
                "event": event,
                "data": json.dumps(data, ensure_ascii=False),
            })
        except Exception:
            pass


async def _progress_cb(task_id: str, done: int, total: int, filename: str) -> None:
    _emit(task_id, "progress", {"done": done, "total": total, "filename": filename})


def _run_pipeline(keywords: list[str], limit: int, max_videos: int, task_id: str) -> dict:
    """执行完整流水线：多源搜索 → 图片下载 → 视频抽帧 → 质量过滤。"""
    try:
        game_name = safe_filename(keywords[0]) if keywords else "game"
        base_dir = OUTPUT_DIR / game_name
        raw_dir = base_dir / "raw"
        screenshots_dir = base_dir / "screenshots"
        thumbs_dir = base_dir / "thumbnails"
        for d in (raw_dir, screenshots_dir, thumbs_dir):
            d.mkdir(parents=True, exist_ok=True)

        # ── Phase 1: 多源搜索 ──
        _emit(task_id, "status", {"phase": "search", "message": "百度图片 + B站视频 + 游戏论坛 + 国际源 搜索中..."})
        images, videos = search_all(keywords, max_images=limit, max_videos=max_videos)

        if not images and not videos:
            _emit(task_id, "error", {"message": "所有数据源均未找到结果，请尝试其他关键词"})
            return {"error": "no_results"}

        all_downloaded: list[Path] = []
        all_image_meta: list[dict] = []

        # ── Phase 2: 下载图片 ──
        if images:
            _emit(task_id, "status", {
                "phase": "download_images",
                "message": f"找到 {len(images)} 张图片，下载中...",
            })
            image_urls = [r.image_url for r in images]
            loop = asyncio.new_event_loop()
            try:
                downloaded = loop.run_until_complete(
                    download_images(
                        image_urls, raw_dir, game_name,
                        max_concurrent=12,
                        on_progress=lambda d, t, f: _progress_cb(task_id, d, t, f),
                    )
                )
            finally:
                loop.close()
            all_downloaded.extend(downloaded)
            all_image_meta.extend([{
                "source_url": r.source_url,
                "source_domain": r.source_domain,
                "type": "image_search",
            } for r in images])

        # ── Phase 3: 视频抽帧 ──
        if videos:
            _emit(task_id, "status", {
                "phase": "download_videos",
                "message": f"处理 {len(videos)} 个视频，抽帧中...",
            })
            video_dir = base_dir / "video_frames"
            video_dir.mkdir(parents=True, exist_ok=True)

            for i, v in enumerate(videos):
                _emit(task_id, "progress", {
                    "done": i + 1, "total": len(videos),
                    "filename": f"处理视频: {v.title[:30]}...",
                })
                try:
                    frames = process_video(
                        v.video_url, video_dir,
                        filename_prefix=f"{game_name}_v{i:03d}",
                    )
                    all_downloaded.extend(frames)
                    all_image_meta.extend([{
                        "source_url": v.video_url,
                        "source_domain": v.platform,
                        "type": "video_frame",
                    } for _ in frames])
                    logger.info("视频抽帧: %s → %d 帧", v.video_url, len(frames))
                except Exception as e:
                    logger.warning("视频处理失败 %s: %s", v.video_url, e)

        # ── Phase 4: 质量过滤 ──
        _emit(task_id, "status", {
            "phase": "filter",
            "message": f"共采集 {len(all_downloaded)} 张，质量过滤中...",
        })
        qf = QualityFilter()
        passed, reports = qf.filter_batch(all_downloaded)

        # 复制到最终目录
        final_saved: list[Path] = []
        for i, img_path in enumerate(passed):
            ext = img_path.suffix or ".jpg"
            dest = screenshots_dir / f"{game_name}_{i:04d}{ext}"
            shutil.copy2(img_path, dest)
            final_saved.append(dest)

        # 生成缩略图
        for i, img_path in enumerate(passed):
            _make_thumbnail(img_path, thumbs_dir / f"{game_name}_{i:04d}.jpg")

        # 元数据
        metadata = {
            "task_id": task_id,
            "game_name": game_name,
            "keywords": keywords,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "sources": {
                "images_found": len(images),
                "videos_found": len(videos),
                "from_baidu": sum(1 for m in all_image_meta if m.get("source_domain") == "image.baidu.com"),
                "from_bilibili": sum(1 for m in all_image_meta if m.get("type") == "video_frame"),
                "from_forums": sum(1 for m in all_image_meta if m.get("source_domain") in [
                    "3dmgame.com", "gamersky.com", "taptap.cn", "ali213.net",
                ]),
            },
            "total_collected": len(all_downloaded),
            "total_passed": len(passed),
            "quality_stats": {
                "duplicates": sum(1 for r in reports if r.is_duplicate),
                "blurry": sum(1 for r in reports if r.is_blurry),
                "low_content": sum(1 for r in reports if r.is_low_content),
                "unreadable": sum(1 for r in reports if r.is_unreadable),
            },
            "screenshots": [
                {
                    "filename": p.name,
                    "resolution": list(getattr(r, "resolution", (0, 0))),
                    "blur_score": round(getattr(r, "blur_score", 0), 1),
                }
                for p, r in zip(final_saved, [r for r in reports if r.passed])
            ] if final_saved else [],
        }
        (base_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        _emit(task_id, "complete", metadata)
        return metadata

    except Exception as e:
        logger.exception("任务 %s 失败", task_id)
        _emit(task_id, "error", {"message": str(e)})
        return {"error": str(e)}


def _make_thumbnail(image_path: Path, output_path: Path, size: tuple = (400, 300)) -> None:
    try:
        from PIL import Image
        img = Image.open(image_path)
        img.thumbnail(size, Image.LANCZOS)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "JPEG", quality=75)
    except Exception:
        pass


# ── API ──────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/search")
async def api_search(
    keywords: str = Query(..., description="关键词，逗号分隔"),
    limit: int = Query(100, ge=10, le=300, description="最多搜多少张图片"),
    videos: int = Query(5, ge=0, le=20, description="最多处理几个视频"),
):
    kw_list = [k.strip() for k in keywords.split(",") if k.strip()]
    if not kw_list:
        return JSONResponse({"error": "请输入关键词"}, status_code=400)

    task_id = uuid.uuid4().hex[:12]
    _tasks[task_id] = {
        "status": "running", "keywords": kw_list,
        "started": datetime.now(timezone.utc).isoformat(),
    }
    _task_events[task_id] = asyncio.Queue()

    asyncio.create_task(
        asyncio.to_thread(_run_pipeline, kw_list, limit, videos, task_id)
    )

    return {"task_id": task_id}


@app.get("/api/progress/{task_id}")
async def api_progress(task_id: str):
    if task_id not in _task_events:
        return JSONResponse({"error": "任务不存在"}, status_code=404)

    async def event_stream():
        q = _task_events[task_id]
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=30)
                    yield msg
                    if msg["event"] in ("complete", "error"):
                        break
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            _task_events.pop(task_id, None)

    return EventSourceResponse(event_stream())


@app.get("/api/results/{game_name}")
async def api_results(game_name: str):
    metadata_path = OUTPUT_DIR / game_name / "metadata.json"
    if metadata_path.exists():
        return JSONResponse(json.loads(metadata_path.read_text(encoding="utf-8")))
    return JSONResponse({"error": "未找到该游戏的采集记录"}, status_code=404)


@app.get("/api/gallery/{game_name}")
async def api_gallery(game_name: str):
    screenshots_dir = OUTPUT_DIR / game_name / "screenshots"
    thumb_dir = OUTPUT_DIR / game_name / "thumbnails"
    if not screenshots_dir.exists():
        return JSONResponse([])

    images = []
    for f in sorted(screenshots_dir.iterdir()):
        if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            thumb_name = f.stem + ".jpg"
            images.append({
                "filename": f.name,
                "url": f"/api/image/{game_name}/screenshots/{f.name}",
                "thumbnail": f"/api/image/{game_name}/thumbnails/{thumb_name}",
                "size": f.stat().st_size,
            })
    return JSONResponse(images)


@app.get("/api/image/{game_name}/{subdir}/{filename}")
async def serve_image(game_name: str, subdir: str, filename: str):
    path = OUTPUT_DIR / game_name / subdir / filename
    if not path.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path)


@app.get("/api/games")
async def list_games():
    games = []
    for d in sorted(OUTPUT_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if d.is_dir() and (d / "metadata.json").exists():
            try:
                meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
                ss_dir = d / "screenshots"
                count = len(list(ss_dir.iterdir())) if ss_dir.exists() else 0
                games.append({
                    "name": d.name,
                    "keywords": meta.get("keywords", []),
                    "count": count,
                    "timestamp": meta.get("timestamp", ""),
                })
            except Exception:
                pass
    return JSONResponse(games)


@app.get("/")
async def index():
    html_path = STATIC_DIR / "index.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>前端文件未找到</h1>", status_code=404)


def main():
    import uvicorn
    setup_logging(True)
    ensure_dirs(OUTPUT_DIR, TMP_DIR, STATIC_DIR)
    logger.info("启动 Web 服务器 v3: http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")


if __name__ == "__main__":
    main()
