"""视频处理模块 —— 下载 + 场景检测 + 抽帧。"""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path

import cv2
import yt_dlp

import config
from utils import sync_retry

logger = logging.getLogger(__name__)


def _get_video_info(url: str) -> dict | None:
    """获取视频元信息（时长、分辨率等），不下载。"""
    ydl_opts = {"quiet": True, "no_warnings": True, "format": "best"}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            return info
    except Exception as e:
        logger.warning("获取视频信息失败 %s: %s", url, e)
        return None


def _download_video(url: str, output_path: Path, max_height: int = config.VIDEO_MAX_RESOLUTION) -> Path | None:
    """下载视频到指定路径，返回下载后的文件路径。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    template = str(output_path.with_suffix("")).replace("\\", "/")

    ydl_opts = {
        "format": f"bestvideo[height<={max_height}]+bestaudio/best[height<={max_height}]",
        "outtmpl": f"{template}.%(ext)s",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 60,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except Exception as e:
        logger.error("视频下载失败 %s: %s", url, e)
        return None

    # yt-dlp 可能产生 .mp4 / .webm / .mkv
    for ext in (".mp4", ".webm", ".mkv", ".flv"):
        candidate = output_path.with_suffix(ext)
        if candidate.exists():
            return candidate

    # 也检查带后缀的临时文件
    for f in output_path.parent.glob(output_path.stem + ".*"):
        if f.suffix in (".mp4", ".webm", ".mkv", ".flv", ".part"):
            return f

    logger.error("下载后找不到视频文件: %s", output_path)
    return None


def _extract_scene_frames(
    video_path: Path,
    output_dir: Path,
    filename_prefix: str = "",
    threshold: float = config.VIDEO_SCENE_THRESHOLD,
) -> list[Path]:
    """用 PySceneDetect 检测场景切换，从每个场景取中间帧。

    如果 scenedetect 库不可用，回退到等间隔抽帧。
    """
    saved: list[Path] = []

    try:
        from scenedetect import open_video, SceneManager
        from scenedetect.detectors import ContentDetector

        video = open_video(str(video_path))
        scene_manager = SceneManager()
        scene_manager.add_detector(ContentDetector(threshold=threshold))
        scene_manager.detect_scenes(video)

        scene_list = scene_manager.get_scene_list()
        if not scene_list:
            logger.warning("未检测到场景切换: %s，按间隔抽帧", video_path.name)
            return _extract_frames_interval(video_path, output_dir, filename_prefix)

        logger.info("检测到 %d 个场景: %s", len(scene_list), video_path.name)

        cap = cv2.VideoCapture(str(video_path))
        fps = cap.get(cv2.CAP_PROP_FPS)

        for idx, (start, end) in enumerate(scene_list):
            mid_time = (start.get_seconds() + end.get_seconds()) / 2
            frame_num = int(mid_time * fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_num)
            ret, frame = cap.read()
            if ret and frame is not None:
                out_path = output_dir / f"{filename_prefix}_scene{idx:03d}.{config.SCREENSHOT_FORMAT}"
                cv2.imwrite(str(out_path), frame, [cv2.IMWRITE_JPEG_QUALITY, config.OUTPUT_JPEG_QUALITY])
                saved.append(out_path)

        cap.release()

    except ImportError:
        logger.info("scenedetect 不可用，使用等间隔抽帧")
        saved = _extract_frames_interval(video_path, output_dir, filename_prefix)
    except Exception as e:
        logger.warning("场景检测异常 %s: %s，回退到等间隔抽帧", video_path.name, e)
        saved = _extract_frames_interval(video_path, output_dir, filename_prefix)

    return saved


def _extract_frames_interval(
    video_path: Path,
    output_dir: Path,
    filename_prefix: str = "",
    interval_sec: float = 3.0,
) -> list[Path]:
    """等间隔抽帧（回退方案）。"""
    saved: list[Path] = []
    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        logger.error("无法打开视频: %s", video_path)
        return saved

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / fps if fps > 0 else 0

    if duration > config.VIDEO_MAX_DURATION:
        logger.info("视频过长 (%.0fs)，跳过: %s", duration, video_path.name)
        cap.release()
        return saved

    interval_frames = int(interval_sec * fps)
    frame_idx = 0
    sample_count = 0

    while frame_idx < total_frames and sample_count < 200:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if ret and frame is not None:
            out_path = output_dir / f"{filename_prefix}_t{frame_idx:06d}.{config.SCREENSHOT_FORMAT}"
            cv2.imwrite(str(out_path), frame, [cv2.IMWRITE_JPEG_QUALITY, config.OUTPUT_JPEG_QUALITY])
            saved.append(out_path)
            sample_count += 1
        frame_idx += interval_frames

    cap.release()
    logger.debug("等间隔抽帧 %d 张: %s", len(saved), video_path.name)
    return saved


def process_video(
    url: str,
    output_dir: Path,
    filename_prefix: str = "",
) -> list[Path]:
    """处理单个视频：下载 → 场景检测 → 抽帧 → 清理临时文件。

    Returns:
        保存的截图路径列表。
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. 先获取视频信息，检查时长
    info = _get_video_info(url)
    if info:
        duration = info.get("duration", 0) or 0
        if duration > config.VIDEO_MAX_DURATION:
            logger.info("视频过长 (%ds)，跳过: %s", duration, url)
            return []
        logger.info("视频时长: %ds, 标题: %s", duration, info.get("title", "?"))

    # 2. 下载
    tmp_dir = config.TMP_DIR / "videos"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    video_filename = f"{filename_prefix}_{uuid.uuid4().hex[:8]}" if filename_prefix else uuid.uuid4().hex
    video_path = _download_video(url, tmp_dir / video_filename)

    if video_path is None or not video_path.exists():
        return []

    logger.info("视频下载完成: %s (%.1f MB)", video_path.name, video_path.stat().st_size / 1e6)

    # 3. 抽帧
    try:
        frames = _extract_scene_frames(video_path, output_dir, filename_prefix)
    finally:
        # 4. 清理临时视频文件
        try:
            video_path.unlink()
        except Exception:
            pass

    logger.info("视频处理完成: %d 帧 → %s", len(frames), output_dir)
    return frames


def process_videos(
    urls: list[str],
    output_dir: Path,
    filename_prefix: str = "",
) -> list[Path]:
    """批量处理视频（串行，避免带宽争抢）。"""
    all_frames: list[Path] = []
    for i, url in enumerate(urls):
        prefix = f"{filename_prefix}_v{i:03d}" if filename_prefix else f"v{i:03d}"
        try:
            frames = process_video(url, output_dir, prefix)
            all_frames.extend(frames)
        except Exception as e:
            logger.error("视频 %d 处理失败 %s: %s", i, url, e)
    return all_frames
