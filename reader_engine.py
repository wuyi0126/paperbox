"""纸阅 PaperBox — 论文全文结构化解析引擎（arXiv HTML / ar5iv 优先 + macOS 原生 PDFKit 回退 + 速读标注）"""
from __future__ import annotations

import html as html_mod
import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_RENDER_LOCK = threading.Lock()


def _use_pymupdf() -> bool:
    """Use optional PyMuPDF (fitz) on Linux/Windows or when explicitly requested; macOS defaults to zero-dep PDFKit."""
    pref = (os.environ.get("PAPERBOX_PDF_BACKEND") or "").lower()
    if pref == "pdfkit" and sys.platform == "darwin":
        return False
    if pref == "pymupdf" or sys.platform != "darwin":
        try:
            import fitz  # type: ignore  # noqa: F401
            return True
        except Exception:
            return False
    return False

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

SKIM_GOAL_RE = re.compile(
    r"\b(we propose|we introduce|we present|our method|our approach|in this paper|to address this|our main contribution|key idea|we design|we formulate)\b",
    re.IGNORECASE,
)
SKIM_RESULT_RE = re.compile(
    r"\b(outperforms?|achieves?|improves? by|speedup|state-of-the-art|sota|beats?|reduces? .* by|up to \d+(?:\.\d+)?[%x]|accuracy of \d+|\+\d+(?:\.\d+)?%)\b",
    re.IGNORECASE,
)
SKIM_LIMIT_RE = re.compile(
    r"\b(limitation|drawback|caveat|fails? to|does not|cannot|assume[sd]?|trade-?off|overhead|future work|remains? (?:challenging|limited)|sensitive to)\b",
    re.IGNORECASE,
)
SKIM_PROBLEM_RE = re.compile(
    r"\b(however|unlike|whereas|in contrast|despite|suffer(?:s|ing)? from|bottleneck|challenging|existing (?:methods|models|works) (?:fail|struggle|require)|remains? open|gap)\b",
    re.IGNORECASE,
)
SKIM_NUM_ANCHOR_RE = re.compile(
    r"(?:(?:\+|−|-)?\d+(?:\.\d+)?\s*(?:%|pp|pts|×|x\b|ms|GB|GiB|MB|TFLOPs|TOPS|B\b|M\b|K\b))",
    re.IGNORECASE,
)
BENCHMARK_RE = re.compile(
    r"\b(MMLU(?:-Pro)?|GSM8K|MATH(?:-500)?|AIME(?:\s*202[456])?|HumanEval\+?|\bMBPP\+?|SWE-bench(?:\s*Verified)?|LiveCodeBench|GPQA(?:\s*Diamond)?|HellaSwag|ARC(?:-[CE])?|TruthfulQA|MT-Bench|Arena-Hard|AlpacaEval|LongBench|RULER|ImageNet|COCO|GLUE|SuperGLUE|SQuAD|WMT(?:\s*\d{2,4})?|WikiText(?:-103|-2)?|FineWeb(?:-Edu)?|SlimPajama|RedPajama|CIFAR-100?|KITTI|nuScenes|Penn Treebank|C4)\b"
)
CODE_URL_RE = re.compile(r"https?://(?:github\.com|gitlab\.com|huggingface\.co)/[A-Za-z0-9_.\-/]{3,90}", re.IGNORECASE)
PROJECT_URL_RE = re.compile(r"https?://[A-Za-z0-9_.\-]+\.github\.io(?:/[A-Za-z0-9_.\-/]*)?", re.IGNORECASE)

AI_MODEL_RE = re.compile(
    r"\b(?:Llama[- ]?\d(?:\.\d)?|Qwen\s*\d(?:\.\d)?(?:-\w+)?|DeepSeek[- ]?(?:V\d(?:\.\d)?|R\d|Math|Coder)|"
    r"Mistral|Mixtral|Gemma[- ]?\d(?:-\d+B(?:-[A-Z0-9]+)?)?|Phi[- ]?\d(?:\.\d)?|GPT-4\w*|Claude[- ]?[\d.\w]+|"
    r"Gemini[- ]?[\d.\w]+|OLMo[- ]?\d?|Yi[- ]?\d?|InternLM\d?|ViT-[SBLH]/\d+|BERT|T5|ResNet[- ]?\d+)"
    r"(?:[- ]?\d+(?:\.\d+)?[BM](?:[- ]?(?:Instruct|Base|Chat|MoE|A\d+B))?)?\b"
)
AI_HARDWARE_RE = re.compile(
    r"\b(?:\d{1,5}\s*(?:×|x|\*|\s)\s*)?(?:NVIDIA\s+)?(?:GB200|B200|B100|H200|H100|H800|A100|A800|H20|L40S|RTX\s*(?:3090|4090|5090)|V100|P100|T4|MI300X|MI250X|Ascend\s*910[BC]?|TPU\s*v[2-6][ep]?|S5000)"
    r"(?:[\s-]*(?:SXM\d?|PCIe|NVL|40GB|80GB|141GB|GPUs?))?\b",
    re.IGNORECASE,
)
AI_INTERCONNECT_RE = re.compile(r"\b(?:\d+\s*Nodes?|multi-?node|NVLink|NVSwitch|InfiniBand|RoCEv?2|NCCL)\b", re.IGNORECASE)
AI_STACK_RE = re.compile(
    r"\b(FSDP2?|DeepSpeed|Megatron(?:-LM|-Core)?|ZeRO-(?:[123]|Offload|Infinity)|FlashAttention(?:-[23])?|Liger|Triton|torch\.compile|vLLM|SGLang|Transformer Engine|Ring Attention|Sequence Parallel(?:ism)?|Context Parallel(?:ism)?|Expert Parallel(?:ism)?|Tensor Parallel(?:ism)?|Pipeline Parallel(?:ism)?|MoE|LoRA|QLoRA|GRPO|DPO|PPO|RLHF|SFT)\b",
    re.IGNORECASE,
)
AI_PRECISION_RE = re.compile(r"\b(FP32|TF32|FP16|BF16|bfloat16|FP8|E4M3|E5M2|FP4|MXFP4|INT8|INT4|W4A16|W8A8)\b")
AI_CTX_RE = re.compile(
    r"(?:(?:context\s*(?:length|window)|seq(?:uence)?\s*length|max[_ ]seq[_ ]len)[^.;\n]{0,24}?(\d+(?:\.\d+)?\s*[KM]|\d{4,7})|\b((?:2|4|8|16|32|64|128|256|512)K|1M)\s*(?:context|tokens?|seq(?:uence)?)\b)",
    re.IGNORECASE,
)
AI_OPT_RE = re.compile(r"\b(AdamW|Adam|Muon|SGD|Adafactor|Lion|Shampoo|SOAP|RMSProp)\b")
AI_LR_RE = re.compile(r"(?:learning\s*rate|lr)\s*(?:of|=|:|is)?\s*([0-9.]+(?:\s*[×x]\s*10\^?[-−]\d+|e[-−]\d+))", re.IGNORECASE)
AI_BS_RE = re.compile(r"(?:global\s+|effective\s+|mini-?|micro-?)?batch\s*size\s*(?:of|=|:|is)?\s*(\d[\d,\.]*\s*(?:[KM]\s*tokens?)?)", re.IGNORECASE)
AI_COST_RE = re.compile(
    r"\b(\d[\d,\.]*\s*(?:[KMBT]\s*)?(?:GPU[- ]?hours?|H100[- ]?hours?|H800[- ]?hours?|A100[- ]?hours?|TPU[- ]?hours?|PF-?days?|tokens?\s+(?:trained|budget))|"
    r"\d+(?:\.\d+)?\s*(?:days?|hours?)\s+on\s+\d+\s*(?:GPUs?|H100s?|H800s?|A100s?)|\$\d[\d,\.]*[KMB]?)\b",
    re.IGNORECASE,
)
AI_RIGOR_RE = re.compile(
    r"(?:±|\+/-|\bstd\.?\s*dev|\bstandard\s+deviation|\b\d+\s+(?:random\s+)?seeds?|\baveraged\s+over\s+\d+|\bconfidence\s+interval|\bp\s*<\s*0\.0\d|\bback-to-back\b|\boffline\s+(?:audit|re-verification))",
    re.IGNORECASE,
)
AI_VAPORWARE_RE = re.compile(
    r"\b(?:code|weights|models?|checkpoints?)\s+will\s+be\s+(?:released|made\s+available|open-?sourced)|upon\s+acceptance\b",
    re.IGNORECASE,
)


def extract_ai_spec_sheet(paper: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """Zero-Key AI Experimental Setup, Training Recipe & Reproducibility Audit Sheet."""
    blocks = doc.get("blocks") or []
    # Exclude references so cited papers don't pollute this paper's actual setup!
    body_blocks = [b for b in blocks if b.get("type") in ("paragraph", "figure", "meta", "heading") and b.get("text")]
    # Prioritize experiments / method / abstract / intro / appendix over related work
    role_weight = {"experiments": 3, "method": 2, "abstract": 2, "intro": 1, "appendix": 2, "conclusion": 1, "related": 0}
    ordered = sorted(body_blocks, key=lambda b: -role_weight.get(b.get("sec_role", "method"), 1))

    def collect(rx: re.Pattern, cap: int = 6, group_idx: int | None = None, skip_related: bool = True) -> list[dict[str, str]]:
        seen: set[str] = set()
        out: list[dict[str, str]] = []
        for b in ordered:
            if skip_related and b.get("sec_role") == "related":
                continue
            for m in rx.finditer(b["text"]):
                if group_idx is not None:
                    val = m.group(group_idx)
                elif m.lastindex:
                    val = next((g for g in m.groups() if g), m.group(0))
                else:
                    val = m.group(0)
                val = _clean_ws(val).rstrip(".,;:")
                if not val or len(val) < 2:
                    continue
                key = val.lower()
                if key not in seen:
                    seen.add(key)
                    out.append({"val": val, "block_id": b["id"]})
                    if len(out) >= cap:
                        return out
        return out

    base_models = collect(AI_MODEL_RE, cap=6, group_idx=0)
    hardware = collect(AI_HARDWARE_RE, cap=5, group_idx=0) + collect(AI_INTERCONNECT_RE, cap=3, group_idx=0)
    # Deduplicate hardware
    hw_seen: set[str] = set()
    hw_dedup = []
    for h in hardware:
        k = h["val"].lower()
        if k not in hw_seen:
            hw_seen.add(k)
            hw_dedup.append(h)
    hardware = hw_dedup[:6]

    stack = collect(AI_STACK_RE, cap=7, group_idx=0)
    precision = collect(AI_PRECISION_RE, cap=5, group_idx=0)
    ctx_len = collect(AI_CTX_RE, cap=3)
    optimizers = collect(AI_OPT_RE, cap=3, group_idx=1)
    lrs = collect(AI_LR_RE, cap=3, group_idx=1)
    batches = collect(AI_BS_RE, cap=3, group_idx=1)
    compute_cost = collect(AI_COST_RE, cap=4, group_idx=0)
    benchmarks = collect(BENCHMARK_RE, cap=10, group_idx=0)

    # Collect open-source artifact URLs across all non-reference blocks
    gh_urls: list[str] = []
    hf_urls: list[str] = []
    proj_urls: list[str] = []
    code_block_id = ""
    has_vaporware = False
    for b in body_blocks:
        t = b["text"]
        for u in CODE_URL_RE.findall(t):
            u_clean = u.rstrip(".,;:)")
            if "huggingface.co" in u_clean.lower():
                if u_clean not in hf_urls:
                    hf_urls.append(u_clean)
            else:
                if u_clean not in gh_urls:
                    gh_urls.append(u_clean)
            if not code_block_id:
                code_block_id = b["id"]
        for pu in PROJECT_URL_RE.findall(t):
            pu_clean = pu.rstrip(".,;:)")
            if pu_clean not in proj_urls:
                proj_urls.append(pu_clean)
        if AI_VAPORWARE_RE.search(t):
            has_vaporware = True

    if gh_urls and hf_urls:
        art_status = "open_code_and_weights"
    elif gh_urls or hf_urls:
        art_status = "open_code"
    elif has_vaporware:
        art_status = "promised"
    else:
        art_status = "none"

    # 6-Point Reproducibility & Rigor Audit
    ablation_blk = next((b["id"] for b in body_blocks if re.search(r"\bablation\b", b["text"], re.I)), "")
    rigor_blk = next((b["id"] for b in body_blocks if AI_RIGOR_RE.search(b["text"])), "")
    triage = doc.get("triage") or {}
    lim_items = triage.get("limitations") or []
    lim_blk = lim_items[0]["block_id"] if lim_items else ""

    recipe_parts = []
    if optimizers:
        recipe_parts.append(optimizers[0]["val"])
    if lrs:
        recipe_parts.append(f"lr {lrs[0]['val']}")
    if batches:
        recipe_parts.append(f"bs {batches[0]['val']}")

    checks = [
        {
            "key": "code",
            "label": "开源代码/权重",
            "state": "ok" if art_status in ("open_code_and_weights", "open_code") else ("warn" if art_status == "promised" else "miss"),
            "detail": "GitHub + HF" if art_status == "open_code_and_weights" else ("已公开链接" if art_status == "open_code" else ("仅承诺录用后开源" if art_status == "promised" else "未发现链接")),
            "block_id": code_block_id,
        },
        {
            "key": "hardware",
            "label": "硬件披露",
            "state": "ok" if hardware else "miss",
            "detail": " · ".join(x["val"] for x in hardware[:2]) if hardware else "未明确 GPU 型号",
            "block_id": hardware[0]["block_id"] if hardware else "",
        },
        {
            "key": "hyperparams",
            "label": "训练配方/超参",
            "state": "ok" if (len(recipe_parts) >= 2 or (recipe_parts and precision)) else ("warn" if (recipe_parts or precision) else "miss"),
            "detail": " · ".join(recipe_parts[:3]) if recipe_parts else (" · ".join(x["val"] for x in precision[:2]) if precision else "正文未详列"),
            "block_id": (optimizers or lrs or batches or precision)[0]["block_id"] if (optimizers or lrs or batches or precision) else "",
        },
        {
            "key": "ablation",
            "label": "消融实验",
            "state": "ok" if ablation_blk else "miss",
            "detail": "包含 Ablation 分析" if ablation_blk else "未见消融实验",
            "block_id": ablation_blk,
        },
        {
            "key": "rigor",
            "label": "统计严谨度",
            "state": "ok" if rigor_blk else "warn",
            "detail": "含多次/方差/基线复核" if rigor_blk else "未见显式方差或多种子",
            "block_id": rigor_blk,
        },
        {
            "key": "limitations",
            "label": "局限与边界",
            "state": "ok" if lim_blk else "warn",
            "detail": "主动披露局限/失败模式" if lim_blk else "未单列局限性",
            "block_id": lim_blk,
        },
    ]
    passed = sum(1 for c in checks if c["state"] == "ok")

    return {
        "base_models": base_models,
        "hardware": hardware,
        "parallelism_stack": stack,
        "precision": precision,
        "context_length": ctx_len,
        "training_recipe": {"optimizers": optimizers, "lr": lrs, "batch_size": batches},
        "compute_cost": compute_cost,
        "benchmarks": benchmarks,
        "artifacts": {
            "github": gh_urls[:3],
            "huggingface": hf_urls[:3],
            "project": proj_urls[:2],
            "status": art_status,
        },
        "repro_audit": {"passed": passed, "total": len(checks), "checks": checks},
    }


def extract_math_and_algorithms(doc: dict[str, Any]) -> dict[str, Any]:
    """Zero-Key Equation, Loss Function, Algorithm & Local Symbol-Definition Inspector."""
    blocks = doc.get("blocks") or []
    sections = {s["id"]: s["title"] for s in (doc.get("sections") or [])}

    where_rx = re.compile(r"\b(?:where|here|denotes?|represents?|is defined as|stands for|controls?)\b", re.IGNORECASE)
    loss_rx = re.compile(r"\b(loss|objective|minimize|maximize|KL|reward|advantage|entropy|cross-entropy|L_|J\()\b", re.IGNORECASE)
    metric_rx = re.compile(r"\b(MFU|FLOP|complexity|O\(|latency|memory|throughput|bound|error|perplexity|speedup)\b", re.IGNORECASE)
    alg_rx = re.compile(r"^(?:Algorithm|Procedure)\s*(\d+)\s*(?:[:.|—–-]|\s+\S)", re.IGNORECASE)
    pdf_eq_rx = re.compile(r"(?:[=≈≤≥∑∏∇∈]|softmax|arg\s*max|arg\s*min).*?\((\d{1,2})\)\s*$")
    sym_def_rx = re.compile(
        r"\bwhere\s+([A-Za-zα-ωΑ-Ω][A-Za-z0-9_{}\\]*)\s+(?:is|denotes?|represents?)\s+(?:the\s+)?([^,.;\n]{4,65})",
        re.IGNORECASE,
    )

    equations: list[dict[str, Any]] = []
    algorithms: list[dict[str, Any]] = []
    symbols: list[dict[str, str]] = []
    seen_syms: set[str] = set()

    def harvest_where_ctx(idx: int) -> list[str]:
        ctx = []
        for off in (1, 2, -1):
            j = idx + off
            if 0 <= j < len(blocks) and blocks[j].get("type") == "paragraph":
                for s in split_academic_sentences(blocks[j].get("text", "")):
                    if where_rx.search(s) and 20 <= len(s) <= 260:
                        ctx.append(s)
                        if len(ctx) >= 2:
                            return ctx
        return ctx

    for i, b in enumerate(blocks):
        btype = b.get("type")
        txt = b.get("text") or ""
        sec_title = sections.get(b.get("section_id", ""), "")

        # Collect global symbol definitions
        if btype == "paragraph" and len(symbols) < 20:
            for m in sym_def_rx.finditer(txt):
                sym = m.group(1).strip()
                desc = _clean_ws(m.group(2))
                if sym not in seen_syms and len(sym) <= 12 and sym.lower() not in ("it", "this", "that", "which", "each"):
                    seen_syms.add(sym)
                    symbols.append({"sym": sym, "def": desc, "block_id": b["id"]})

        # Algorithm blocks
        if btype in ("algorithm", "paragraph", "heading", "figure") and alg_rx.match(txt) and len(algorithms) < 8:
            algorithms.append(
                {
                    "id": f"alg_{len(algorithms) + 1}",
                    "title": txt[:110],
                    "block_id": b["id"],
                    "section": sec_title,
                    "preview": txt[:300],
                }
            )
            continue

        # Native arXiv HTML equations
        if btype == "equation" and len(equations) < 18:
            ctx_sents = harvest_where_ctx(i)
            combined = txt + " " + " ".join(ctx_sents)
            role = "loss" if loss_rx.search(combined) else ("metric" if metric_rx.search(combined) else "core")
            num_m = re.search(r"\((\d{1,2})\)", txt)
            equations.append(
                {
                    "id": f"eq_{len(equations) + 1}",
                    "num": f"({num_m.group(1)})" if num_m else f"Eq.{len(equations) + 1}",
                    "block_id": b["id"],
                    "section": sec_title,
                    "role": role,
                    "html": b.get("html", ""),
                    "text": txt[:260],
                    "symbol_ctx": ctx_sents,
                }
            )
        # Local PDF numbered equation lines inside paragraphs
        elif btype == "paragraph" and doc.get("mode") == "pdfkit_local" and len(equations) < 15:
            for s in split_academic_sentences(txt):
                em = pdf_eq_rx.search(s)
                if em and 16 <= len(s) <= 240:
                    ctx_sents = harvest_where_ctx(i)
                    combined = s + " " + " ".join(ctx_sents)
                    role = "loss" if loss_rx.search(combined) else ("metric" if metric_rx.search(combined) else "core")
                    equations.append(
                        {
                            "id": f"eq_{len(equations) + 1}",
                            "num": f"({em.group(1)})",
                            "block_id": b["id"],
                            "section": sec_title,
                            "role": role,
                            "html": "",
                            "text": s,
                            "symbol_ctx": ctx_sents,
                        }
                    )
                    break

    return {"equations": equations, "algorithms": algorithms, "symbols": symbols}


def build_compare_matrix(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    """Build Zero-Key 8-Dimension Cross-Paper Comparison Matrix + Markdown table."""
    papers_meta = []
    bench_counts: dict[str, int] = {}

    for paper, doc in items:
        spec = doc.get("ai_spec") or {}
        for bm in spec.get("benchmarks") or []:
            k = bm["val"].lower()
            bench_counts[k] = bench_counts.get(k, 0) + 1

    shared_benches = {k for k, cnt in bench_counts.items() if cnt >= 2}

    cols = []
    for paper, doc in items:
        tr = doc.get("triage") or {}
        spec = doc.get("ai_spec") or {}
        rec = spec.get("training_recipe") or {}
        arts = spec.get("artifacts") or {}
        repro = spec.get("repro_audit") or {}

        papers_meta.append({"id": paper["id"], "title": paper["title"], "year": paper.get("year") or "", "venue": paper.get("venue") or ""})

        recipe_bits = (
            [x["val"] for x in (spec.get("precision") or [])[:2]]
            + [x["val"] for x in (spec.get("context_length") or [])[:1]]
            + [x["val"] for x in (rec.get("optimizers") or [])[:1]]
            + [f"lr {x['val']}" for x in (rec.get("lr") or [])[:1]]
            + [x["val"] for x in (spec.get("compute_cost") or [])[:2]]
        )
        hw_bits = [x["val"] for x in (spec.get("base_models") or [])[:3]] + [x["val"] for x in (spec.get("hardware") or [])[:3]]
        benches = [{"val": b["val"], "shared": b["val"].lower() in shared_benches} for b in (spec.get("benchmarks") or [])[:8]]
        deltas = [{"text": n["text"][:150], "deltas": n.get("deltas") or [], "block_id": n["block_id"]} for n in (tr.get("key_numbers") or [])[:2]]
        contribs = [{"text": c["text"][:150], "block_id": c["block_id"]} for c in (tr.get("contributions") or [])[:2]]
        lims = [{"text": l["text"][:150], "block_id": l["block_id"]} for l in (tr.get("limitations") or [])[:2]]

        cols.append(
            {
                "id": paper["id"],
                "title": paper["title"],
                "category": f"{tr.get('category', '学术论文')} · {paper.get('year') or ''} · {paper.get('venue') or paper.get('source', '')}".strip(" ·"),
                "contributions": contribs,
                "models_hw": hw_bits,
                "stack": [x["val"] for x in (spec.get("parallelism_stack") or [])[:5]],
                "recipe": recipe_bits,
                "benchmarks": benches,
                "key_numbers": deltas,
                "repro_score": f"{repro.get('passed', 0)}/{repro.get('total', 6)}",
                "code_urls": (arts.get("github") or []) + (arts.get("huggingface") or []),
                "limitations": lims,
            }
        )

    # Generate clean GFM Markdown table for 1-click export
    md_lines = ["| 维度 | " + " | ".join(c["title"][:36].replace("|", "/") for c in cols) + " |"]
    md_lines.append("| :--- | " + " | ".join(":---" for _ in cols) + " |")
    def row(label: str, vals: list[str]) -> str:
        return "| **" + label + "** | " + " | ".join((v or "—").replace("|", "/").replace("\n", " ") for v in vals) + " |"

    md_lines.append(row("类型与发表", [c["category"] for c in cols]))
    md_lines.append(row("模型与硬件", [" · ".join(c["models_hw"]) for c in cols]))
    md_lines.append(row("并行与技术栈", [" · ".join(c["stack"]) for c in cols]))
    md_lines.append(row("精度/配方/成本", [" · ".join(c["recipe"]) for c in cols]))
    md_lines.append(row("评测基准", [" · ".join(b["val"] for b in c["benchmarks"]) for c in cols]))
    md_lines.append(row("关键量化提升", ["；".join(" ".join(d["deltas"]) + " " + d["text"][:70] for d in c["key_numbers"]) for c in cols]))
    md_lines.append(row("复现与开源", [f"{c['repro_score']} " + (" ".join(c["code_urls"][:1])) for c in cols]))
    md_lines.append(row("核心贡献", ["；".join(x["text"][:80] for x in c["contributions"]) for c in cols]))
    md_lines.append(row("局限性", ["；".join(x["text"][:80] for x in c["limitations"]) for c in cols]))

    return {
        "papers": papers_meta,
        "columns": cols,
        "shared_benchmarks": sorted(shared_benches),
        "markdown": "\n".join(md_lines),
    }


def classify_section(title: str, idx: int = 0, total: int = 10) -> str:
    t = (title or "").strip().lower()
    if re.search(r"\babstract\b|摘要", t):
        return "abstract"
    if re.search(r"\bintroduction\b|引言|背景", t):
        return "intro"
    if re.search(r"\brelated work|prior work|background|literature|preliminar|相关工作", t):
        return "related"
    if re.search(r"\blimitation|ethic|broader impact|threat|局限", t):
        return "limitations"
    if re.search(r"\bconclusion|summary|future work|concluding|总结|结论", t):
        return "conclusion"
    if re.search(r"\bappendix|supplement|proof|acknowledg|reference|附录|参考文献", t):
        return "appendix"
    if re.search(r"\bexperiment|evaluat|result|ablation|benchmark|empirical|实验|评估", t):
        return "experiments"
    if re.search(r"\bmethod|approach|framework|architecture|design|system|algorithm|model|方法|架构", t):
        return "method"
    if idx <= 2:
        return "intro"
    if idx >= max(3, total - 2):
        return "conclusion"
    return "method"


def split_academic_sentences(text: str) -> list[str]:
    """Abbreviation-safe academic sentence splitter."""
    if not text:
        return []
    s = text.strip()
    # Protect common academic abbreviations & decimals
    prot = re.sub(
        r"\b(Fig|Tab|Eq|Sec|App|Ref|No|Vol|vs|et\s+al|e\.g|i\.e|cf|Dr|Prof|Mr|Ms)\.",
        r"\1<DOT>",
        s,
        flags=re.IGNORECASE,
    )
    prot = re.sub(r"(?<=\d)\.(?=\d)", "<DOT>", prot)
    prot = re.sub(r"\b([A-Z])\.", r"\1<DOT>", prot)
    raw = re.split(r"(?<=[.!?。！？])\s+", prot)
    out = []
    for seg in raw:
        restored = seg.replace("<DOT>", ".").strip()
        if len(restored) >= 8:
            out.append(restored)
    return out if out else ([s] if s else [])


def score_sentence_facet(sent: str) -> tuple[str, float]:
    """4-facet Scim rhetorical classifier: result > novelty > limit > problem."""
    if len(sent) < 28:
        return "", 0.0
    has_num = bool(SKIM_NUM_ANCHOR_RE.search(sent))
    if has_num and SKIM_RESULT_RE.search(sent):
        bonus = 1.0 + 0.35 * len(SKIM_NUM_ANCHOR_RE.findall(sent))
        return "result", min(3.5, bonus)
    if SKIM_GOAL_RE.search(sent):
        return "goal", 1.8 + (0.4 if has_num else 0.0)
    if SKIM_LIMIT_RE.search(sent):
        return "limit", 1.5
    if SKIM_PROBLEM_RE.search(sent):
        return "problem", 1.25
    return "", 0.0


def extract_triage_bundle(paper: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """Zero-Key Keshav Pass-1 + 5C + Andrew Ng Figure-First + Scim Triage Extractor."""
    blocks = doc.get("blocks") or []
    sections = doc.get("sections") or []
    total_secs = max(1, len(sections))

    # Map section_id -> canonical role & attach role to sections
    sec_role_map: dict[str, str] = {}
    for idx, s in enumerate(sections):
        role = classify_section(s.get("title", ""), idx, total_secs)
        s["role"] = role
        s["pass1_skip"] = role in ("related", "appendix")
        sec_role_map[s["id"]] = role

    # Score blocks & sentences with Scim per-section budget
    all_paras = [b for b in blocks if b.get("type") == "paragraph" and b.get("text")]
    total_blocks = max(1, len(blocks))
    block_idx_map = {b["id"]: i for i, b in enumerate(blocks)}

    facet_candidates: dict[str, list[tuple[float, dict[str, Any], str]]] = {
        "result": [],
        "goal": [],
        "limit": [],
        "problem": [],
    }
    scrollbar_ticks: list[dict[str, Any]] = []
    section_best: dict[str, list[dict[str, Any]]] = {}

    for b in all_paras:
        role = sec_role_map.get(b.get("section_id", ""), "method")
        b["sec_role"] = role
        sents = split_academic_sentences(b["text"])
        best_f, best_sc, best_sent = "", 0.0, ""
        for sent in sents:
            f, sc = score_sentence_facet(sent)
            if sc > best_sc:
                best_f, best_sc, best_sent = f, sc, sent
        if best_f:
            b["skim_tag"] = best_f
            facet_candidates[best_f].append((best_sc, b, best_sent))
            if best_sc >= 1.4:
                scrollbar_ticks.append(
                    {
                        "block_id": b["id"],
                        "facet": best_f,
                        "pos": round(block_idx_map.get(b["id"], 0) / total_blocks, 4),
                    }
                )
        sec_id = b.get("section_id", "")
        if sec_id:
            section_best.setdefault(sec_id, []).append(
                {
                    "block_id": b["id"],
                    "score": best_sc if best_f else (0.5 if len(sents) >= 2 else 0.2),
                    "gist": sents[0] if sents else b["text"][:220],
                    "facet": best_f,
                }
            )

    # Pick top 1–2 gist bullets per section for expandable skeleton
    skeleton = []
    for s in sections[:28]:
        cands = sorted(section_best.get(s["id"], []), key=lambda x: -x["score"])
        skeleton.append(
            {
                "id": s["id"],
                "block_id": s["block_id"],
                "level": s.get("level", 2),
                "title": s["title"],
                "role": s.get("role", "method"),
                "pass1_skip": bool(s.get("pass1_skip")),
                "gists": cands[:2],
            }
        )

    # Extract Contributions (from intro/abstract cues or top novelty sentences)
    contributions: list[dict[str, str]] = []
    contrib_cue = re.compile(
        r"\b(our (?:main |key |primary )?contributions?|we make the following|in summary, we|this paper makes|specifically, we)\b",
        re.IGNORECASE,
    )
    for i, b in enumerate(all_paras[:30]):
        if b.get("sec_role") not in ("abstract", "intro", "method"):
            continue
        if contrib_cue.search(b["text"]):
            # Check bullet items inside same paragraph or following 3 paragraphs
            sub_items = re.split(r"(?:^|\s)(?:\(\d+\)|•|\d+\))\s+", b["text"])
            if len(sub_items) >= 3:
                for si in sub_items[1:5]:
                    st = _clean_ws(si)
                    if len(st) >= 25:
                        contributions.append({"block_id": b["id"], "text": st[:260]})
            else:
                for nxt in all_paras[i + 1 : i + 5]:
                    if re.match(r"^(?:\(\d+\)|[•▪\-]|\d+\.|first|second|third|finally)", nxt["text"], re.I):
                        contributions.append({"block_id": nxt["id"], "text": nxt["text"][:260]})
            if contributions:
                break
    if not contributions:
        top_goals = sorted(facet_candidates["goal"], key=lambda x: -x[0])
        for _sc, b, sent in top_goals[:4]:
            contributions.append({"block_id": b["id"], "text": sent[:260]})

    # Extract Key Quantitative Deltas (deduplicated)
    key_numbers: list[dict[str, Any]] = []
    seen_num_texts: list[set[str]] = []
    for _sc, b, sent in sorted(facet_candidates["result"], key=lambda x: -x[0]):
        words = set(re.findall(r"[a-z0-9]+", sent.lower()))
        if any(len(words & prev) / max(1, len(words | prev)) > 0.6 for prev in seen_num_texts):
            continue
        seen_num_texts.append(words)
        deltas = list(dict.fromkeys(m.group(0).strip() for m in SKIM_NUM_ANCHOR_RE.finditer(sent)))[:4]
        key_numbers.append({"block_id": b["id"], "text": sent[:260], "deltas": deltas})
        if len(key_numbers) >= 5:
            break

    # Extract Conclusion & Limitations side-by-side (Raff critical check)
    conclusions: list[dict[str, str]] = []
    limitations: list[dict[str, str]] = []
    for b in all_paras:
        if b.get("sec_role") == "conclusion" and len(conclusions) < 3:
            sents = split_academic_sentences(b["text"])
            conclusions.append({"block_id": b["id"], "text": " ".join(sents[:2])[:300]})
        elif b.get("sec_role") == "limitations" and len(limitations) < 3:
            sents = split_academic_sentences(b["text"])
            limitations.append({"block_id": b["id"], "text": " ".join(sents[:2])[:300]})
    if len(limitations) < 3:
        for _sc, b, sent in sorted(facet_candidates["limit"], key=lambda x: -x[0]):
            if not any(x["block_id"] == b["id"] for x in limitations):
                limitations.append({"block_id": b["id"], "text": sent[:280]})
            if len(limitations) >= 3:
                break

    # 5C Zero-Key Vitals (Category, Code URLs, Ablation, Limitations, Benchmarks)
    full_head = (paper.get("title") or "") + " " + (paper.get("abstract") or "")
    full_body = " ".join(b["text"] for b in all_paras[:200])
    low_head = full_head.lower()
    if re.search(r"\b(survey|review|taxonomy|overview)\b", low_head):
        category = "综述 / Survey"
    elif re.search(r"\b(benchmark|dataset|corpus|evaluation suite)\b", low_head):
        category = "基准 / 数据集"
    elif len(re.findall(r"\b(theorem|lemma|proof|convergence|bound)\b", full_body, re.I)) >= 12:
        category = "理论分析"
    elif re.search(r"\b(system|infrastructure|training|inference|kernel|distributed|engine|framework|compiler)\b", low_head):
        category = "系统 / 架构"
    else:
        category = "算法 / 实证方法"

    code_urls = list(dict.fromkeys(CODE_URL_RE.findall(full_body)))[:3]
    benchmarks = list(dict.fromkeys(BENCHMARK_RE.findall(full_body)))[:10]
    has_ablation = bool(re.search(r"\bablation\b", full_body, re.I))
    has_limitations = len(limitations) > 0

    return {
        "category": category,
        "code_urls": code_urls,
        "benchmarks": benchmarks,
        "has_ablation": has_ablation,
        "has_limitations": has_limitations,
        "contributions": contributions[:4],
        "key_numbers": key_numbers,
        "conclusions": conclusions,
        "limitations": limitations,
        "skeleton": skeleton,
        "scrollbar_ticks": scrollbar_ticks[:80],
    }

# Built-in curated AI/CS seed glossary for Mini-ScholarPhi hover reminders (zero API key!)
SEED_GLOSSARY: dict[str, str] = {
    "LLM": "Large Language Model（大语言模型）",
    "MoE": "Mixture of Experts（混合专家架构，每次仅激活部分参数）",
    "MFU": "Model FLOPs Utilization（模型算力利用率，衡量硬件实际计算效率）",
    "KV": "Key-Value Cache（注意力键值缓存，推理阶段避免重复计算）",
    "GQA": "Grouped-Query Attention（分组查询注意力，介于 MHA 与 MQA 之间）",
    "MHA": "Multi-Head Attention（多头注意力机制）",
    "FFN": "Feed-Forward Network（前馈神经网络层）",
    "RoPE": "Rotary Position Embedding（旋转位置编码）",
    "LoRA": "Low-Rank Adaptation（低秩微调适配器）",
    "DPO": "Direct Preference Optimization（直接偏好优化）",
    "GRPO": "Group Relative Policy Optimization（组相对策略优化）",
    "RLHF": "Reinforcement Learning from Human Feedback（基于人类反馈的强化学习）",
    "TP": "Tensor Parallelism（张量并行，层内矩阵切分）",
    "PP": "Pipeline Parallelism（流水线并行，按层切分到多卡）",
    "DP": "Data Parallelism（数据并行）",
    "FSDP": "Fully Sharded Data Parallel（全分片数据并行）",
    "OOM": "Out of Memory（显存溢出）",
    "SOTA": "State of the Art（当前最优水平）",
    "AST": "Abstract Syntax Tree（抽象语法树）",
    "VRAM": "Video RAM（GPU 显存）",
    "FLOPs": "Floating Point Operations（浮点运算次数）",
    "NCCL": "NVIDIA Collective Communications Library（多卡集合通信库）",
    "BFS": "Breadth-First Search（广度优先搜索）",
    "MMLU": "Massive Multitask Language Understanding（大规模多任务语言理解基准）",
    "GSM8K": "Grade School Math 8K（小学数学推理基准）",
}


def extract_acronyms(blocks: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Mini-ScholarPhi: extract in-paper acronym definitions like 'Model FLOPs Utilization (MFU)'."""
    found: dict[str, dict[str, str]] = {}
    pat = re.compile(r"\b([A-Z][a-zA-Z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,6})\s*\(([A-Z][A-Z0-9\-]{1,7})\)")
    for b in blocks:
        txt = b.get("text") or ""
        if len(txt) < 15:
            continue
        for m in pat.finditer(txt):
            expansion = _clean_ws(m.group(1))
            abbr = m.group(2)
            if abbr in found or len(expansion) > 80:
                continue
            # Basic sanity: first letter of abbr appears in expansion initials
            initials = "".join(w[0].upper() for w in re.split(r"[\s\-]+", expansion) if w)
            if abbr[0] in initials:
                found[abbr] = {"def": expansion, "block_id": b["id"]}
    # Add seed glossary entries that actually appear in this paper
    full_text = " ".join((b.get("text") or "") for b in blocks[:220])
    for abbr, desc in SEED_GLOSSARY.items():
        if abbr not in found and re.search(rf"\b{re.escape(abbr)}\b", full_text):
            found[abbr] = {"def": desc, "block_id": ""}
    return found


def estimate_reading_minutes(blocks: list[dict[str, Any]]) -> int:
    """Realistic technical reading time (~210 EN words/min or ~420 CJK chars/min)."""
    en_words = 0
    cjk_chars = 0
    for b in blocks:
        if b.get("type") not in ("paragraph", "heading"):
            continue
        txt = b.get("text") or ""
        cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
        cjk_chars += cjk
        en_words += len(re.findall(r"[A-Za-z0-9]+", txt))
    mins = (en_words / 210.0) + (cjk_chars / 420.0)
    return max(1, round(mins))


def detect_skim_tag(text: str) -> str:
    if len(text) < 40:
        return ""
    if SKIM_RESULT_RE.search(text):
        return "result"
    if SKIM_GOAL_RE.search(text):
        return "goal"
    if SKIM_LIMIT_RE.search(text):
        return "limit"
    return ""


def _clean_ws(s: str) -> str:
    t = re.sub(r"\s+", " ", s or "").strip()
    # Fix stray spaces inside hyphenated English compounds (e.g. "Self- Improvement" -> "Self-Improvement")
    t = re.sub(r"([A-Za-z])-\s+([A-Za-z])", r"\1-\2", t)
    # Fix stray spaces inside URLs (e.g. "https://github.com/a/ b" -> "https://github.com/a/b")
    t = re.sub(r"(https?://\S+)/\s+(\S+)", r"\1/\2", t)
    # Strip spaced-out vertical logo/watermark noise like "U N I G V E N I K E P R S I T Y"
    t = re.sub(r"^(?:[A-Z]\s+){5,}[A-Z]\s+", "", t)
    return t.strip()


META_LINE_RE = re.compile(
    r"(?:E-?mail\s*:|@[a-zA-Z0-9._-]+\.[a-z]{2,}|"
    r"\bare with\b.*\b(?:University|Laboratory|Lab|Institute|College|School|Department|Academy|Research|Center|Centre|Google|Meta|Microsoft|NVIDIA|ByteDance|SenseTime)\b|"
    r"\b(?:Equal contribution|Corresponding author|Preprint\.?\s*Under review|Manuscript received|Work done during|Project Page\s*:|GitHub\s*:|Code\s*:\s*https?://|arXiv:\d{4}\.\d{4,5})|"
    r"^•\s*[A-Z][a-z]+\s+[A-Z][a-z]+.*(?:with|University|Laboratory|Institute))",
    re.IGNORECASE,
)
REF_ITEM_RE = re.compile(r"^\[\d{1,4}\]\s+[A-Z]")


def is_meta_or_author_block(text: str, block_index: int = 99) -> bool:
    """Detect non-paper-body metadata: author lists, affiliations, emails, project URLs, front-matter banners."""
    t = (text or "").strip()
    if not t:
        return True
    if META_LINE_RE.search(t):
        return True
    # Pure URL / repo banner
    if re.match(r"^(?:https?://|GitHub|Project Page|Code|Homepage)\b", t, re.I) and len(t) < 220:
        return True
    # Front-matter block before Abstract/Intro containing title + author names (lots of commas/asterisks/dagger symbols)
    if block_index <= 3:
        if any(sym in t for sym in ("∗", "†", "‡", "§", "✉", "orcid")) and len(t) < 700:
            return True
        if t.count(",") >= 4 and len(re.findall(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b", t)) >= 3 and not re.search(r"\b(we propose|we present|in this paper|abstract|results?)\b", t, re.I):
            return True
    return False


def _strip_tags(h: str) -> str:
    txt = re.sub(r"<math[\s\S]*?</math>", " [公式] ", h, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return _clean_ws(html_mod.unescape(txt))


class _ArxivHTMLParser(HTMLParser):
    """Lightweight stdlib parser for LaTeXML HTML from arxiv.org/html and ar5iv."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=False)
        self.base_url = base_url
        self.sections: list[dict[str, Any]] = []
        self.blocks: list[dict[str, Any]] = []
        self.figures: list[dict[str, Any]] = []
        self.references: dict[str, str] = {}

        self._cur_section_id = "sec_intro"
        self._in_article = False
        self._article_depth = 0

        # Capture state for heading / paragraph / figure / bibitem
        self._cap_kind: str | None = None
        self._cap_tag: str = ""
        self._cap_depth = 0
        self._cap_buf: list[str] = []
        self._cap_id: str = ""
        self._cap_level: int = 2

        self._skip_tags = {"script", "style", "nav", "footer", "header"}
        self._void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
        self._skip_depth = 0
        self._in_bib = False
        self._bib_depth = 0

    def _resolve_url(self, src: str) -> str:
        if not src:
            return ""
        if src.startswith("data:"):
            return src
        return urllib.parse.urljoin(self.base_url, src)

    def _attr_str(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        out = []
        for k, v in attrs:
            if k.startswith("on"):
                continue
            val = v or ""
            if (tag == "img" and k == "src") or (tag in ("object", "embed") and k in ("data", "src")):
                abs_u = self._resolve_url(val)
                val = f"/api/proxy_img?url={urllib.parse.quote(abs_u, safe='')}"
            elif tag == "a" and k == "href":
                if val.startswith("#"):
                    pass
                else:
                    val = self._resolve_url(val)
            out.append(f'{k}="{html_mod.escape(val, quote=True)}"')
        return (" " + " ".join(out)) if out else ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = dict(attrs)
        cls = ad.get("class") or ""

        is_void = t in self._void_tags

        if self._skip_depth > 0:
            if not is_void:
                self._skip_depth += 1
            return
        if t in self._skip_tags:
            self._skip_depth = 1
            return

        if t == "article" or ("ltx_document" in cls and not self._in_article):
            self._in_article = True
            self._article_depth = 1

        if "ltx_bibliography" in cls and not self._in_bib:
            self._in_bib = True
            self._bib_depth = 1

        if self._in_bib:
            if self._cap_kind == "bibitem":
                if not is_void:
                    self._cap_depth += 1
                self._cap_buf.append(f"<{t}{self._attr_str(t, attrs)}>")
            elif t == "li" and ("ltx_bibitem" in cls or ad.get("id")):
                self._cap_kind = "bibitem"
                self._cap_tag = t
                self._cap_depth = 1
                self._cap_id = ad.get("id") or f"bib_{len(self.references)+1}"
                self._cap_buf = []
            elif self._bib_depth > 0 and not ("ltx_bibliography" in cls) and not is_void:
                self._bib_depth += 1
            return

        if self._cap_kind:
            # Skip LaTeXML footnote duplicate mark spans like <span class="ltx_note_outer">...</span> inside paragraphs!
            if "ltx_note_outer" in cls or "ltx_note_mark" in cls:
                self._skip_depth = 1
                return
            if not is_void:
                self._cap_depth += 1
            if t == "img":
                self._cap_buf.append(f"<img{self._attr_str(t, attrs)} loading=\"lazy\" />")
            else:
                self._cap_buf.append(f"<{t}{self._attr_str(t, attrs)}>")
            return

        # Start capturing meaningful semantic blocks
        if t in ("h1", "h2", "h3", "h4", "h5", "h6") and "ltx_title_document" not in cls:
            self._cap_kind = "heading"
            self._cap_tag = t
            self._cap_depth = 1
            self._cap_level = int(t[1])
            self._cap_id = ad.get("id") or f"sec_{len(self.sections)+1}"
            self._cap_buf = []
        elif t == "figure" or "ltx_figure" in cls or "ltx_table" in cls:
            self._cap_kind = "figure"
            self._cap_tag = t
            self._cap_depth = 1
            self._cap_id = ad.get("id") or f"fig_{len(self.figures)+1}"
            self._cap_buf = []
        elif t == "table" and "ltx_equation" in cls:
            self._cap_kind = "equation"
            self._cap_tag = t
            self._cap_depth = 1
            self._cap_id = ad.get("id") or f"eq_{len(self.blocks)+1}"
            self._cap_buf = [f"<{t}{self._attr_str(t, attrs)}>"]
        elif t == "p" and ("ltx_p" in cls or self._in_article):
            self._cap_kind = "paragraph"
            self._cap_tag = t
            self._cap_depth = 1
            self._cap_id = ad.get("id") or ""
            self._cap_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._void_tags:
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return

        if self._cap_kind:
            self._cap_depth -= 1
            if self._cap_depth <= 0:
                raw_html = "".join(self._cap_buf).strip()
                if self._cap_kind == "equation":
                    raw_html += f"</{self._cap_tag}>"
                self._flush_capture(raw_html)
                self._cap_kind = None
                self._cap_buf = []
                return
            self._cap_buf.append(f"</{t}>")
            return

        if self._in_bib:
            self._bib_depth -= 1
            if self._bib_depth <= 0:
                self._in_bib = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not self._cap_kind:
            return
        self._cap_buf.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._skip_depth > 0 or not self._cap_kind:
            return
        self._cap_buf.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._skip_depth > 0 or not self._cap_kind:
            return
        self._cap_buf.append(f"&#{name};")

    def _flush_capture(self, raw_html: str) -> None:
        if not raw_html:
            return
        if self._cap_kind == "bibitem":
            txt = _strip_tags(raw_html)
            if txt:
                self.references[self._cap_id] = txt[:420]
            return

        bid = f"b{len(self.blocks) + 1}"
        if self._cap_kind == "heading":
            title = _strip_tags(raw_html)
            if not title or len(title) > 200:
                return
            sec_id = self._cap_id or f"sec_{len(self.sections) + 1}"
            self._cur_section_id = sec_id
            self.sections.append({"id": sec_id, "block_id": bid, "level": self._cap_level, "title": title})
            self.blocks.append(
                {
                    "id": bid,
                    "section_id": sec_id,
                    "type": "heading",
                    "level": self._cap_level,
                    "html": raw_html,
                    "text": title,
                    "skim_tag": "",
                }
            )
        elif self._cap_kind == "paragraph":
            txt = _strip_tags(raw_html)
            if len(txt) < 18:
                return
            is_copyright_or_meta = (
                is_meta_or_author_block(txt, block_index=len(self.blocks))
                or re.search(r"Provided proper attribution|hereby grants permission|Copyright|All rights reserved", txt, re.I)
            )
            self.blocks.append(
                {
                    "id": bid,
                    "section_id": self._cur_section_id,
                    "type": "meta" if is_copyright_or_meta else "paragraph",
                    "html": raw_html,
                    "text": txt,
                    "skim_tag": "" if is_copyright_or_meta else detect_skim_tag(txt),
                }
            )
        elif self._cap_kind == "equation":
            txt = _strip_tags(raw_html)
            self.blocks.append(
                {
                    "id": bid,
                    "section_id": self._cur_section_id,
                    "type": "equation",
                    "html": raw_html,
                    "text": txt,
                    "skim_tag": "",
                }
            )
        elif self._cap_kind == "figure":
            cap_m = re.search(r"<figcaption[^>]*>([\s\S]*?)</figcaption>", raw_html, re.IGNORECASE)
            caption_html = cap_m.group(1).strip() if cap_m else ""
            caption_text = _strip_tags(caption_html) if caption_html else _strip_tags(raw_html)[:260]
            imgs = re.findall(r'<img[^>]+src="([^"]+)"', raw_html, re.IGNORECASE)
            obj_imgs = re.findall(r'<object[^>]+data="([^"]+)"', raw_html, re.IGNORECASE)
            emb_imgs = re.findall(r'<embed[^>]+src="([^"]+)"', raw_html, re.IGNORECASE)
            all_imgs = list(dict.fromkeys(imgs + obj_imgs + emb_imgs))
            img_url = all_imgs[0] if all_imgs else ""
            svg_m = re.search(r"<svg[\s\S]*?</svg>", raw_html, re.IGNORECASE)
            svg_html = svg_m.group(0) if svg_m and not img_url else ""
            has_table = "<table" in raw_html.lower()
            table_html = ""
            if has_table:
                tbl_m = re.search(r"<table[\s\S]*</table>", raw_html, re.IGNORECASE)
                if tbl_m:
                    table_html = tbl_m.group(0)
            if not img_url and not table_html and not svg_html and not caption_text:
                return
            fig_obj = {
                "id": bid,
                "dom_id": self._cap_id,
                "section_id": self._cur_section_id,
                "type": "figure",
                "img_url": img_url,
                "img_urls": all_imgs if len(all_imgs) > 1 else [],
                "table_html": table_html or svg_html,
                "caption_html": caption_html,
                "html": caption_html or raw_html,
                "text": caption_text,
                "skim_tag": "",
            }
            self.blocks.append(fig_obj)
            if img_url or caption_text:
                self.figures.append({"id": bid, "img_url": img_url, "caption": caption_text[:160]})


def _fetch_arxiv_html(arxiv_id: str) -> tuple[str, str] | None:
    aid = arxiv_id.strip()
    if not aid:
        return None
    candidates = [
        f"https://arxiv.org/html/{aid}",
        f"https://ar5iv.labs.arxiv.org/html/{aid}",
    ]
    for url in candidates:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=18) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "html" not in ctype:
                    continue
                final_url = resp.geturl()
                body = resp.read().decode("utf-8", errors="ignore")
                # Respect <base href="..."> if present in the HTML
                base_m = re.search(r'<base[^>]+href="([^"]+)"', body, re.IGNORECASE)
                if base_m:
                    final_url = urllib.parse.urljoin(final_url, base_m.group(1))
                if len(body) > 3000 and ("ltx_p" in body or "<article" in body):
                    return final_url, body
        except Exception:
            continue
    return None


def get_pdf_meta(pdf_path: Path) -> dict[str, Any]:
    """Return page_count and page aspect ratio (height/width) via macOS native PDFKit or cross-platform PyMuPDF."""
    if _use_pymupdf():
        try:
            import fitz  # type: ignore

            with fitz.open(str(pdf_path)) as doc:
                n = len(doc)
                ratio = 1.294
                if n > 0:
                    r = doc[0].rect
                    if r.width > 0 and r.height > 0:
                        ratio = round(float(r.height / r.width), 3)
                return {"page_count": n, "aspect_ratio": ratio}
        except Exception:
            return {"page_count": 0, "aspect_ratio": 1.294}
    if sys.platform != "darwin":
        return {"page_count": 0, "aspect_ratio": 1.294}
    jxa = r"""
    ObjC.import('Foundation'); ObjC.import('Quartz');
    function run(argv) {
      var doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));
      if (!doc || doc.isNil()) return JSON.stringify({error: "cannot open"});
      var n = doc.pageCount;
      var ratio = 1.294;
      if (n > 0) {
        var box = doc.pageAtIndex(0).boundsForBox($.kPDFDisplayBoxMediaBox);
        if (box.size.width > 0 && box.size.height > 0) ratio = box.size.height / box.size.width;
      }
      return JSON.stringify({page_count: n, aspect_ratio: Math.round(ratio * 1000) / 1000});
    }
    """
    proc = subprocess.run(
        ["osascript", "-l", "JavaScript", "-e", jxa, str(pdf_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    raw = (proc.stdout or "").strip()
    if not raw:
        return {"page_count": 0, "aspect_ratio": 1.294}
    data = json.loads(raw)
    if data.get("error"):
        return {"page_count": 0, "aspect_ratio": 1.294}
    return {
        "page_count": int(data.get("page_count") or 0),
        "aspect_ratio": float(data.get("aspect_ratio") or 1.294),
    }


def render_pdf_page_png(pdf_path: Path, page_num: int, out_png: Path, width: int = 1280) -> Path:
    """Render 1-indexed PDF page to crisp PNG via macOS PDFKit or cross-platform PyMuPDF (cached)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if out_png.exists() and out_png.stat().st_size > 1000:
        return out_png
    with _RENDER_LOCK:
        if out_png.exists() and out_png.stat().st_size > 1000:
            return out_png
        tmp_png = out_png.with_suffix(".tmp.png")
        if _use_pymupdf():
            import fitz  # type: ignore

            with fitz.open(str(pdf_path)) as doc:
                if page_num < 1 or page_num > len(doc):
                    raise RuntimeError("页码超出范围")
                page = doc[page_num - 1]
                zoom = max(1.0, width / max(1.0, float(page.rect.width)))
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                pix.save(str(tmp_png))
            tmp_png.replace(out_png)
            return out_png
        if sys.platform != "darwin":
            raise RuntimeError("非 macOS 环境请安装可选依赖：pip install pymupdf")
        jxa = r"""
        ObjC.import('Foundation'); ObjC.import('Quartz'); ObjC.import('AppKit');
        function run(argv) {
          var pdfPath = argv[0], pageIdx = parseInt(argv[1], 10) - 1, outPath = argv[2], w = parseInt(argv[3] || '1280', 10);
          var doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(pdfPath));
          if (!doc || doc.isNil() || pageIdx < 0 || pageIdx >= doc.pageCount) return "ERR";
          var page = doc.pageAtIndex(pageIdx);
          var box = page.boundsForBox($.kPDFDisplayBoxMediaBox);
          var ratio = (box.size.width > 0 && box.size.height > 0) ? (box.size.height / box.size.width) : 1.294;
          var img = page.thumbnailOfSizeForBox($.NSMakeSize(w, Math.round(w * ratio)), $.kPDFDisplayBoxMediaBox);
          var rep = $.NSBitmapImageRep.imageRepWithData(img.TIFFRepresentation);
          var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));
          png.writeToFileAtomically(outPath, true);
          return "OK";
        }
        """
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa, str(pdf_path), str(page_num), str(tmp_png), str(width)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if not tmp_png.exists() or tmp_png.stat().st_size < 500:
            raise RuntimeError(proc.stderr.strip() or "渲染 PDF 页面失败")
        tmp_png.replace(out_png)
        return out_png


def _xy_sort_pdf_lines(lines: list[dict[str, Any]], page_w: float) -> list[str]:
    """XY-Cut reading-order sorter: handles single-column and two-column academic PDFs cleanly."""
    if not lines:
        return []
    valid = [ln for ln in lines if ln.get("text")]
    if not valid:
        return []
    # Check if coordinates are usable
    with_coords = [ln for ln in valid if float(ln.get("w") or 0) > 0 and page_w > 100]
    if len(with_coords) < max(4, len(valid) * 0.5):
        return [ln["text"] for ln in valid]

    # Detect two-column layout: substantial lines strictly in left half AND strictly in right half
    left_cnt = sum(1 for ln in with_coords if ln["x"] + ln["w"] <= page_w * 0.54 and ln["w"] < page_w * 0.48)
    right_cnt = sum(1 for ln in with_coords if ln["x"] >= page_w * 0.46 and ln["w"] < page_w * 0.48)

    if left_cnt < 4 or right_cnt < 4:
        # Single column: sort top-to-bottom (PDF y descending), same-line left-to-right
        ordered = sorted(valid, key=lambda ln: (-round(float(ln.get("y") or 0) / 4.0), float(ln.get("x") or 0)))
        return [ln["text"] for ln in ordered]

    # Two-column XY-Cut: split vertically by spanning elements (titles, abstracts, full-width captions)
    def classify(ln: dict[str, Any]) -> str:
        x0, x1, w = float(ln["x"]), float(ln["x"]) + float(ln["w"]), float(ln["w"])
        if w > page_w * 0.52 or (x0 < page_w * 0.44 and x1 > page_w * 0.56):
            return "span"
        return "left" if (x0 + x1) * 0.5 < page_w * 0.50 else "right"

    spans = sorted([ln for ln in valid if classify(ln) == "span"], key=lambda ln: -float(ln.get("y") or 0))
    cols = [ln for ln in valid if classify(ln) != "span"]

    # Partition vertical space into bands separated by spanning lines
    out: list[str] = []
    upper_y = 1e9
    for sp in spans + [None]:
        lower_y = float(sp["y"]) if sp is not None else -1e9
        band = [ln for ln in cols if lower_y < float(ln.get("y") or 0) <= upper_y]
        left_b = sorted([ln for ln in band if classify(ln) == "left"], key=lambda ln: (-round(float(ln["y"]) / 4.0), float(ln["x"])))
        right_b = sorted([ln for ln in band if classify(ln) == "right"], key=lambda ln: (-round(float(ln["y"]) / 4.0), float(ln["x"])))
        out.extend(ln["text"] for ln in left_b)
        out.extend(ln["text"] for ln in right_b)
        if sp is not None:
            out.append(sp["text"])
            upper_y = lower_y
    return out


def _extract_pdf_raw_pymupdf(pdf_path: Path, out_fig_dir: Path, max_pages: int = 80) -> dict[str, Any]:
    """Cross-platform PyMuPDF extraction producing identical page JSON structure to PDFKit."""
    import fitz  # type: ignore

    pages_out = []
    with fitz.open(str(pdf_path)) as doc:
        total = len(doc)
        pdf_title = str((doc.metadata or {}).get("title") or "").strip()
        for p_idx in range(min(total, max_pages)):
            page = doc[p_idx]
            W, H = float(page.rect.width), float(page.rect.height)
            # Extract lines with PDF bottom-left y coordinates for uniform XY-Cut sorting
            line_infos = []
            d = page.get_text("dict")
            idx = 0
            for blk in d.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    if not txt:
                        continue
                    x0, y0_top, x1, y1_top = ln["bbox"]
                    line_infos.append({"idx": idx, "text": txt, "x": x0, "y": H - y1_top, "w": x1 - x0, "h": y1_top - y0_top})
                    idx += 1
            ordered_texts = _xy_sort_pdf_lines(line_infos, W)
            pages_out.append({"page": p_idx + 1, "clean_text": "\n".join(ordered_texts), "figs": []})
    return {"page_count": total, "pdf_title": pdf_title, "pages": pages_out}


def extract_pdf_with_pdfkit(pdf_path: Path, paper_id: str = "", fig_dir: Path | None = None, max_pages: int = 80) -> dict[str, Any]:
    """Extract human-readable structured paragraphs + tightly cropped figures/tables (excluding in-figure label noise)."""
    pid = re.sub(r"[^a-zA-Z0-9_.\-]+", "_", str(paper_id or "paper"))
    out_fig_dir = (fig_dir / pid) if fig_dir else (pdf_path.parent / "_figs" / pid)
    out_fig_dir.mkdir(parents=True, exist_ok=True)

    jxa = r"""
    ObjC.import('Foundation'); ObjC.import('Quartz'); ObjC.import('AppKit');
    function run(argv) {
      var pdfPath = argv[0], outDir = argv[1], maxPages = parseInt(argv[2] || '80', 10);
      var doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(pdfPath));
      if (!doc || doc.isNil()) return JSON.stringify({error: "Cannot open PDF"});
      var total = Number(doc.pageCount);
      var limit = Math.min(total, maxPages);
      var attrs = doc.documentAttributes;
      var pdfTitle = "";
      if (attrs && !attrs.isNil()) {
        var tObj = attrs.objectForKey("Title");
        if (tObj && !tObj.isNil()) pdfTitle = String(ObjC.unwrap(tObj) || "").trim();
      }
      var pagesOut = [];

      for (var p = 0; p < limit; p++) {
        var page = doc.pageAtIndex(p);
        var box = page.boundsForBox($.kPDFDisplayBoxMediaBox);
        var W = box.size.width, H = box.size.height;
        var txt = ObjC.unwrap(page.string) || "";
        var lines = txt.split("\n");

        var pos = 0, lineInfos = [];
        for (var i = 0; i < lines.length; i++) {
          var ln = lines[i], tln = ln.trim();
          if (tln.length > 0) {
            var sel = page.selectionForRange($.NSMakeRange(pos, ln.length));
            if (sel && !sel.isNil()) {
              var r = sel.boundsForPage(page);
              lineInfos.push({idx: i, text: tln, x: r.origin.x, y: r.origin.y, w: r.size.width, h: r.size.height});
            } else {
              lineInfos.push({idx: i, text: tln, x: 0, y: 0, w: 0, h: 0});
            }
          }
          pos += ln.length + 1;
        }

        // 1. Detect figure / table captions & crop ONLY the figure/table region via CGImage
        var scale = 2.2;
        var pw = Math.round(W * scale), ph = Math.round(H * scale);
        var cgFull = null;
        var cropBoxes = [];
        var figs = [];
        var capFigRx = /^(?:Fig\.|Figure|图)\s*([A-Z]?\d+[a-z]?)\s*(?:[:.|：—–-]|\s+\S)/i;
        var capTabRx = /^(?:Table|Tab\.|表)\s*([A-Z]?\d+[a-z]?)\s*(?:[:.|：—–-]|\s+\S)/i;

        // First collect all caption line indices so multi-float pages never overlap
        var capLines = [];
        for (var i = 0; i < lineInfos.length; i++) {
          var t0 = lineInfos[i].text;
          var mf0 = t0.match(capFigRx), mt0 = t0.match(capTabRx);
          if (!mf0 && !mt0) continue;
          // Exclude running prose sentences that start with "Table 2 summarizes..." or "Figure 1 shows..."
          if (/^(?:Fig\.|Figure|Table|Tab\.)\s*[A-Z]?\d+\s+(?:summarizes|shows|reports|illustrates|presents|compares|evaluates|provides|demonstrates|lists|is|are|and)\b/i.test(t0)) continue;
          capLines.push({li: lineInfos[i], isFig: !!mf0, num: mf0 ? mf0[1] : mt0[1]});
        }

        // Process Tables first so any Figure below a Table on the same page stops cleanly at table.y0!
        capLines.sort(function(a, b) {
          if (a.isFig !== b.isFig) return a.isFig ? 1 : -1;
          return b.li.y - a.li.y;
        });

        for (var ci = 0; ci < capLines.length; ci++) {
          var li = capLines[ci].li;
          var isFig = capLines[ci].isFig;
          var num = capLines[ci].num;

          // Compute caption multi-line bottom (max 3 wrapped lines of similar width, never eat into table rows)
          var capTop = li.y + li.h;
          var capBot = li.y;
          var capLinesCount = 1;
          for (var step = 0; step < 3; step++) {
            var nextCap = null;
            for (var j = 0; j < lineInfos.length; j++) {
              var o = lineInfos[j];
              if (o.y < capBot - 1 && o.y >= capBot - 15 && Math.abs(o.x - li.x) < 18 && o.h <= li.h + 2 && o.w > W * 0.10) {
                if (!nextCap || o.y > nextCap.y) nextCap = o;
              }
            }
            if (!nextCap) break;
            capBot = nextCap.y;
            capLinesCount++;
            if (/[.。]\s*$/.test(nextCap.text) && nextCap.w < W * 0.65) break;
          }

          var colX0 = W * 0.04, colX1 = W * 0.96;
          var hasRightBody = false;
          for (var j = 0; j < lineInfos.length; j++) {
            var o = lineInfos[j];
            if (o.w < 120 || o.h > 14) continue;
            var inBand = isFig ? (o.y > capTop + 10 && o.y < H - 30) : (o.y < capBot - 10 && o.y > 35);
            if (!inBand) continue;
            if (o.x > W * 0.48 && o.w > W * 0.30) hasRightBody = true;
          }
          if (li.x > W * 0.46) {
            colX0 = W * 0.495; colX1 = W * 0.96;
          } else if (li.x < W * 0.16 && (li.x + li.w) < W * 0.53 && hasRightBody) {
            colX0 = W * 0.04; colX1 = W * 0.505;
          }

          var y0, y1, colW = colX1 - colX0;
          function isStopBoundary(o, isForTable) {
            var cx = o.x + o.w * 0.5;
            if (cx < colX0 || cx > colX1) return false;
            // Section heading like "2.2. Evaluation Baselines" or "3. Method"
            if (/^(?:\d+(?:\.\d+){0,2}\.?\s+[A-Z]|Appendix\b|References\b)/.test(o.text) && o.text.length < 88 && !o.text.endsWith(".")) return true;
            // For tables: skip table rows (smaller font than body or multiple short cells); body prose has larger height or >62 chars continuous English
            if (o.w < colW * 0.62 || o.text.length < 52) return false;
            if ((o.text.match(/\d+\.\d+/g) || []).length >= 2) return false;
            if (isForTable && o.h <= li.h + 0.3 && o.text.length < 75) return false;
            return true;
          }

          if (isFig) {
            y0 = capTop + 3;
            y1 = H - 32;
            var upperCaps = [];
            for (var j = 0; j < lineInfos.length; j++) {
              var o = lineInfos[j];
              if (o.y >= y0 + 55 && o.y < y1 && isStopBoundary(o, false)) upperCaps.push(o.y);
            }
            // Stop cleanly below any already-cropped Table or Figure above this figure!
            for (var k = 0; k < cropBoxes.length; k++) {
              var cb = cropBoxes[k];
              if (cb.y0 >= y0 + 55 && cb.y0 < y1 && cb.x1 > colX0 + 20 && cb.x0 < colX1 - 20) {
                upperCaps.push(cb.y0);
              }
            }
            for (var cj = 0; cj < capLines.length; cj++) {
              if (cj === ci) continue;
              var ol = capLines[cj].li;
              var ocx = ol.x + ol.w * 0.5;
              if (ol.y >= y0 + 55 && ol.y < y1 && ocx >= colX0 && ocx <= colX1) upperCaps.push(ol.y);
            }
            if (upperCaps.length >= 1) {
              upperCaps.sort(function(a,b){return a-b;});
              y1 = upperCaps[0] - 4;
            }
          } else {
            // Table below caption: walk downward through lines in [colX0, colX1] sorted top-to-bottom.
            // Stop at a section heading, another caption, or a big vertical gap (>= 24pt) after the table has started!
            y1 = capBot - 2;
            y0 = 34;
            var below = [];
            for (var j = 0; j < lineInfos.length; j++) {
              var o = lineInfos[j], cx = o.x + o.w * 0.5;
              if (o.y < y1 - 4 && o.y > 28 && cx >= colX0 && cx <= colX1) below.push(o);
            }
            below.sort(function(a, b) { return b.y - a.y; });
            var lastRowY = y1;
            var started = false;
            for (var j = 0; j < below.length; j++) {
              var o = below[j];
              var isHead = /^(?:\d+(?:\.\d+){0,2}\.?\s+[A-Z]|Appendix\b|References\b)/.test(o.text) && o.text.length < 88 && !o.text.endsWith(".");
              var isOtherCap = /^(?:Fig\.|Figure|Table|Tab\.|图|表)\s*[A-Z]?\d+[a-z]?\s*(?:[:.|：—–-])/i.test(o.text);
              if (isHead || isOtherCap) {
                y0 = Math.max(o.y + o.h + 8, lastRowY - 12);
                break;
              }
              var gap = lastRowY - (o.y + o.h);
              if (started && gap >= 32 && (y1 - lastRowY) >= 42) {
                y0 = lastRowY - 10;
                break;
              }
              started = true;
              lastRowY = Math.min(lastRowY, o.y);
            }
            if (started && y0 === 34) y0 = Math.max(34, lastRowY - 10);
          }
          if (y1 - y0 < 38) continue;

          var fname = "p" + (p+1) + "_" + (isFig ? "fig" : "tab") + num + "_" + li.idx + ".png";
          var fullPath = outDir + "/" + fname;
          if (!$.NSFileManager.defaultManager.fileExistsAtPath(fullPath)) {
            if (!cgFull) {
              var pageImg = page.thumbnailOfSizeForBox($.NSMakeSize(pw, ph), $.kPDFDisplayBoxMediaBox);
              var fullRep = $.NSBitmapImageRep.imageRepWithData(pageImg.TIFFRepresentation);
              cgFull = fullRep.CGImage;
            }
            var rx = Math.round(colX0 * scale);
            var ry = Math.round((H - y1) * scale);
            var rw = Math.round((colX1 - colX0) * scale);
            var rh = Math.round((y1 - y0) * scale);
            var cgCrop = $.CGImageCreateWithImageInRect(cgFull, $.CGRectMake(rx, ry, rw, rh));
            if (cgCrop) {
              var cropRep = $.NSBitmapImageRep.alloc.initWithCGImage(cgCrop);
              var png = cropRep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));
              png.writeToFileAtomically(fullPath, true);
            }
          }
          cropBoxes.push({x0: colX0 - 4, x1: colX1 + 4, y0: y0 - 2, y1: y1 + 4});
          figs.push({cap_line_idx: li.idx, kind: isFig ? "fig" : "tab", num: num, file: fname, cap_prefix: li.text.slice(0, 48)});
        }

        // 2. Filter out diagram/table internal text lines so body prose stays 100% clean, preserving (x,y,w,h) for XY-Cut two-column sorting!
        var cleanLineObjs = [];
        for (var i = 0; i < lineInfos.length; i++) {
          var o = lineInfos[i];
          var insideBox = false;
          if (o.w > 0 && o.h > 0) {
            var cx = o.x + o.w * 0.5, cy = o.y + o.h * 0.5;
            for (var k = 0; k < cropBoxes.length; k++) {
              var cb = cropBoxes[k];
              if (cx >= cb.x0 && cx <= cb.x1 && cy >= cb.y0 && cy <= cb.y1) {
                insideBox = true;
                break;
              }
            }
          }
          if (!insideBox) cleanLineObjs.push(o);
        }
        pagesOut.push({page: p + 1, width: W, lines: cleanLineObjs, figs: figs});
      }
      return JSON.stringify({page_count: total, pdf_title: pdfTitle, pages: pagesOut});
    }
    """
    if _use_pymupdf():
        data = _extract_pdf_raw_pymupdf(pdf_path, out_fig_dir, max_pages=max_pages)
    elif sys.platform != "darwin":
        raise RuntimeError("非 macOS 环境解析本地 PDF 请安装可选依赖：pip install pymupdf")
    else:
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa, str(pdf_path), str(out_fig_dir), str(max_pages)],
            capture_output=True,
            text=True,
            timeout=90,
        )
        out_raw = (proc.stdout or "").strip()
        if not out_raw:
            raise RuntimeError(proc.stderr.strip() or "PDFKit 返回空内容")
        data = json.loads(out_raw)
        if data.get("error"):
            raise RuntimeError(data["error"])

    sections: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = []
    figures: list[dict[str, Any]] = []
    references: dict[str, str] = {}
    cur_sec = "sec_p1"
    in_references = False
    end_sent_rx = re.compile(r"[.!?。！？:\"”\]]\s*$")

    for p_obj in data.get("pages", []):
        p_idx = int(p_obj["page"])
        if "lines" in p_obj:
            clean_txt = "\n".join(_xy_sort_pdf_lines(p_obj.get("lines") or [], float(p_obj.get("width") or 612)))
        else:
            clean_txt = p_obj.get("clean_text") or ""
        page_figs = list(p_obj.get("figs") or [])

        # Quiet unobtrusive page divider (skip before page 1 and skip inside collapsed references)
        if p_idx > 1 and not in_references:
            blocks.append(
                {
                    "id": f"b{len(blocks) + 1}",
                    "section_id": cur_sec,
                    "type": "page_break",
                    "page": p_idx,
                    "html": "",
                    "text": f"第 {p_idx} 页",
                    "skim_tag": "",
                }
            )

        segs = _segment_pdf_page_lines(clean_txt)
        for seg_idx, seg in enumerate(segs):
            kind = seg["kind"]
            p_text = seg["text"]

            if kind == "heading":
                # Check if entering References or leaving References (entering Appendix)
                if re.match(r"^(?:references|bibliography)\b", p_text.strip(), re.I):
                    in_references = True
                elif re.match(r"^(?:appendix|[A-G]\.\s+[A-Z])", p_text.strip(), re.I):
                    in_references = False
                elif in_references:
                    # Inside References, don't promote stray conference names to headings
                    blocks.append(
                        {
                            "id": f"b{len(blocks) + 1}",
                            "section_id": cur_sec,
                            "type": "reference",
                            "html": html_mod.escape(p_text),
                            "text": p_text,
                            "skim_tag": "",
                        }
                    )
                    continue

                bid = f"b{len(blocks) + 1}"
                h_sec = f"sec_h{len(sections) + 1}"
                cur_sec = h_sec
                sections.append({"id": h_sec, "block_id": bid, "level": 2 if re.match(r"^\d+\s+", p_text) else 3, "title": p_text})
                blocks.append(
                    {
                        "id": bid,
                        "section_id": h_sec,
                        "type": "heading",
                        "level": 2 if re.match(r"^\d+\s+", p_text) else 3,
                        "html": html_mod.escape(p_text),
                        "text": p_text,
                        "skim_tag": "",
                    }
                )
            elif kind == "caption":
                matched_fig = None
                for fi, fobj in enumerate(page_figs):
                    pref = fobj.get("cap_prefix", "")
                    if pref and (
                        p_text.startswith(pref[:18])
                        or re.match(rf"^(?:Fig\.|Figure|Table|Tab\.|图|表)\s*{re.escape(str(fobj['num']))}\b", p_text, re.I)
                    ):
                        matched_fig = page_figs.pop(fi)
                        break
                bid = f"b{len(blocks) + 1}"
                img_url = f"/api/pdf_fig/{urllib.parse.quote(pid)}/{urllib.parse.quote(matched_fig['file'])}" if matched_fig else ""
                blocks.append(
                    {
                        "id": bid,
                        "section_id": cur_sec,
                        "type": "figure",
                        "page": p_idx,
                        "img_url": img_url,
                        "caption_html": html_mod.escape(p_text),
                        "html": html_mod.escape(p_text),
                        "text": p_text,
                        "skim_tag": "",
                    }
                )
                if img_url:
                    figures.append({"id": bid, "img_url": img_url, "caption": p_text[:160]})
            else:
                # Classify References & Non-Body Metadata (authors, affiliations, emails, links)
                if in_references or REF_ITEM_RE.match(p_text):
                    rm = re.match(r"^\[(\d{1,4})\]\s*(.+)", p_text)
                    if rm and rm.group(1) not in references:
                        references[rm.group(1)] = _clean_ws(rm.group(2))[:420]
                    blocks.append(
                        {
                            "id": f"b{len(blocks) + 1}",
                            "section_id": cur_sec,
                            "type": "reference",
                            "html": html_mod.escape(p_text),
                            "text": p_text,
                            "skim_tag": "",
                        }
                    )
                    continue

                if is_meta_or_author_block(p_text, block_index=len(blocks)):
                    blocks.append(
                        {
                            "id": f"b{len(blocks) + 1}",
                            "section_id": cur_sec,
                            "type": "meta",
                            "html": html_mod.escape(p_text),
                            "text": p_text,
                            "skim_tag": "",
                        }
                    )
                    continue

                # Stitch cross-page split sentence seamlessly into previous paragraph for natural human flow!
                if (
                    seg_idx == 0
                    and len(blocks) >= 2
                    and blocks[-1]["type"] == "page_break"
                    and blocks[-2]["type"] == "paragraph"
                    and not end_sent_rx.search(blocks[-2]["text"])
                    and p_text
                    and (p_text[0].islower() or p_text[0] in "[,;)")
                ):
                    prev = blocks[-2]
                    merged_t = (prev["text"][:-1] + p_text) if prev["text"].endswith("-") else (prev["text"] + " " + p_text)
                    prev["text"] = _clean_ws(merged_t)
                    prev["html"] = html_mod.escape(prev["text"])
                    prev["skim_tag"] = detect_skim_tag(prev["text"])
                    continue

                bid = f"b{len(blocks) + 1}"
                blocks.append(
                    {
                        "id": bid,
                        "section_id": cur_sec,
                        "type": "paragraph",
                        "html": html_mod.escape(p_text),
                        "text": p_text,
                        "skim_tag": detect_skim_tag(p_text),
                    }
                )

        # Any unmatched cropped figures on this page still get appended cleanly
        for fobj in page_figs:
            bid = f"b{len(blocks) + 1}"
            img_url = f"/api/pdf_fig/{urllib.parse.quote(pid)}/{urllib.parse.quote(fobj['file'])}"
            cap = f"{'Fig.' if fobj['kind'] == 'fig' else 'Table'} {fobj['num']}"
            blocks.append(
                {
                    "id": bid,
                    "section_id": cur_sec,
                    "type": "figure",
                    "page": p_idx,
                    "img_url": img_url,
                    "caption_html": html_mod.escape(cap),
                    "html": html_mod.escape(cap),
                    "text": cap,
                    "skim_tag": "",
                }
            )
            figures.append({"id": bid, "img_url": img_url, "caption": cap})

    # Auto-detect real abstract from parsed blocks (so local PDFs get an instant Chinese overview card!)
    detected_abstract = ""
    for i, b in enumerate(blocks[:14]):
        if b["type"] == "heading" and re.match(r"^abstract\b", b["text"].strip(), re.I):
            if i + 1 < len(blocks) and blocks[i + 1]["type"] == "paragraph":
                detected_abstract = blocks[i + 1]["text"]
                break
        if b["type"] == "paragraph" and re.match(r"^abstract[\s:—–-]+", b["text"].strip(), re.I):
            detected_abstract = re.sub(r"^abstract[\s:—–-]+", "", b["text"].strip(), flags=re.I).strip()
            break
    if not detected_abstract:
        for b in blocks[:8]:
            if b["type"] == "paragraph" and len(b["text"]) >= 160:
                detected_abstract = b["text"]
                break

    detected_title = _clean_ws(data.get("pdf_title") or "")
    if not detected_title or len(detected_title) < 6 or detected_title.lower().endswith(".pdf"):
        # Fallback: extract clean title prefix from first page opening text if it looks like a paper title
        if blocks and blocks[0]["type"] == "paragraph":
            cand = blocks[0]["text"].split("Abstract")[0].strip()
            if 15 <= len(cand) <= 160 and "http" not in cand.lower():
                detected_title = cand

    return {
        "mode": "pdfkit_local",
        "page_count": int(data.get("page_count") or len(data.get("pages", []))),
        "detected_title": detected_title[:160],
        "detected_abstract": detected_abstract[:2400],
        "sections": sections,
        "blocks": blocks,
        "figures": figures[:40],
        "references": references,
    }


def _segment_pdf_page_lines(page_txt: str) -> list[dict[str, Any]]:
    """Smart line-level PDF paragraph, heading, caption & bullet segmenter for macOS PDFKit text."""
    text = (page_txt or "").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = [ln.strip() for ln in text.split("\n")]

    # Compute typical line width (75th percentile) to detect natural short paragraph-ending lines
    non_empty_lens = sorted(len(ln) for ln in raw_lines if len(ln) >= 20)
    typical_len = non_empty_lens[int(len(non_empty_lens) * 0.75)] if non_empty_lens else 60
    short_thresh = max(24, int(typical_len * 0.84))

    heading_rx = re.compile(
        r"^(?:Abstract|ABSTRACT|Introduction|INTRODUCTION|Related Work|Background|Preliminaries|Method(?:ology)?|Experiments?|Evaluation|Results?|Discussion|Conclusion(?:s)?|References|REFERENCES|Appendix|Acknowledgments?|"
        r"(?:\d+(?:\.\d+){0,3}|[IVX]+)\.?\s+[A-Z][A-Za-z0-9\s\-:,/()&]{2,80})$"
    )
    caption_rx = re.compile(
        r"^(?:Fig\.|Figure|Table|Tab\.|Algorithm|Listing|图|表)\s*[A-Z]?\d+[a-z]?\s*(?:[:.|：—–-])",
        re.IGNORECASE,
    )
    bullet_rx = re.compile(r"^(?:\(\d+\)|[•▪●■]|(?:—|-)\s+[A-Z]|\d+\)\s+[A-Z]|[①②③④⑤])")
    page_num_rx = re.compile(r"^\d{1,3}$")
    end_punct_rx = re.compile(r"[.!?。！？:\"”\]]\s*$")

    items: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_kind = "para"  # para | caption

    def join_lines(lines: list[str]) -> str:
        out = ""
        for ln in lines:
            if not out:
                out = ln
            elif out.endswith("-") and ln and ln[0].islower():
                out = out[:-1] + ln
            elif re.search(r"[\u4e00-\u9fff]$", out) and re.match(r"^[\u4e00-\u9fff]", ln):
                out += ln
            else:
                out += " " + ln
        return _clean_ws(out)

    def flush() -> None:
        nonlocal buf, buf_kind
        if not buf:
            return
        merged = join_lines(buf)
        buf = []
        if len(merged) >= 10:
            items.append({"kind": buf_kind, "text": merged})
        buf_kind = "para"

    prev_line = ""
    for ln in raw_lines:
        if not ln:
            flush()
            prev_line = ""
            continue
        if page_num_rx.match(ln):
            continue

        # Never misclassify 4-digit years ("2023 IEEE/ACM...") or reference lines as section headings!
        is_year_line = bool(re.match(r"^(?:19|20)\d{2}\b", ln))
        # 1. Section Heading (standalone short line, no trailing period, not a year or citation)
        if not is_year_line and heading_rx.match(ln) and len(ln) <= 88 and not ln.endswith(".") and not ln.endswith("-") and not caption_rx.match(ln) and not REF_ITEM_RE.match(ln):
            flush()
            items.append({"kind": "heading", "text": ln})
            prev_line = ""
            continue

        # 2. Figure / Table Caption start
        if caption_rx.match(ln):
            flush()
            buf_kind = "caption"
            buf.append(ln)
            prev_line = ln
            continue

        # 3. Numbered / Bullet item start
        if bullet_rx.match(ln):
            flush()
            buf_kind = "para"
            buf.append(ln)
            prev_line = ln
            continue

        # 4. Short-line paragraph break (previous line ended sentence and was noticeably shorter than column width)
        if buf and prev_line and end_punct_rx.search(prev_line) and len(prev_line) <= short_thresh:
            # Also end caption blocks cleanly after a short sentence-ending line
            if buf_kind == "caption" or (ln[0].isupper() or re.match(r"^[\u4e00-\u9fff(\[]", ln)):
                flush()

        buf.append(ln)
        prev_line = ln

    flush()
    return items


def build_pdf_pages_doc(pdf_path: Path, paper_id: str, cache_dir: Path, max_pages: int = 100) -> dict[str, Any]:
    """Extract exact per-page paragraphs (XY-Cut two-column sorted + diagram-text filtered) so Left PDF Page i matches Right Translation Page i 100%."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    pid = re.sub(r"[^a-zA-Z0-9_.\-]+", "_", str(paper_id or "paper"))
    cache_file = cache_dir / f"pdfpages_{pid}.json"
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("pages") and cached.get("schema_v", 0) >= 2:
                return cached
        except Exception:
            pass

    meta = get_pdf_meta(pdf_path)
    ratio = float(meta.get("aspect_ratio") or 1.294)
    page_texts: list[str] = []

    if _use_pymupdf():
        raw_d = _extract_pdf_raw_pymupdf(pdf_path, cache_dir / "figs" / pid, max_pages=max_pages)
        total_pages = int(raw_d.get("page_count") or len(raw_d.get("pages", [])))
        page_texts = [p.get("clean_text") or "" for p in raw_d.get("pages", [])]
    elif sys.platform != "darwin":
        raise RuntimeError("非 macOS 环境请安装可选依赖：pip install pymupdf")
    else:
        # Reuse coordinate-aware PDFKit extraction so diagram-box noise is removed and two-column reading order is preserved!
        jxa = r"""
        ObjC.import('Foundation'); ObjC.import('Quartz');
        function run(argv) {
          var doc = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));
          if (!doc || doc.isNil()) return JSON.stringify({error: "Cannot open PDF"});
          var count = Number(doc.pageCount);
          var limit = Math.min(count, parseInt(argv[1] || '100', 10));
          var ratio = 1.294;
          if (count > 0) {
            var box0 = doc.pageAtIndex(0).boundsForBox($.kPDFDisplayBoxMediaBox);
            if (box0.size.width > 0 && box0.size.height > 0) ratio = box0.size.height / box0.size.width;
          }
          var pages = [];
          for (var p = 0; p < limit; p++) {
            var page = doc.pageAtIndex(p);
            var box = page.boundsForBox($.kPDFDisplayBoxMediaBox);
            var W = box.size.width, H = box.size.height;
            var txt = ObjC.unwrap(page.string) || "";
            var rawLines = txt.split("\n");
            var pos = 0, lineInfos = [];
            for (var i = 0; i < rawLines.length; i++) {
              var ln = rawLines[i], tln = ln.trim();
              if (tln.length > 0) {
                var sel = page.selectionForRange($.NSMakeRange(pos, ln.length));
                if (sel && !sel.isNil()) {
                  var r = sel.boundsForPage(page);
                  lineInfos.push({text: tln, x: r.origin.x, y: r.origin.y, w: r.size.width, h: r.size.height});
                } else {
                  lineInfos.push({text: tln, x: 0, y: 0, w: 0, h: 0});
                }
              }
              pos += ln.length + 1;
            }
            // Drop ultra-short floating diagram label fragments (e.g., axis ticks / isolated boxes) while keeping real prose/headings/captions
            var filtered = [];
            for (var i = 0; i < lineInfos.length; i++) {
              var o = lineInfos[i];
              if (o.w > 0 && o.w < 32 && o.text.length <= 5 && !/^(?:\[\d+\]|\d+\.?)$/.test(o.text)) continue;
              filtered.push(o);
            }
            pages.push({width: W, lines: filtered});
          }
          return JSON.stringify({page_count: count, aspect_ratio: Math.round(ratio * 1000) / 1000, pages: pages});
        }
        """
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa, str(pdf_path), str(max_pages)],
            capture_output=True,
            text=True,
            timeout=45,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            raise RuntimeError(proc.stderr.strip() or "PDFKit 读取页面失败")
        data = json.loads(raw)
        if data.get("error"):
            raise RuntimeError(data["error"])
        total_pages = int(data.get("page_count") or len(data.get("pages", [])))
        ratio = float(data.get("aspect_ratio") or ratio)
        for pg in data.get("pages", []):
            page_texts.append("\n".join(_xy_sort_pdf_lines(pg.get("lines") or [], float(pg.get("width") or 612))))

    pages_out: list[dict[str, Any]] = []
    blk_seq = 0
    for p_idx, page_txt in enumerate(page_texts, start=1):
        img_url = f"/api/pdf_page/{urllib.parse.quote(pid)}/{p_idx}.png"
        segs = _segment_pdf_page_lines(page_txt)
        paras: list[dict[str, Any]] = []
        page_heading = ""
        for seg in segs:
            blk_seq += 1
            kind = seg["kind"]
            p_text = seg["text"]
            is_head = kind == "heading"
            if is_head and not page_heading:
                page_heading = p_text[:60]
            if not is_head and (REF_ITEM_RE.match(p_text) or is_meta_or_author_block(p_text, block_index=blk_seq - 1)):
                kind = "meta"
            paras.append(
                {
                    "id": f"pp{p_idx}_{blk_seq}",
                    "kind": kind,
                    "is_heading": is_head,
                    "text": p_text,
                    "html": html_mod.escape(p_text),
                    "skim_tag": "" if (is_head or kind == "meta") else detect_skim_tag(p_text),
                }
            )
        pages_out.append(
            {
                "page": p_idx,
                "heading": page_heading,
                "img_url": img_url,
                "paragraphs": paras,
            }
        )

    result = {
        "schema_v": 2,
        "page_count": total_pages,
        "aspect_ratio": ratio,
        "pages": pages_out,
    }
    tmp = cache_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache_file)
    return result


def build_paper_doc(paper: dict[str, Any], pdf_path: Path | None, cache_dir: Path) -> dict[str, Any]:
    """Build or load cached structured PaperDoc for bilingual reading & AI assistance."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    pid = re.sub(r"[^a-zA-Z0-9_.\-]+", "_", str(paper.get("id", "paper")))
    cache_file = cache_dir / f"{pid}.json"
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("blocks") and cached.get("schema_v", 0) >= 8:
                return cached
        except Exception:
            pass

    doc: dict[str, Any] | None = None
    arxiv_id = str(paper.get("arxiv_id") or "").strip()

    # Tier 1: Native arXiv HTML / ar5iv (preserves MathML formulas, figures, citations!)
    if arxiv_id:
        fetched = _fetch_arxiv_html(arxiv_id)
        if fetched:
            base_url, html_body = fetched
            parser = _ArxivHTMLParser(base_url)
            parser.feed(html_body)
            if len(parser.blocks) >= 4:
                doc = {
                    "mode": "arxiv_html",
                    "source_url": base_url,
                    "sections": parser.sections,
                    "blocks": parser.blocks,
                    "figures": parser.figures[:24],
                    "references": parser.references,
                }

    # Tier 2: macOS native PDFKit text + tight figure extraction on local PDF
    if doc is None and pdf_path and pdf_path.exists() and pdf_path.stat().st_size > 1024:
        try:
            extracted = extract_pdf_with_pdfkit(pdf_path, paper_id=pid, fig_dir=cache_dir / "figs")
            if extracted.get("blocks"):
                doc = extracted
        except Exception:
            doc = None

    # Tier 3: Abstract fallback
    if doc is None:
        ab = _clean_ws(paper.get("abstract") or "")
        blocks = []
        if ab:
            blocks.append(
                {
                    "id": "b1",
                    "section_id": "sec_abstract",
                    "type": "paragraph",
                    "html": html_mod.escape(ab),
                    "text": ab,
                    "skim_tag": detect_skim_tag(ab),
                }
            )
        doc = {
            "mode": "abstract_only",
            "sections": [{"id": "sec_abstract", "block_id": "b1", "level": 2, "title": "Abstract"}] if ab else [],
            "blocks": blocks,
            "figures": [],
            "references": {},
        }

    # Compute key skim highlights, Mini-ScholarPhi glossary, 3-min Triage, AI Spec/Repro & Math/Algorithm index!
    doc["acronyms"] = extract_acronyms(doc["blocks"])
    doc["est_minutes"] = estimate_reading_minutes(doc["blocks"])
    doc["triage"] = extract_triage_bundle(paper, doc)
    doc["ai_spec"] = extract_ai_spec_sheet(paper, doc)
    doc["math_index"] = extract_math_and_algorithms(doc)
    highlights = {"goal": [], "result": [], "limit": []}
    for b in doc["blocks"]:
        tag = b.get("skim_tag")
        if tag in highlights and len(highlights[tag]) < 3:
            highlights[tag].append({"block_id": b["id"], "text": b["text"][:260]})
    doc["skim_highlights"] = highlights
    doc["schema_v"] = 8

    # Cache rich parsed documents (skip caching abstract_only if pdf might arrive later)
    if doc["mode"] != "abstract_only":
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cache_file)

    return doc
