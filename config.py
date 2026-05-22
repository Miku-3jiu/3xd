"""项目配置 —— 所有可调参数集中管理。"""

import os
from pathlib import Path

# ── 路径 ──────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).parent
OUTPUT_DIR = PROJECT_ROOT / "output"
TMP_DIR = PROJECT_ROOT / "tmp"

# ── 搜索 ──────────────────────────────────────────────
# Google Custom Search（可选，不填就用 DuckDuckGo）
GOOGLE_CSE_API_KEY = os.environ.get("GOOGLE_CSE_API_KEY", "")
GOOGLE_CSE_CX = os.environ.get("GOOGLE_CSE_CX", "")
SEARCH_MAX_RESULTS = 50
SEARCH_TIMEOUT = 15  # 秒
# 搜索关键词模板: {keyword} 会被替换
SEARCH_QUERIES_WEB = [
    "{keyword} game",
    "{keyword} gameplay",
    "{keyword} online",
    "{keyword} HTML5",
    "{keyword} 游戏",
]
SEARCH_QUERIES_VIDEO = [
    "{keyword} gameplay no commentary",
    "{keyword} walkthrough",
    "{keyword} 试玩",
    "{keyword} 通关",
]

# ── 浏览器 / 截图 ──────────────────────────────────────
BROWSER_HEADLESS = True
BROWSER_TIMEOUT = 30_000  # 页面加载超时 ms
BROWSER_CONCURRENCY = 3   # 最多同时打开几个页面
SCREENSHOT_MIN_WIDTH = 1280
SCREENSHOT_MAX_WIDTH = 1920
SCREENSHOT_FORMAT = "jpeg"
SCREENSHOT_QUALITY = 90  # 0-100, jpeg 有效

# 常见 cookie / 广告弹窗的选择器
POPUP_SELECTORS = [
    "button[id*='accept']",
    "button[class*='accept']",
    "button[id*='cookie']",
    "button[aria-label*='Accept']",
    ".cookie-consent button",
    "[data-testid='cookie-policy-banner'] button",
    "#onetrust-accept-btn-handler",
    ".fc-cta-consent button",
    "button:has-text('Accept')",
    "button:has-text('AGREE')",
    "button:has-text('同意')",
    ".close-btn",
    "[aria-label='Close']",
    "[aria-label='Dismiss']",
]

# ── 视频 ──────────────────────────────────────────────
VIDEO_MAX_DURATION = 1800  # 最长 30 分钟
VIDEO_MAX_RESOLUTION = 1080  # 最高下载 1080p
VIDEO_MIN_FRAMES = 5  # 每个视频最少保留帧数
VIDEO_SCENE_THRESHOLD = 30  # PySceneDetect 阈值 (0-100)

# ── 质量过滤 ──────────────────────────────────────────
PHASH_HAMMING_THRESHOLD = 12  # Hamming distance ≤ 此值视为重复
BLUR_LAPLACIAN_MIN = 30       # Laplacian variance ≥ 此值才保留 (降低，游戏截图有大面积纯色)
MIN_RESOLUTION = (400, 300)   # 最小分辨率 (w, h) (降低，移动端截图可能较小)
MIN_COLOR_VARIANCE = 5        # 颜色方差最小值（过滤纯黑/纯白，游戏截图颜色丰富度各异）
MIN_EDGE_DENSITY = 0.001      # 边缘像素占比最小值（消除三消游戏平面设计边缘少的偏见）

# ── 输出 ──────────────────────────────────────────────
OUTPUT_JPEG_QUALITY = 92
METADATA_FILENAME = "metadata.json"
