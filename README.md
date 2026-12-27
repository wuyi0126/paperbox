# 纸阅 PaperBox — AI 论文双语精读 · 3 分钟速读 · 实验体检工作台

专为科研人员与 AI 工程师打造的本地论文阅读与辅助分析工具：**零第三方 Python 依赖**（纯 macOS Python 3 标准库 + 原生 `PDFKit`/`Quartz` + 轻量网页前端），开箱即用、免 API Key 即可体验核心能力，所有数据、译文缓存与可选密钥仅保存在本机。

---

## 核心特性

### 1. 找论文 & 书架管理
- **聚合搜索**：同时检索 **arXiv + OpenAlex**，支持按关键词、arXiv ID、来源、引用数、年份筛选。
- **书架分类文件夹**：支持自由新建/重命名/删除文件夹，将论文归类管理，按「待看 / 在读 / 已读 / 收藏」筛选。
- **一键下载 & 整文件夹导入**：线上论文一键下载 PDF 到本地并同步缓存；本地支持单文件、多文件、或直接拖拽/选择**整个文件夹**批量导入（自动建同名分类）。

### 2. 符合人类阅读习惯的多模式双语精读（免 Key 即用）
- **3 分钟极速快读（Keshav Pass-1 + Andrew Ng 图表先看）**：一键生成 5C 纸面体检、AI 实验配置条、中文摘要、核心贡献、量化提升数字、图表走廊、结论 vs 局限对照与 5C 裁决卡。
- **静默双语 / 双语对照 / 仅原文 / 原版 PDF**：
  - 优先解析 arXiv 原生公式 HTML（保留 `<math>` 公式与表格）；本地 PDF 通过 macOS 原生 `PDFKit` + `Quartz` 精准抠取图表、去除图内框字噪声、跨页断句自动拼接、作者/单位小字降噪、参考文献默认折叠。
  - 翻译前自动保护公式与代码占位符，滚动即译 + 本地 SQLite 缓存，二次打开秒开，并对中文排版与 AI 术语做自然化后处理。
- **左图右译（逐页锁定同步）**：左侧原版 PDF 页图，右侧严格同页中文译文，绝不错位；图片点击支持应用内高清 Lightbox 放大镜。
- **护眼与专注排版 (`Aa`)**：暖纸白 / 羊皮纸 / 豆沙绿 / 深夜墨 4 套 AAA 护眼主题，无衬线/宋体切换、护眼行宽、**首句速览 (`S`)**、**数据标亮 (`D`)**、**4 维速读高亮**、**专注聚光灯 (`F`)**、原文内 `Fig./Table` 与术语缩写原地悬停预览、以及 `↩ 返回刚才阅读位置 (B)`。

### 3. AI 领域论文深度痛点解决方案（免 Key 自动提取 + 可选 LLM 增强）
- **实验体检卡（`体检 · 公式` → `实验体检`）**：自动从正文中提取**基础模型、GPU/集群硬件、并行与推理栈（Megatron/FSDP2/DeepSpeed/MoE/FlashAttention 等）、数值精度（BF16/FP8）、上下文长度、训练配方与成本、评测基准、GitHub/HuggingFace 链接**，以及 **6 项复现与严谨度体检**（含识别“录用后开源”画饼），点击标签直跳原文出处。
- **公式 · 算法 · 符号速查（`体检 · 公式` → `公式 · 算法`）**：自动索引核心公式（按 `Loss / 复杂度指标 / 核心公式` 分类）、算法伪代码及周围 `where ...` 符号定义，支持一键 **转 PyTorch 伪代码**（符号与张量 Shape 表 + 一句话直觉 + 5–12 行 PyTorch 等价代码）；正文划词选中公式时亦会自动触发。
- **多篇论文横向对比（`书架` → `⇄ 对比`）**：勾选 2–4 篇论文，自动生成 8 维度横向对比矩阵（共同评测基准自动绿色高亮），支持一键导出 Markdown 对比表与 AI 横向选型点评。
- **可选 AI 深度伴读**：右上角 `AI` 填入 DeepSeek / Kimi / OpenAI / Gemini 或本地 Ollama，即可解锁「AI 深度中文精读卡」「顶会审稿防忽悠体检」「全文伴读问答（带 `[§段落号]` 跳转）」「公式转 PyTorch」和「AI 学术精翻」。不填 Key 时，所有 AI 功能均提供「一键复制带全文上下文的提问包」。

---

## 快速开始（macOS）

```bash
git clone https://github.com/wuyi0126/paperbox.git
cd paperbox
./paperbox
```

- **双击启动**：也可直接双击仓库内的 `纸阅.app`（支持拖到 Dock 栏）。
- **常用命令**：
  - `./paperbox` 或 `./paperbox open`：后台启动并打开 `http://127.0.0.1:4830`
  - `./paperbox start` / `./paperbox stop` / `./paperbox status`：仅启停或查看状态
  - 自定义端口：`PAPERBOX_PORT=4831 ./paperbox`

## 目录结构

```text
paperbox/
├── server.py         # 本地 HTTP 服务与书架/文件夹/PDF API
├── paper_api.py      # arXiv + OpenAlex 聚合搜索、引用格式化、PDF 去断行
├── reader_engine.py  # arXiv HTML / macOS PDFKit 解析、图表抠图、3分钟速读、AI 实验体检与公式索引、多论文对比矩阵
├── ai_engine.py      # 公式保护免费双语翻译、SQLite 缓存、中文学术后处理、可选 LLM 伴读/审稿体检/选型对比
├── static/           # 零框架原生前端（index.html / styles.css / app.js）
├── tests/            # 单元测试与端到端联调测试
├── paperbox          # CLI 启动脚本
└── 纸阅.app          # macOS 双击启动器
```

## 运行测试

```bash
python3 -m unittest tests/test_paperbox.py -v
```

## 隐私与安全
- `library/` 目录（含个人 PDF、解析缓存、SQLite 译文库与可选 `ai_config.json` 密钥）均保存在本机，且已加入 `.gitignore`。
- 无任何统计上报或云端账号依赖。

## License
MIT
