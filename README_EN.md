# PaperBox (纸阅) — Local-First AI Paper Reading & Research Workbench

[中文 README](README.md) · **English**

[![CI](https://github.com/wuyi0126/paperbox/actions/workflows/ci.yml/badge.svg)](https://github.com/wuyi0126/paperbox/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **Zero external dependencies on macOS · Zero API key required out-of-the-box · Local-first privacy · Cross-platform ready (Linux / Windows via optional PyMuPDF)**

![PaperBox Main Reading & AI Spec Workbench](docs/assets/paperbox-hero.png)

## Why PaperBox?

Reading AI/ML papers daily means bouncing between arXiv, PDF viewers, machine translators that destroy formulas, GitHub repos that turn out to be README-only placeholders, and separate note apps. **PaperBox** brings the entire research loop into one calm, uncluttered local workbench:

| Capability | PaperBox | Zotero | PDFMathTranslate | Semantic Reader |
| :--- | :---: | :---: | :---: | :---: |
| **Zero-Key Bilingual Reading + Formula Shield** | ✅ (HTML + PDF) | Plugin | ✅ | ❌ |
| **3-Min Keshav Pass-1 Triage + Audio Narration** | ✅ | ❌ | ❌ | Partial |
| **AI Spec Sheet & 6-Point Repro / Empty-Repo Audit** | ✅ | ❌ | ❌ | ❌ |
| **Equation Index + 1-Click PyTorch Pseudocode** | ✅ | ❌ | ❌ | ❌ |
| **2–4 Paper Comparison Matrix + Cross-Paper Q&A** | ✅ | ❌ | ❌ | ❌ |
| **Full-Library SQLite FTS5 Search + Obsidian Sync** | ✅ | Plugin | ❌ | ❌ |
| **Zero-Dep macOS Launch (No Docker / Node)** | ✅ | Desktop App | Python deps | Cloud only |

## Core Features

1. **Daily AI Radar & Unified Search (Zero Key)**
   - Built-in **HuggingFace Daily Papers** radar right on the home screen (sorted by upvotes, Today/Yesterday toggle) + unified **arXiv & OpenAlex** search.
   - One-click link to **alphaXiv** community discussions for every arXiv paper.
2. **Human-Ergonomic Bilingual Reading (Zero Key)**
   - **3-Minute Speed Triage (`T`)**: 5C vitals, extracted AI spec strip, Chinese abstract, contributions, quantitative deltas, figure gallery, Conclusion vs Limitations, 5C verdict, and native **🔊 Audio Narration**.
   - **Quiet Bilingual / Side-by-Side / Page-Locked Split View (`左图右译`)**: Native arXiv HTML MathML + macOS `PDFKit` (or cross-platform `PyMuPDF`) with **XY-Cut two-column sorting**, tight figure/table cropping, plain-text math shielding (`O(N log N)`, `L_CE`, `θ_t`), poison-free SQLite translation cache, inline `[12]` citation popovers, and 4 AAA eye-care themes.
3. **AI Research Intelligence (`体检 · 公式`)**
   - **Experiment & Repro Audit**: Auto-extracts base models, GPUs/clusters, parallelism stack, precision, training recipe, compute cost, benchmarks, and 6-point reproducibility checks — plus live **GitHub Stars & empty/README-only repo warnings**.
   - **Math & Algorithm Inspector**: Indexes Loss / Metric / Core equations with local `where ...` definitions and converts equations to **Symbol/Shape tables + PyTorch pseudocode**.
   - **Citation Lineage**: Powered by OpenAlex to surface **Prior Must-Reads**, **Top Subsequent Works**, and **Latest Follow-Ups**.
4. **Full-Library Research Loop**
   - **SQLite FTS5 Full-Library Search**: Search English body, Chinese translations, AI specs, and notes across your entire bookshelf and jump straight to `[§block]`.
   - **2–4 Paper Compare Matrix & Cross-Paper Q&A**: Side-by-side 8-dimension table (shared benchmarks highlighted in green) + local NotebookLM-style cross-paper Q&A.
   - **Zotero `.bib` Import & Obsidian Vault Deep-Link Sync**: Import `.bib` collections and sync Markdown notes (YAML frontmatter + `http://127.0.0.1:4830/#paper=...&block=...` jump-back links) directly to your Obsidian Vault.

## Quick Start

### macOS (Zero Dependencies)
```bash
git clone https://github.com/wuyi0126/paperbox.git
cd paperbox
./paperbox
```
Or double-click `纸阅.app` (can be pinned to your Dock).

### Linux / Windows (via Python + optional PyMuPDF for local PDFs)
```bash
git clone https://github.com/wuyi0126/paperbox.git
cd paperbox
pip install ".[pdf]"   # or: pip install -e . (for arXiv HTML without PyMuPDF)
paperbox --open
```

## Running Tests
```bash
# Fast hermetic offline tests (CI default)
python3 -m unittest tests/test_paperbox.py -v

# Include live arXiv HTML & translation smoke test
PAPERBOX_LIVE_TESTS=1 python3 -m unittest tests/test_paperbox.py -v
```

## Privacy
All PDFs, parsed docs, SQLite FTS5/translation caches, and optional API keys stay strictly inside local `library/` (ignored by `.gitignore`).

## License
MIT
