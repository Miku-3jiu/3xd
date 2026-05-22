# 重叠三消类游戏截图采集系统 — 项目设计书

---

## 一、项目目标

构建一个爬虫 Agent，输入关键词（如"羊了个羊""Tile Explorer""三消游戏""重叠消除"），自动搜索网络上的相关游戏资源，并从网页或视频中提取清晰、不重复的游戏截图。

---

## 二、可行性分析

### 2.1 整体判断：可行，但分阶段

| 阶段 | 内容 | 可行性 | 难度 |
|------|------|--------|------|
| Phase 1 | 从游戏官网 / App Store / Google Play 获取截图 | 高 | 低 |
| Phase 2 | 从静态游戏网页（HTML5 游戏站）截图 | 高 | 中 |
| Phase 3 | 从 YouTube / Bilibili 视频提取帧 | 中 | 高 |
| Phase 4 | 自动判断截图是否"可用"（去重 + 质量评分） | 中 | 中高 |

核心结论：**Phase 1-2 是稳妥可行的，Phase 3 有较多困难需要逐个击破。**

### 2.2 数据源分析

| 数据源 | 优点 | 缺点 |
|--------|------|------|
| **Google Play / App Store** | 官方高清截图，结构化数据 | 数量有限（每个游戏 5-8 张），且不全是实际游戏界面 |
| **Steam** | 截图质量高，有社区上传的游戏内截图 | 需要用 Steam API 或解析页面 |
| **游戏门户站** (4399, CrazyGames, Poki 等) | HTML5 游戏可直接截图，量大 | 需要模拟浏览器，部分有反爬 |
| **YouTube** | 视频量大，能找到各种游戏的实际画面 | 需要下载视频 + 抽帧 + 去重，计算量大 |
| **Bilibili / 抖音** | 中文游戏内容多（尤其是羊了个羊类小游戏） | 反爬极强，抖音尤甚 |
| **微信公众号 / 小游戏** | 羊了个羊的原生平台 | **几乎不可爬**，微信小游戏是封闭生态 |
| **小红书 / 知乎** | 游戏截图帖多 | 反爬强，需登录 |

### 2.3 关键挑战

1. **视频抽帧去重**：同一段视频中 80% 的帧是相似的（过渡动画、静止画面），必须用感知哈希 + 聚类去重
2. **画质问题**：视频压缩导致帧不如原生截图清晰，需要质量评分过滤模糊帧
3. **中文平台反爬**：Bilibili、抖音、微信的 anti-bot 措施非常成熟
4. **游戏画面识别**：如何确认截到的图"确实是游戏画面"而非菜单/广告/片头片尾？需要训练或使用现成的分类模型
5. **Canvas/WebGL 游戏截图**：部分 HTML5 游戏用 WebGL 渲染，普通 DOM 截图是黑屏，必须用 Playwright 的整页截图模式

---

## 三、系统架构

```
┌──────────────────────────────────────────────────────────┐
│                      用户输入                              │
│         关键词 + 数据源选择 + 数量/质量要求                  │
└─────────────────────┬────────────────────────────────────┘
                      │
                      ▼
┌──────────────────────────────────────────────────────────┐
│                  搜索模块 (Searcher)                       │
│  Google Custom Search / Bing API / DuckDuckGo             │
│  ─ 用关键词构造搜索 query                                  │
│  ─ 收集 URL 列表（游戏站 + 视频链接）                       │
└─────────────────────┬────────────────────────────────────┘
                      │
          ┌───────────┴───────────┐
          ▼                       ▼
┌─────────────────┐     ┌─────────────────────┐
│  网页截图模块    │     │  视频处理模块        │
│  (PageCapture)  │     │  (VideoProcessor)   │
│                 │     │                     │
│  Playwright     │     │  yt-dlp 下载视频     │
│  模拟浏览器      │     │  OpenCV 抽帧        │
│  滚动截图        │     │  感知哈希去重        │
│  多分辨率        │     │  清晰度评分          │
└────────┬────────┘     └──────────┬──────────┘
         │                         │
         └───────────┬─────────────┘
                     ▼
┌──────────────────────────────────────────────────────────┐
│                质量过滤模块 (QualityFilter)                 │
│  ─ 去重（pHash + Hamming distance）                       │
│  ─ 模糊检测（Laplacian variance）                          │
│  ─ 游戏画面分类（是否是菜单/广告/黑屏）                      │
│  ─ 分辨率过滤（最小 720p）                                  │
└─────────────────────┬────────────────────────────────────┘
                      │
                      ▼
┌──────────────────────────────────────────────────────────┐
│                输出：分类存储的截图 + 元数据                  │
│  output/{game_name}/                                     │
│    ├── screenshots/                                       │
│    │     ├── src_googleplay_001.jpg                       │
│    │     ├── src_youtube_video123_frame_045.jpg           │
│    │     └── ...                                          │
│    └── metadata.json                                      │
└──────────────────────────────────────────────────────────┘
```

---

## 四、技术栈

| 组件 | 技术选型 | 理由 |
|------|---------|------|
| 语言 | Python 3.11+ | 爬虫生态最佳 |
| 浏览器自动化 | Playwright (async) | 比 Selenium 快，支持 WebGL 截图 |
| HTTP 请求 | httpx + BeautifulSoup | 轻量页面解析 |
| 视频下载 | yt-dlp | 支持 YouTube / Bilibili 等数百站 |
| 视频处理 | OpenCV (cv2) | 抽帧、图像处理 |
| 感知哈希 | imagehash (phash) | 高效的图像去重 |
| 质量评分 | OpenCV Laplacian | 模糊检测 |
| 搜索引擎 API | Google Custom Search API | 合规、结构化结果 |
| 任务队列 | asyncio + aiofiles | 异步 IO 最大化吞吐 |
| 反向代理池 | 可选 (scrapy-proxy-middleware) | 应对 IP 封锁 |

---

## 五、核心模块设计

### 5.1 搜索模块 — `searcher.py`

```
输入: keywords (list), source_types (list), max_results (int)
输出: [ {url, title, source_type, platform} ]

策略:
- Google CSE API: 搜索 "羊了个羊 game" / "羊了个羊 gameplay"
- 网页搜索: 搜 game portal URL 模式 (crazygames.com/*, poki.com/* 等)
- 视频搜索: 搜 "羊了个羊 试玩" / "tile explorer gameplay no commentary"
```

关键点：搜索引擎 API 有每日配额限制（Google CSE 免费 100 次/天），大规模使用需付费。

### 5.2 网页截图模块 — `page_capture.py`

```
核心流程:
1. Playwright 启动无头 Chromium
2. 导航到目标 URL
3. 等待页面加载完成 (networkidle)
4. 关闭 Cookie 弹窗 / 广告覆盖层
5. 全页截图 (full_page=True, 支持滚动)
6. 如果检测到 Canvas 元素，额外截取 Canvas 区域
7. 返回截图 bytes + 元数据
```

关键难点：
- **Cookie 弹窗处理**：需要一个弹窗关闭策略（检测常见 class/id）
- **游戏加载等待**：有些游戏需要点击"Play"按钮才能开始
- **iframe 内嵌游戏**：需要切换到 iframe context 再截图
- **WebGL 黑屏**：Playwright 的 `--use-gl=swiftshader` 参数可解决

### 5.3 视频处理模块 — `video_processor.py`

```
核心流程:
1. 用 yt-dlp 获取视频信息（不下载，先看时长/分辨率）
2. 过滤：时长 > 30min 的视频跳过（太长）
3. 下载视频到临时目录（限制最大分辨率 1080p 节省空间）
4. 使用 OpenCV 逐秒抽帧（或按场景切换检测抽帧）
5. 对每一帧：
   a. 计算 pHash
   b. 与已保存帧的哈希对比 (Hamming distance)
   c. 若 Hamming distance > 阈值 → 保留
   d. 计算 Laplacian 模糊度
   e. 若模糊度 < 阈值 → 丢弃
6. 保留帧写入输出目录
7. 清理临时视频文件
```

**场景切换检测（PySceneDetect）优于等间隔抽帧**：能更准确地捕捉不同游戏画面，而非大量重复帧。

### 5.4 质量过滤模块 — `quality_filter.py`

```
三道过滤:
1. 去重 (pHash): Hamming distance < 12 → 认为是重复图片
2. 模糊检测: Laplacian variance < 100 → 认为太模糊
3. 内容分类: 使用轻量模型 (MobileNetV3) 区分:
   - 游戏画面 (保留)
   - 菜单/UI (视情况保留)
   - 片头片尾/广告/黑屏 (丢弃)
```

关于内容分类：可以不用模型，改用启发式规则：
- 黑屏：平均像素值 < 30
- 纯文本画面：边缘密度低 + OCR 文字占比高
- 游戏画面：颜色丰富度 + 边缘密度高

启发式规则在初期更实用，无需训练数据和 GPU。

### 5.5 调度模块 — `agent.py`

```
Agent 主循环:
1. 接收用户输入 (keywords)
2. 搜索 → 获取 URL 列表
3. 对每个 URL 分类（网页/视频）
4. 并发处理（asyncio.gather）
   - 网页: 最多 3 个并发浏览器实例
   - 视频: 串行处理（下载带宽限制）
5. 汇总截图 → 质量过滤 → 输出
6. 生成 metadata.json
```

---

## 六、第一阶段实施计划（MVP）

### 建议先做 Phase 1：仅网页截图，不含视频

**理由**：
1. 网页截图（游戏门户站 + App Store）已经能覆盖大量素材
2. 视频处理的复杂度是指数级增长的（下载、抽帧、去重、画质）
3. 先验证搜索→截图→去重这条链路是否跑通
4. 大约 2-3 天可完成 MVP

**MVP 包含**：
- `searcher.py`：用 Google CSE 或 DuckDuckGo 搜索
- `page_capture.py`：Playwright 截图
- `quality_filter.py`：pHash 去重 + 模糊检测
- `agent.py`：命令行入口
- CLI 用法：`python agent.py --keywords "羊了个羊, tile match" --limit 50`

---

## 七、风险与应对

| 风险 | 概率 | 影响 | 应对措施 |
|------|------|------|----------|
| Google CSE API 超额 | 高 | 中 | 备用 DuckDuckGo/Bing，缓存搜索结果 |
| 目标网站反爬 (Cloudflare) | 高 | 高 | Playwright + stealth 插件，代理轮换 |
| Bilibili 下载失败 | 高 | 中 | yt-dlp 持续更新，备用 you-get |
| 视频抽帧结果全模糊 | 中 | 高 | 提高抽帧质量阈值，跳过低分辨率视频 |
| Canvas 截图黑屏 | 中 | 中 | Chromium 启动参数 `--use-gl=swiftshader` |
| 法律/版权风险 | 低 | 高 | 仅用于研究/学习，不公开发布截图集 |
| 微信小游戏无法获取 | 极高 | 中 | 放弃微信来源，用替代品（App Store / 游戏站） |

---

## 八、目录结构规划

```
datacollection/
├── agent.py                 # 主入口，CLI + Agent 调度
├── config.py                # 配置（API keys, 路径, 阈值）
├── searcher.py              # 搜索模块
├── page_capture.py          # 网页截图
├── video_processor.py       # 视频下载 + 抽帧
├── quality_filter.py        # 去重 + 质量评分
├── utils.py                 # 工具函数
├── output/                  # 截图输出目录
│   └── {game_name}/
│       ├── screenshots/
│       └── metadata.json
├── tmp/                     # 临时文件（视频下载缓存）
├── requirements.txt
└── DESIGN.md                # 本文件
```

---

## 九、总结

**这项目可以做，但应该分两步走：**

1. **先做网页截图版**（2-3 天 MVP）：从 Google Play、App Store、HTML5 游戏站获取截图。这个版本已经能产出有价值的结果，而且技术风险低。

2. **再做视频抽帧版**（追加 3-5 天）：加入 YouTube/Bilibili 视频源，使用 PySceneDetect 做场景切割 + pHash 去重。这个版本覆盖面大很多，但坑也多。

**最大的难点不是技术，而是数据源质量**：真正好玩的羊了个羊类游戏大部分是微信小游戏（封闭生态）或 APP，网页上可访问的 HTML5 版本质量参差不齐。视频是弥补这个 gap 的关键途径，但视频抽帧的画质天花板就在那里——如果用户需要高清截图，视频源可能不够用。
