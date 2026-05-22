"""质量过滤模块 —— 去重、模糊检测、内容分类。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import imagehash
import numpy as np
from PIL import Image

import config

logger = logging.getLogger(__name__)


@dataclass
class QualityReport:
    path: Path
    phash: str = ""
    blur_score: float = 0.0
    color_variance: float = 0.0
    edge_density: float = 0.0
    resolution: tuple[int, int] = (0, 0)
    is_duplicate: bool = False
    is_blurry: bool = False
    is_low_content: bool = False
    is_unreadable: bool = False  # 无法解码的图片
    passed: bool = False


class QualityFilter:
    """图像质量过滤器。

    使用方式:
        qf = QualityFilter()
        passed = qf.filter_batch(image_paths)
    """

    def __init__(
        self,
        hamming_threshold: int = config.PHASH_HAMMING_THRESHOLD,
        blur_min: float = config.BLUR_LAPLACIAN_MIN,
        min_resolution: tuple[int, int] = config.MIN_RESOLUTION,
        min_color_variance: float = config.MIN_COLOR_VARIANCE,
        min_edge_density: float = config.MIN_EDGE_DENSITY,
    ):
        self.hamming_threshold = hamming_threshold
        self.blur_min = blur_min
        self.min_resolution = min_resolution
        self.min_color_variance = min_color_variance
        self.min_edge_density = min_edge_density
        self._seen_hashes: list[str] = []  # 全局去重池

    def reset(self) -> None:
        """清空去重池。"""
        self._seen_hashes.clear()

    def analyze(self, image_path: Path) -> QualityReport:
        """分析单张图片，返回完整的 QualityReport。"""
        report = QualityReport(path=image_path)

        try:
            pil_img = Image.open(image_path)
            # GIF/PNG 透明通道处理
            if pil_img.mode in ("P", "PA", "LA", "RGBA", "RGBa"):
                pil_img = pil_img.convert("RGBA")
                bg = Image.new("RGBA", pil_img.size, (255, 255, 255, 255))
                pil_img = Image.alpha_composite(bg, pil_img)
            pil_img = pil_img.convert("RGB")

            pil_np = np.array(pil_img, dtype=np.uint8)
            if pil_np.size == 0 or pil_np.ndim != 3:
                report.is_unreadable = True
                report.passed = False
                return report

            cv_img = cv2.cvtColor(pil_np, cv2.COLOR_RGB2BGR)
            h, w = cv_img.shape[:2]
            report.resolution = (w, h)

            # 分辨率过滤
            if w < self.min_resolution[0] or h < self.min_resolution[1]:
                report.passed = False
                return report

            # 感知哈希
            report.phash = str(imagehash.phash(pil_img))

            # 模糊度 (Laplacian variance)
            gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
            report.blur_score = cv2.Laplacian(gray, cv2.CV_64F).var()

            # 颜色方差（检测黑屏/单色）
            report.color_variance = float(np.std(cv_img))

            # 边缘密度（检测纯文本/菜单画面）
            edges = cv2.Canny(gray, 50, 150)
            report.edge_density = float(np.count_nonzero(edges)) / (w * h)

            # ── 判定（三指标全 0 说明格式转换问题，放行）──
            if report.blur_score == 0 and report.color_variance == 0 and report.edge_density == 0:
                report.passed = True  # 格式问题但图片本身可能正常
            else:
                report.is_blurry = report.blur_score < self.blur_min
                report.is_low_content = (
                    report.color_variance < self.min_color_variance
                    or report.edge_density < self.min_edge_density
                )
                report.passed = not report.is_blurry and not report.is_low_content

        except Exception as e:
            logger.error("分析图片失败 %s: %s", image_path.name, e)
            report.is_unreadable = True
            report.passed = False

        return report

    def _is_dup(self, phash: str) -> bool:
        """判断哈希是否与已有图片重复。"""
        if not phash:
            return False
        for seen in self._seen_hashes:
            try:
                if imagehash.hex_to_hash(phash) - imagehash.hex_to_hash(seen) <= self.hamming_threshold:
                    return True
            except Exception:
                continue
        return False

    def filter_one(self, image_path: Path) -> QualityReport:
        """分析并过滤单张图片（含去重检查）。"""
        report = self.analyze(image_path)

        if report.passed and report.phash:
            if self._is_dup(report.phash):
                report.is_duplicate = True
                report.passed = False
            else:
                self._seen_hashes.append(report.phash)

        return report

    def filter_batch(self, image_paths: list[Path]) -> tuple[list[Path], list[QualityReport]]:
        """批量过滤图片。

        Returns:
            (通过的路径列表, 所有图片的报告列表)
        """
        passed: list[Path] = []
        all_reports: list[QualityReport] = []

        for i, p in enumerate(image_paths):
            if not p.exists():
                continue
            report = self.filter_one(p)
            all_reports.append(report)

            if report.passed:
                passed.append(p)
            else:
                reasons = []
                if report.is_duplicate:
                    reasons.append("重复")
                if report.is_blurry:
                    reasons.append(f"模糊({report.blur_score:.0f})")
                if report.is_low_content:
                    reasons.append(f"低内容(c={report.color_variance:.0f}, e={report.edge_density:.4f})")
                if report.resolution[0] < self.min_resolution[0]:
                    reasons.append(f"分辨率低({report.resolution[0]}x{report.resolution[1]})")
                logger.debug("丢弃: %s — %s", p.name, ", ".join(reasons))

        logger.info(
            "质量过滤: %d/%d 通过 (去重 %d, 模糊 %d, 低内容 %d)",
            len(passed),
            len(image_paths),
            sum(1 for r in all_reports if r.is_duplicate),
            sum(1 for r in all_reports if r.is_blurry),
            sum(1 for r in all_reports if r.is_low_content),
        )
        return passed, all_reports


def quick_filter(image_paths: list[Path]) -> list[Path]:
    """快捷过滤（使用默认参数）。"""
    qf = QualityFilter()
    passed, _ = qf.filter_batch(image_paths)
    return passed
