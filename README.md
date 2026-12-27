# 纸阅 PaperBox — AI 论文双语精读 · 3 分钟速读 · 实验体检工作台

**中文** · [English README](README_EN.md)

[![CI](https://github.com/wuyi0126/paperbox/actions/workflows/ci.yml/badge.svg)](https://github.com/wuyi0126/paperbox/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

专为科研人员与 AI 工程师打造的本地论文阅读与研究工作台：**macOS 零第三方依赖**（纯 Python 3 标准库 + 原生 `PDFKit`/`Quartz`），**Linux / Windows 可选 `PyMuPDF` 跨平台运行**；免 API Key 即可使用 90% 核心能力，所有 PDF、译文缓存与可选密钥仅保存在本机。

![纸阅 PaperBox 主界面与 AI 实验体检](docs/assets/paperbox-hero.png)

---

## 与现有工具的定位差异

| 核心能力 | 纸阅 PaperBox | Zotero | PDFMathTranslate | Semantic Reader |
| :--- | :---: | :---: | :---: | :---: |
| **免 Key 双语精读 + 公式/数学符号盾** | ✅ (HTML + PDF) | 需装插件 | ✅ | ❌ |
| **3 分钟速读（Keshav 5C）+ 语音朗读** | ✅ | ❌ | ❌ | 部分 |
| **AI 实验配置提取 + 6 项复现/空仓库预警** | ✅ | ❌ | ❌ | ❌ |
| **公式索引 + 一键转 PyTorch 伪代码** | ✅ | ❌ | ❌ | ❌ |
| **2–4 篇横向对比矩阵 + 跨论文问答** | ✅ | ❌ | ❌ | ❌ |
| **全书架 FTS5 全文瞬搜 + Obsidian 深链同步** | ✅ | 需装插件 | ❌ | ❌ |
| **零依赖本地即开（无需 Docker / Node）** | ✅ | 客户端 | 需装依赖 | 纯云端 |

---

## 核心特性

### 1. 每日 AI 雷达 · 聚合搜索 · 书架生态（免 Key）
- **每日 AI 论文雷达**：默认首页接入 **HuggingFace Daily Papers**（按高赞排序，支持今日/昨日切换），点开直接 3 分钟速读；同时聚合 **arXiv + OpenAlex** 搜索，所有 arXiv 论文附带 **`alphaXiv 社区讨论 ↗`**。
- **书架文件夹 + 批量导入**：自由新建/重命名/删除分类文件夹；支持单/多 PDF 导入、**整个文件夹拖拽导入**、以及 **Zotero / Google Scholar `.bib` 文件批量导入**；线上论文一键下载到本地。
- **全书架 SQLite FTS5 全文瞬搜**：在书架搜索框直接检索所有已读论文的英文正文、中文译文、AI 实验配置与笔记，点击命中片段**直跳目标论文的精确段落**。

### 2. 符合人类阅读习惯的多模式双语精读（免 Key）
- **3 分钟极速快读 (`T`)**：一键生成 5C 纸面体检、AI 实验配置条、中文摘要、核心贡献、量化提升数字、图表走廊、结论 vs 局限对照、5C 裁决卡，并支持 **`🔊 朗读要点`**（免 Key 浏览器原生语音）。
- **静默双语 / 双语对照 / 左图右译（逐页锁定同步）**：
  - 优先解析 arXiv 原生公式 HTML；本地 PDF 采用 **XY-Cut 双栏阅读顺序重排**、精准抠图去框字噪声、跨页断句拼接、作者小字降噪与参考文献折叠。
  - **防投毒译文缓存 + 本地 PDF 数学盾**：保护 `<math>` 及纯文本公式（如 `O(N log N)`、`L_CE`、`θ_t`），限流失败绝不污染缓存且支持单段重试。
  - **所见即所引**：arXiv HTML 与本地 PDF 均支持正文 `[12]`、`Fig./Table` 与术语缩写原地悬停预览，并可一键检索打开被引论文。
  - **护眼排版 (`Aa`)**：4 套 AAA 护眼主题、宋体/无衬线、首句速览 (`S`)、数据标亮 (`D`)、4 维高亮、聚光灯 (`F`) 与 `↩ 返回刚才阅读位置 (B)`。

### 3. AI 领域深度痛点解决方案（免 Key 提取 + 可选 LLM 增强）
- **实验体检 + GitHub 空仓库预警（`体检 · 公式` → `实验体检`）**：自动提取基础模型、GPU/集群、并行与推理栈、精度、训练配方、成本、评测基准与 6 项复现体检，并实时检测 GitHub Star 与 **⚠ 疑似空仓库/仅 README**。
- **公式 · 算法 · 符号速查（`体检 · 公式` → `公式 · 算法`）**：按 `Loss / 复杂度指标 / 核心公式` 自动分类并附带前后文符号定义，一键 **转 PyTorch 伪代码**（符号/张量 Shape 表 + 5–12 行 PyTorch 等价代码）。
- **引文脉络（`体检 · 公式` → `引文脉络`）**：基于 OpenAlex 自动展示 **前置必读**、**高引后续** 与 **最新跟进进展**，一键直达精读。
- **多论文横向对比 & 跨论文问答（`书架` → `⇄ 对比`）**：勾选 2–4 篇论文生成 8 维度对比表（共同基准绿色高亮），支持导出 `.md` 与**本地 NotebookLM 式跨论文联合问答**（`AI 伴读` 也可切换 `本篇 / 全书架` 范围）。
- **Obsidian Vault 双向深链同步**：设置本地 Obsidian 目录后一键同步带 YAML 属性头的笔记，每条摘录附带 `http://127.0.0.1:4830/#paper=...&block=...` 深链，从 Obsidian 点一下直接跳回纸阅原文高亮处。

---

## 快速开始

### macOS（零依赖开箱即用）
```bash
git clone https://github.com/wuyi0126/paperbox.git
cd paperbox
./paperbox
```
- **双击启动**：直接双击仓库内的 `纸阅.app`（支持拖进 Dock 栏）。
- **常用命令**：`./paperbox` 打开 · `./paperbox stop` 停止 · `PAPERBOX_PORT=4831 ./paperbox` 自定义端口。

### Linux / Windows（Python + 可选 PyMuPDF）
```bash
git clone https://github.com/wuyi0126/paperbox.git
cd paperbox
pip install ".[pdf]"   # 若仅阅读 arXiv HTML，pip install -e . 即可零依赖运行
paperbox --open
```

## 运行测试

```bash
# 默认离线稳定单测与 HTTP 集成测试（CI 同款）
python3 -m unittest tests/test_paperbox.py -v

# 包含线上 arXiv HTML 与免费翻译联调
PAPERBOX_LIVE_TESTS=1 python3 -m unittest tests/test_paperbox.py -v
```

## 隐私与安全
`library/` 目录（个人 PDF、解析缓存、SQLite FTS5/译文库与可选 `config.json` 密钥）均保存在本机，且已加入 `.gitignore`，无任何云端上报。

## License
MIT
