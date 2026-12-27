"""纸阅 PaperBox — 零门槛免费双语翻译（保护公式）+ SQLite 缓存 + 可选 AI 学术伴读引擎"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

LLM_PRESETS = {
    "deepseek": {
        "label": "DeepSeek（中文学术性价比最高）",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "kimi": {
        "label": "Kimi / Moonshot（长文本伴读）",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-32k",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
    },
    "ollama": {
        "label": "本地 Ollama（完全免费离线）",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
    },
}

SHIELD_PATTERN = re.compile(
    r"(<math\b[\s\S]*?</math>|<code\b[\s\S]*?</code>|<cite\b[\s\S]*?</cite>|<a\b[^>]*class=\"[^\"]*ltx_ref[^\"]*\"[^>]*>[\s\S]*?</a>|\$\$[\s\S]+?\$\$|\$[^$\n]{1,120}\$)",
    re.IGNORECASE,
)


def shield_html(raw_html: str) -> tuple[str, list[str]]:
    """Replace MathML/code/cite/LaTeX spans with neutral placeholders before translation."""
    tokens: list[str] = []

    def _repl(m: re.Match) -> str:
        idx = len(tokens)
        tokens.append(m.group(0))
        return f" ⟦T{idx}⟧ "

    shielded = SHIELD_PATTERN.sub(_repl, raw_html)
    # Strip remaining inline HTML tags like <span>/<em>/<a> so MT receives crisp text
    plain = re.sub(r"<[^>]+>", " ", shielded)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain, tokens


def polish_chinese_text(text: str) -> str:
    """Fix Chinese punctuation spacing, broken URLs/citations, and glaring literal AI-term mistranslations."""
    if not text:
        return ""
    s = text.strip()
    # 1. Remove ugly spaces around full-width CJK punctuation
    s = re.sub(r"\s*([，。！？；：、）】》」』])", r"\1", s)
    s = re.sub(r"([，。！？；：、（【《「『])\s+", r"\1", s)
    # 2. Repair accidental full-width colons inside URLs or arXiv IDs
    s = re.sub(r"(https?)：", r"\1:", s, flags=re.I)
    s = re.sub(r"arXiv\s*：", "arXiv:", s, flags=re.I)
    # 3. Convert stray ASCII comma/semicolon directly adjacent to CJK characters into Chinese punctuation
    s = re.sub(r"([\u4e00-\u9fff]),\s*", r"\1，", s)
    s = re.sub(r"([\u4e00-\u9fff]);\s*", r"\1；", s)
    # 4. Tighten spaces inside citation brackets like [ 12 ] -> [12]
    s = re.sub(r"\[\s*(\d+(?:\s*[,–-]\s*\d+)*)\s*\]", r"[\1]", s)
    # 5. Clean up glaring literal machine-translation mistakes on canonical AI/ML terms
    term_fixes = [
        ("软极大函数", "Softmax"),
        ("软最大值函数", "Softmax"),
        ("软最大值", "Softmax"),
        ("变换器", "Transformer"),
        ("多头注意", "多头注意力"),
        ("注意机制", "注意力机制"),
        ("键值高速缓存", "KV Cache"),
        ("键值缓存", "KV Cache"),
        ("：一项调查", "：综述"),
        ("：一项研究调查", "：综述"),
        ("中途退出", "Dropout"),
        ("微调适配器", "LoRA 适配器"),
        ("词元", "Token"),
        ("令牌", "Token"),
        ("新颖的", "新的"),
    ]
    for bad, good in term_fixes:
        s = s.replace(bad, good)
    # 6. Normalize Figure/Table prefix spacing: "图 1 |" / "图1：" -> "图 1："
    s = re.sub(r"^(图|表)\s*([A-Z]?\d+)\s*[|：:]\s*", r"\1 \2：", s)
    # 7. Collapse any duplicate spaces
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip()


def unshield_html(translated_text: str, tokens: list[str]) -> str:
    """Restore preserved MathML/code/cite DOM spans back into polished Chinese HTML."""
    import html as html_mod

    safe = html_mod.escape(polish_chinese_text(translated_text))
    for idx, original in enumerate(tokens):
        pat = re.compile(rf"[\[⟦【\(]?\s*T\s*{idx}\s*[\]⟧】\)]?")
        if pat.search(safe):
            safe = pat.sub(lambda _m, orig=original: f" {orig} ", safe, count=1)
    return safe.strip()


def _edge_translate_batch(texts: list[str]) -> list[str]:
    url = "https://edge.microsoft.com/translate/translatetext?to=zh-Hans&isEnterpriseClient=false"
    payload = json.dumps(texts, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=16) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out = []
    for item in data:
        trs = item.get("translations") or []
        out.append(trs[0].get("text", "") if trs else "")
    if len(out) != len(texts):
        raise ValueError("Edge translate batch length mismatch")
    return out


def _google_translate_one(text: str) -> str:
    url = (
        "https://translate.googleapis.com/translate_a/single?"
        + urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": "zh-CN", "dt": "t", "q": text[:4500]})
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=14) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    segs = data[0] if isinstance(data, list) and data else []
    return "".join(seg[0] for seg in segs if isinstance(seg, list) and seg and seg[0])


def free_translate_batch(texts: list[str]) -> tuple[list[str], str]:
    if not texts:
        return [], "free"
    # Try fast batch Edge Translate first
    try:
        res = _edge_translate_batch(texts)
        if all(r.strip() for r in res):
            return res, "edge_free"
    except Exception:
        pass
    # Fallback to Google gtx
    out = []
    for t in texts:
        try:
            out.append(_google_translate_one(t))
        except Exception:
            out.append(t)
    return out, "google_free"


class AIEngine:
    def __init__(self, lib_dir: Path) -> None:
        self.lib_dir = lib_dir
        self.db_path = lib_dir / "cache.sqlite3"
        self.cfg_path = lib_dir / "config.json"
        self._lock = threading.Lock()
        self.lib_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT PRIMARY KEY,
                    engine TEXT,
                    translated_html TEXT,
                    created_at REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_briefs (
                    paper_id TEXT PRIMARY KEY,
                    model TEXT,
                    content TEXT,
                    created_at REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_audits (
                    paper_id TEXT PRIMARY KEY,
                    model TEXT,
                    content TEXT,
                    created_at REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_compares (
                    ids_hash TEXT PRIMARY KEY,
                    model TEXT,
                    content TEXT,
                    created_at REAL
                )
                """
            )
            conn.commit()

    def get_config(self) -> dict[str, Any]:
        default = {
            "provider": "deepseek",
            "base_url": LLM_PRESETS["deepseek"]["base_url"],
            "model": LLM_PRESETS["deepseek"]["model"],
            "api_key": "",
            "use_llm_translate": False,
        }
        if not self.cfg_path.exists():
            return default
        try:
            saved = json.loads(self.cfg_path.read_text(encoding="utf-8"))
            default.update(saved)
        except Exception:
            pass
        return default

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_config()
        for k in ("provider", "base_url", "model", "use_llm_translate"):
            if k in patch:
                cfg[k] = patch[k]
        if "api_key" in patch:
            key = str(patch["api_key"]).strip()
            # Keep existing key if frontend sent masked placeholder
            if key and not key.startswith("••••"):
                cfg["api_key"] = key
            elif key == "":
                cfg["api_key"] = ""
        tmp = self.cfg_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.cfg_path)
        return self.public_config()

    def public_config(self) -> dict[str, Any]:
        cfg = self.get_config()
        key = cfg.get("api_key") or ""
        return {
            "provider": cfg["provider"],
            "base_url": cfg["base_url"],
            "model": cfg["model"],
            "has_key": bool(key) or cfg.get("provider") == "ollama",
            "masked_key": (f"••••{key[-4:]}" if len(key) >= 4 else ("••••" if key else "")),
            "use_llm_translate": bool(cfg.get("use_llm_translate")),
            "presets": LLM_PRESETS,
        }

    def llm_ready(self) -> bool:
        cfg = self.get_config()
        return bool(cfg.get("api_key")) or cfg.get("provider") == "ollama"

    def chat_complete(self, messages: list[dict[str, str]], temperature: float = 0.2, max_tokens: int = 1800) -> str:
        cfg = self.get_config()
        if not self.llm_ready():
            raise RuntimeError("尚未配置 AI API Key（点击右上角「AI 设置」填入 DeepSeek / Kimi / OpenAI / Ollama 即可）")

        base = cfg["base_url"].rstrip("/")
        url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        payload = json.dumps(
            {
                "model": cfg["model"],
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            ensure_ascii=False,
        ).encode("utf-8")

        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        # Bypass system proxy for localhost Ollama
        if "127.0.0.1" in base or "localhost" in base:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            resp = opener.open(req, timeout=60)
        else:
            resp = urllib.request.urlopen(req, timeout=60)

        with resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("AI 未返回有效内容")
        return (choices[0].get("message") or {}).get("content") or ""

    def translate_blocks(self, items: list[dict[str, str]], prefer_llm: bool | None = None) -> dict[str, Any]:
        """Translate [{id, html}] into Chinese with formula shielding and SQLite caching."""
        cfg = self.get_config()
        use_llm = (bool(cfg.get("use_llm_translate")) if prefer_llm is None else bool(prefer_llm)) and self.llm_ready()
        engine_tag = f"llm:{cfg['model']}" if use_llm else "free"

        results: dict[str, str] = {}
        misses: list[tuple[str, str, str, list[str]]] = []  # (id, cache_key, plain, tokens)

        with self._lock, sqlite3.connect(self.db_path) as conn:
            for it in items:
                bid = it["id"]
                raw_html = it.get("html") or it.get("text") or ""
                plain, tokens = shield_html(raw_html)
                if not plain or len(plain) < 2:
                    results[bid] = raw_html
                    continue
                # Skip if already mostly Chinese
                cjk = len(re.findall(r"[\u4e00-\u9fff]", plain))
                if cjk > len(plain) * 0.45:
                    results[bid] = raw_html
                    continue

                ckey = hashlib.sha1(f"v2|{engine_tag}|{plain}".encode("utf-8")).hexdigest()
                row = conn.execute("SELECT translated_html FROM translations WHERE cache_key=?", (ckey,)).fetchone()
                if row:
                    results[bid] = row[0]
                else:
                    misses.append((bid, ckey, plain, tokens))

        used_engine = engine_tag
        if misses:
            plains = [m[2] for m in misses]
            if use_llm:
                try:
                    joined = "\n\n".join(f"<<<P{i}>>>\n{t}" for i, t in enumerate(plains))
                    sys_prompt = (
                        "你是顶级计算机与人工智能学术翻译专家。将用户提供的英文论文段落精准翻译为自然流畅的中文学术表达。\n"
                        "硬性规则：\n"
                        "1. 严禁修改、删除或翻译形如 ⟦T0⟧、⟦T1⟧ 的公式/引用占位符，原样保留它们的位置。\n"
                        "2. 保留常见专业缩写（如 Transformer、Token、Attention、MoE、LoRA、SOTA、VRAM）。\n"
                        "3. 严格按 <<<P0>>>、<<<P1>>> 分隔符逐段输出译文，不要加任何多余解释。"
                    )
                    out = self.chat_complete(
                        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": joined}],
                        temperature=0.1,
                        max_tokens=3000,
                    )
                    parts = re.split(r"<<<P(\d+)>>>", out)
                    parsed_map = {}
                    for i in range(1, len(parts) - 1, 2):
                        parsed_map[int(parts[i])] = parts[i + 1].strip()
                    translated_list = [parsed_map.get(i, plains[i]) for i in range(len(plains))]
                except Exception:
                    translated_list, used_engine = free_translate_batch(plains)
            else:
                translated_list, used_engine = free_translate_batch(plains)

            now = time.time()
            with self._lock, sqlite3.connect(self.db_path) as conn:
                for (bid, ckey, _plain, tokens), tr_text in zip(misses, translated_list):
                    tr_html = unshield_html(tr_text, tokens)
                    results[bid] = tr_html
                    conn.execute(
                        "INSERT OR REPLACE INTO translations(cache_key, engine, translated_html, created_at) VALUES (?, ?, ?, ?)",
                        (ckey, used_engine, tr_html, now),
                    )
                conn.commit()

        return {"translations": results, "engine": used_engine}

    def translate_text_quick(self, text: str) -> dict[str, Any]:
        """Instant single-text translation for selection popover or abstract."""
        res = self.translate_blocks([{"id": "q", "html": text}], prefer_llm=False)
        return {"translated": res["translations"].get("q", text), "engine": res["engine"]}

    def get_cached_brief(self, paper_id: str) -> dict[str, Any] | None:
        with self._lock, sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT model, content FROM ai_briefs WHERE paper_id=?", (paper_id,)).fetchone()
        if not row:
            return None
        return {"model": row[0], "content": row[1]}

    def generate_ai_brief(self, paper: dict[str, Any], doc: dict[str, Any], force: bool = False) -> dict[str, Any]:
        pid = paper["id"]
        if not force:
            cached = self.get_cached_brief(pid)
            if cached:
                return {"ok": True, "cached": True, **cached}

        # Build compact grounded paper context (up to ~18k chars)
        excerpt = self._build_context(paper, doc, max_chars=18000)
        prompt = (
            "请基于下面这篇论文的真实内容，用简洁清晰、工程师也能一眼看懂的中文生成一份「精读速览卡片」，严格按这 5 个标题输出（不要废话和套话，重点写具体方法和真实实验数字）：\n"
            "### 1. 一句话总结\n"
            "### 2. 要解决什么痛点\n"
            "### 3. 核心方法（越具体越好）\n"
            "### 4. 关键实验与数字结论\n"
            "### 5. 局限性与实用启发\n\n"
            f"{excerpt}"
        )
        content = self.chat_complete(
            [
                {"role": "system", "content": "你是一位严谨的资深科研助手，只根据论文原文作答，不编造不存在的数据。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=1600,
        )
        model = self.get_config()["model"]
        with self._lock, sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_briefs(paper_id, model, content, created_at) VALUES (?, ?, ?, ?)",
                (pid, model, content, time.time()),
            )
            conn.commit()
        return {"ok": True, "cached": False, "model": model, "content": content}

    def ask_paper(
        self,
        paper: dict[str, Any],
        doc: dict[str, Any],
        question: str,
        history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        context = self._build_context(paper, doc, max_chars=26000, query=question)
        sys_msg = (
            "你是这篇论文的专属中文伴读助手。严格基于下面提供的带段落编号 [§b1]、[§b2] 的论文原文回答问题。\n"
            "要求：\n"
            "1. 用清晰直白的中文作答，必要时给出公式含义或具体数字。\n"
            "2. 在关键论据后面用 [§b编号] 标注原文出处（例如 [§b14]），方便用户点击直接跳转原文。\n"
            "3. 如果原文没提到，直接说明“论文未提及”，不要臆测。\n\n"
            f"=== 论文内容 ===\n{context}"
        )
        msgs = [{"role": "system", "content": sys_msg}]
        for h in (history or [])[-6:]:
            if h.get("role") in ("user", "assistant") and h.get("content"):
                msgs.append({"role": h["role"], "content": h["content"][:1500]})
        msgs.append({"role": "user", "content": question})
        answer = self.chat_complete(msgs, temperature=0.2, max_tokens=1500)
        return {"ok": True, "answer": answer, "model": self.get_config()["model"]}

    def explain_selection(self, paper: dict[str, Any], selection: str, context: str = "", mode: str = "general") -> dict[str, Any]:
        if mode == "math_pytorch":
            prompt = (
                f"论文标题：{paper.get('title', '')}\n"
                f"周围上下文：{context[:900]}\n\n"
                f"请针对下面这条公式/算法给出 AI 工程师最实用的中文拆解：\n"
                f"1. **符号与张量形状表**（每个变量代表什么、典型 shape 是什么）\n"
                f"2. **一句话直觉**（为什么这样设计？）\n"
                f"3. **极简 PyTorch 等价伪代码**（5–12 行，带 shape 注释）\n\n"
                f"公式/算法：\n{selection[:1200]}"
            )
        else:
            prompt = (
                f"论文标题：{paper.get('title', '')}\n"
                f"上下文：{context[:800]}\n\n"
                f"请用通俗易懂的中文解释用户选中的这段内容（如果是公式，请逐个符号拆解含义和直觉；如果是术语或方法，请举个直白例子说明）：\n"
                f"「{selection[:1200]}」"
            )
        answer = self.chat_complete(
            [{"role": "system", "content": "你是精通 PyTorch 与大模型系统的论文精读导师，擅长把晦涩数学公式讲成大白话和可执行代码。"}, {"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1100,
        )
        return {"ok": True, "explanation": answer, "model": self.get_config()["model"]}

    def generate_ai_audit(self, paper: dict[str, Any], doc: dict[str, Any], force: bool = False) -> dict[str, Any]:
        pid = paper["id"]
        if not force:
            with self._lock, sqlite3.connect(self.db_path) as conn:
                row = conn.execute("SELECT model, content FROM ai_audits WHERE paper_id=?", (pid,)).fetchone()
            if row:
                return {"ok": True, "cached": True, "model": row[0], "content": row[1]}

        spec_json = json.dumps(doc.get("ai_spec") or {}, ensure_ascii=False)[:3500]
        excerpt = self._build_context(paper, doc, max_chars=16000)
        prompt = (
            "你是一位极其严谨的 NeurIPS / ICML / OSDI 顶会审稿人。请基于下面自动提取的实验配置和论文原文，给出犀利、客观的中文「防灌水与复现体检报告」，严格按以下 4 点输出（不要夸大、不要客套）：\n"
            "### 1. 真正的增量创新（True Delta）\n"
            "剥离堆算力/调参/工程包装后，这篇论文相对于前人最核心的 1–2 个实质性改动是什么？\n"
            "### 2. 基线公平性与防忽悠核查\n"
            "对比基线是否够强够新？算力/Token 预算/模型规模是否同口径？有无潜在 cherry-pick 或缺失的消融？\n"
            "### 3. 硬件与场景适用边界\n"
            "这套方法在什么硬件（如单机 8×H100 vs 多机 vs A100）和负载（Dense vs MoE / 长短上下文）下有效，什么情况下会失效或收益骤降？\n"
            "### 4. 复现落地难度评估\n"
            "给出复现成本、关键隐藏超参和最容易踩的坑。\n\n"
            f"=== 自动提取的实验配置 ===\n{spec_json}\n\n"
            f"=== 论文原文节选 ===\n{excerpt}"
        )
        content = self.chat_complete(
            [{"role": "system", "content": "你是苛刻但公正的 AI 顶会审稿专家，只基于原文证据给出结论。"}, {"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1600,
        )
        model = self.get_config()["model"]
        with self._lock, sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_audits(paper_id, model, content, created_at) VALUES (?, ?, ?, ?)",
                (pid, model, content, time.time()),
            )
            conn.commit()
        return {"ok": True, "cached": False, "model": model, "content": content}

    def compare_papers(self, matrix: dict[str, Any], force: bool = False) -> dict[str, Any]:
        ids_key = "|".join(sorted(p["id"] for p in matrix.get("papers", [])))
        ids_hash = hashlib.sha1(ids_key.encode("utf-8")).hexdigest()[:16]
        if not force:
            with self._lock, sqlite3.connect(self.db_path) as conn:
                row = conn.execute("SELECT model, content FROM ai_compares WHERE ids_hash=?", (ids_hash,)).fetchone()
            if row:
                return {"ok": True, "cached": True, "model": row[0], "content": row[1]}

        md_table = matrix.get("markdown") or ""
        prompt = (
            "请基于下面这几篇 AI 论文的横向对比表，给出直白、可直接辅助技术选型的中文横向点评：\n"
            "### 1. 技术路线与本质差异\n"
            "### 2. 不同算力/场景下该选哪一篇？（选型决策建议）\n"
            "### 3. 横向对比防坑提醒（硬件/基准/预算口径差异）\n\n"
            f"{md_table[:10000]}"
        )
        content = self.chat_complete(
            [{"role": "system", "content": "你是资深 AI 架构师，擅长多篇论文横向技术选型与权衡分析。"}, {"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1400,
        )
        model = self.get_config()["model"]
        with self._lock, sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_compares(ids_hash, model, content, created_at) VALUES (?, ?, ?, ?)",
                (ids_hash, model, content, time.time()),
            )
            conn.commit()
        return {"ok": True, "cached": False, "model": model, "content": content}

    def _build_context(self, paper: dict[str, Any], doc: dict[str, Any], max_chars: int = 24000, query: str = "") -> str:
        header = f"标题：{paper.get('title', '')}\n年份：{paper.get('year', '')}\n摘要：{paper.get('abstract', '')}\n\n"
        blocks = doc.get("blocks") or []
        all_lines = [f"[§{b['id']}] {b['text']}" for b in blocks if b.get("text")]
        full_joined = "\n".join(all_lines)
        if len(full_joined) <= max_chars:
            return header + full_joined

        # Lightweight keyword scoring for very long papers (keep first 12 blocks + top matching blocks + last 6)
        q_terms = set(re.findall(r"[a-zA-Z0-9\u4e00-\u9fff]{2,}", query.lower()))
        scored = []
        for idx, b in enumerate(blocks):
            txt = b.get("text") or ""
            if not txt:
                continue
            low = txt.lower()
            score = sum(1 for t in q_terms if t in low)
            if idx < 12 or idx >= len(blocks) - 6:
                score += 3
            if b.get("skim_tag"):
                score += 1
            scored.append((score, idx, f"[§{b['id']}] {txt}"))
        scored.sort(key=lambda x: (-x[0], x[1]))
        chosen = []
        total = len(header)
        for _sc, idx, line in scored:
            if total + len(line) > max_chars:
                continue
            chosen.append((idx, line))
            total += len(line) + 1
        chosen.sort(key=lambda x: x[0])
        return header + "\n".join(line for _, line in chosen)
