"""纸阅 PaperBox v2 单元测试与本地 HTTP 联调测试（默认离线稳定运行；设 PAPERBOX_LIVE_TESTS=1 开启在线 arXiv 联调）"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from ai_engine import AIEngine, _is_translation_failed, shield_html, unshield_html
from paper_api import clean_pdf_paste, format_citations, parse_bibtex_entries, unified_search
from reader_engine import (
    _ArxivHTMLParser,
    _xy_sort_pdf_lines,
    build_compare_matrix,
    detect_skim_tag,
    extract_ai_spec_sheet,
    extract_math_and_algorithms,
)
from server import PaperLibrary, make_handler


class TestPaperBoxCore(unittest.TestCase):
    def test_01_formula_shield_and_pdf_math_roundtrip(self) -> None:
        raw = 'We compute <math><mi>Q</mi><msup><mi>K</mi><mi>T</mi></msup></math> scaled by <code>sqrt(d)</code>.'
        plain, tokens = shield_html(raw)
        self.assertEqual(len(tokens), 2)
        self.assertIn("⟦T0⟧", plain)
        restored = unshield_html("我们计算 ⟦T0⟧ 并除以 ⟦T1⟧。", tokens)
        self.assertIn("<math><mi>Q</mi><msup><mi>K</mi><mi>T</mi></msup></math>", restored)
        self.assertIn("<code>sqrt(d)</code>", restored)

        # Plain-text local PDF math shielding (Big-O, subscripts, Greek, sci notation)
        pdf_raw = "Complexity drops to O(N log N) with L_CE and θ_t at 3.5e-4 or 2.5×10^-5."
        p2, t2 = shield_html(pdf_raw)
        self.assertGreaterEqual(len(t2), 3)
        r2 = unshield_html(p2.replace("Complexity drops to", "复杂度降至"), t2)
        self.assertIn("O(N log N)", r2)
        self.assertIn("L_CE", r2)
        self.assertIn("θ_t", r2)

    def test_02_translation_cache_poison_guard(self) -> None:
        self.assertTrue(_is_translation_failed("We propose a novel distributed training framework.", "We propose a novel distributed training framework."))
        self.assertFalse(_is_translation_failed("We propose a novel distributed training framework.", "我们提出了一种新的分布式训练框架。"))
        with tempfile.TemporaryDirectory() as td:
            ai = AIEngine(Path(td))
            # Simulate MT outage returning untranslated English
            with patch("ai_engine.free_translate_batch", return_value=(["We propose a fast kernel for MoE training."], "google_free")):
                res = ai.translate_blocks([{"id": "b1", "html": "We propose a fast kernel for MoE training."}])
            self.assertEqual(res["failed_ids"], ["b1"])
            # Next call when MT recovers MUST NOT be poisoned by cached English
            with patch("ai_engine.free_translate_batch", return_value=(["我们提出了一种用于 MoE 训练的高速算子。"], "edge_free")):
                res2 = ai.translate_blocks([{"id": "b1", "html": "We propose a fast kernel for MoE training."}])
            self.assertEqual(res2["failed_ids"], [])
            self.assertIn("高速算子", res2["translations"]["b1"])

    def test_03_xy_cut_two_column_pdf_sort(self) -> None:
        # Synthetic two-column page (W=600): full-width title at y=740, left column x=40, right column x=320
        lines = [
            {"text": "Paper Full-Width Title", "x": 60, "y": 740, "w": 480, "h": 16},
            {"text": "Right-1", "x": 320, "y": 680, "w": 230, "h": 11},
            {"text": "Left-1", "x": 40, "y": 680, "w": 230, "h": 11},
            {"text": "Right-2", "x": 320, "y": 660, "w": 230, "h": 11},
            {"text": "Left-2", "x": 40, "y": 660, "w": 230, "h": 11},
            {"text": "Right-3", "x": 320, "y": 640, "w": 230, "h": 11},
            {"text": "Left-3", "x": 40, "y": 640, "w": 230, "h": 11},
            {"text": "Right-4", "x": 320, "y": 620, "w": 230, "h": 11},
            {"text": "Left-4", "x": 40, "y": 620, "w": 230, "h": 11},
        ]
        ordered = _xy_sort_pdf_lines(lines, 600.0)
        self.assertEqual(
            ordered,
            ["Paper Full-Width Title", "Left-1", "Left-2", "Left-3", "Left-4", "Right-1", "Right-2", "Right-3", "Right-4"],
        )

    def test_04_skim_tag_bibtex_and_config_mask(self) -> None:
        self.assertEqual(detect_skim_tag("Our method outperforms strong baselines by +14.2% on ImageNet."), "result")
        self.assertEqual(detect_skim_tag("In this paper, we propose a simple architecture to address long context."), "goal")
        self.assertEqual(detect_skim_tag("However, a key limitation remains in extreme memory regimes."), "limit")
        self.assertEqual(clean_pdf_paste("opti-\nmized\nmethod"), "optimized method")

        c = format_citations({"title": "Attention Is All You Need", "authors": ["Ashish Vaswani"], "year": 2017, "arxiv_id": "1706.03762"})
        self.assertIn("@article{vaswani2017attention,", c["bibtex"])

        parsed_bib = parse_bibtex_entries(c["bibtex"])
        self.assertEqual(len(parsed_bib), 1)
        self.assertEqual(parsed_bib[0]["arxiv_id"], "1706.03762")

        with tempfile.TemporaryDirectory() as td:
            ai = AIEngine(Path(td))
            pub = ai.save_config({"provider": "deepseek", "api_key": "sk-test123456", "obsidian_vault": "/tmp/vault"})
            self.assertTrue(pub["has_key"])
            self.assertEqual(pub["masked_key"], "••••3456")
            self.assertEqual(pub["obsidian_vault"], "/tmp/vault")

    def test_05_ai_spec_math_and_compare_matrix(self) -> None:
        paper_a = {"id": "p_a", "title": "FastMoE on H100", "year": 2025, "venue": "ICML"}
        doc_a = {
            "mode": "arxiv_html",
            "sections": [{"id": "s1", "block_id": "b1", "level": 2, "title": "3 Method"}],
            "triage": {
                "category": "系统 / 架构",
                "contributions": [{"block_id": "b1", "text": "We propose FP8 MoE kernel."}],
                "key_numbers": [{"block_id": "b2", "text": "Achieves +22% MFU on GSM8K and MMLU.", "deltas": ["+22%"]}],
                "limitations": [{"block_id": "b4", "text": "Limited to NVLink clusters."}],
            },
            "blocks": [
                {"id": "b1", "section_id": "s1", "type": "paragraph", "text": "We train Qwen2.5-72B on 64x H100 GPUs using Megatron-LM, FSDP, FlashAttention-3, and FP8 precision with 128k context length. Code is at https://github.com/example/fastmoe and weights at https://huggingface.co/example/fastmoe."},
                {"id": "b2", "section_id": "s1", "type": "paragraph", "text": "We use AdamW with learning rate 3e-4 and batch size 2048 for 1200 GPU hours. Our ablation study over 3 seeds shows +22% MFU on GSM8K and MMLU."},
                {"id": "b3", "section_id": "s1", "type": "equation", "html": "<math><mi>L</mi><mo>=</mo><mo>-</mo><mo>log</mo><mi>p</mi></math>", "text": "L = -log p(y|x) (1)"},
                {"id": "b4", "section_id": "s1", "type": "paragraph", "text": "where L denotes the cross-entropy loss over tokens and p is the normalized policy probability."},
            ],
        }
        spec_a = extract_ai_spec_sheet(paper_a, doc_a)
        doc_a["ai_spec"] = spec_a
        self.assertTrue(any("H100" in x["val"] for x in spec_a["hardware"]))
        self.assertTrue(any("FP8" in x["val"] for x in spec_a["precision"]))
        self.assertEqual(spec_a["artifacts"]["status"], "open_code_and_weights")
        self.assertEqual(spec_a["repro_audit"]["passed"], 6)

        math_a = extract_math_and_algorithms(doc_a)
        self.assertEqual(len(math_a["equations"]), 1)
        self.assertEqual(math_a["equations"][0]["role"], "loss")
        self.assertGreaterEqual(len(math_a["equations"][0]["symbol_ctx"]), 1)
        self.assertGreaterEqual(len(math_a["symbols"]), 1)

        paper_b = {"id": "p_b", "title": "LiteAttn", "year": 2025, "venue": "NeurIPS"}
        doc_b = {
            "mode": "pdfkit_local",
            "sections": [],
            "triage": {"category": "算法 / 实证方法", "contributions": [], "key_numbers": [], "limitations": []},
            "blocks": [
                {"id": "b1", "section_id": "s1", "type": "paragraph", "text": "We evaluate Llama-3-8B on 8x A100 GPUs in BF16 on MMLU and HumanEval. Code will be released upon acceptance."}
            ],
        }
        doc_b["ai_spec"] = extract_ai_spec_sheet(paper_b, doc_b)
        self.assertEqual(doc_b["ai_spec"]["artifacts"]["status"], "promised")
        self.assertEqual(doc_b["ai_spec"]["repro_audit"]["checks"][0]["state"], "warn")

        matrix = build_compare_matrix([(paper_a, doc_a), (paper_b, doc_b)])
        self.assertEqual(len(matrix["columns"]), 2)
        self.assertIn("mmlu", matrix["shared_benchmarks"])
        self.assertIn("| **评测基准** |", matrix["markdown"])

    def test_05b_arxiv_svg_object_figures(self) -> None:
        html_doc = '''
        <article class="ltx_document">
          <figure id="S1.F1" class="ltx_figure">
            <object type="image/svg+xml" data="2611.11558v1/fig1.svg" width="476" height="263"></object>
            <figcaption class="ltx_caption">Figure 1: Method overview.</figcaption>
          </figure>
        </article>
        '''
        parser = _ArxivHTMLParser("https://arxiv.org/html/2611.11558")
        parser.feed(html_doc)
        self.assertEqual(len(parser.figures), 1)
        self.assertIn("/api/proxy_img?url=", parser.figures[0]["img_url"])
        self.assertIn("fig1.svg", parser.figures[0]["img_url"])


class TestPaperBoxHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.td = tempfile.TemporaryDirectory()
        td_p = Path(cls.td.name)
        cls.lib = PaperLibrary(td_p / "lib.json", td_p / "pdfs")
        cls.ai = AIEngine(td_p)
        cls.doc_dir = td_p / "docs"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.lib, cls.ai, cls.doc_dir))
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.td.cleanup()

    def _op(self):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _get(self, path: str) -> dict:
        with self._op().open(f"{self.base}{path}", timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self._op().open(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_06_upload_pdf_and_serve(self) -> None:
        fake_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n" + b"0" * 1200
        req = urllib.request.Request(
            f"{self.base}/api/library/upload?filename=Local_Paper.pdf",
            data=fake_pdf,
            headers={"Content-Type": "application/pdf"},
            method="POST",
        )
        with self._op().open(req, timeout=5) as r:
            res = json.loads(r.read().decode("utf-8"))
        self.assertTrue(res["ok"])
        with self._op().open(f"{self.base}/api/pdf/{res['paper']['id']}", timeout=5) as r:
            self.assertEqual(r.status, 200)

    def test_07_compare_fts5_bib_and_obsidian_sync(self) -> None:
        # 1. Import via BibTeX
        bib = """
        @article{demo2025fp8,
          title={FP8 Scaling for Distributed MoE},
          author={Alice Chen and Bob Lin},
          journal={ICML},
          year={2025},
          abstract={We analyze FP8 scaling factor stability on 64x H100 GPUs evaluated on MMLU.}
        }
        """
        imp = self._post("/api/library/import_bib", {"bibtex": bib, "folder_name": "Zotero导入"})
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["count"], 1)
        p1 = imp["papers"][0]

        p2 = self._post(
            "/api/library/save",
            {"paper": {"id": "cmp_2", "title": "Paper Two", "abstract": "We train Qwen2.5-7B on 8x A100 using BF16 on MMLU and GSM8K."}},
        )["paper"]
        self._post("/api/paper/doc", {"paper": p2})

        # 2. Full-library FTS5 search
        sr = self._get("/api/library/search?q=" + urllib.parse.quote("FP8 scaling"))
        self.assertTrue(sr["ok"])
        self.assertTrue(any(h["paper_id"] == p1["id"] for h in sr["hits"]))

        # 3. Cross-paper Q&A (zero-key prompt pack)
        qa = self._post("/api/ai/ask_library", {"question": "FP8 scaling vs BF16", "ids": [p1["id"], p2["id"]]})
        self.assertTrue(qa["ok"])
        self.assertTrue(qa.get("needs_key"))
        self.assertIn("FP8", qa.get("prompt_pack", ""))

        # 4. Compare matrix
        res = self._post("/api/library/compare", {"ids": [p1["id"], p2["id"]]})
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["matrix"]["columns"]), 2)
        self.assertIn("mmlu", res["matrix"]["shared_benchmarks"])

        # 5. Obsidian Vault sync
        with tempfile.TemporaryDirectory() as vdir:
            sync = self._post(
                "/api/library/sync_obsidian",
                {"id": p1["id"], "vault_path": vdir, "markdown": "---\ntitle: test\n---\n# Note"},
            )
            self.assertTrue(sync["ok"])
            self.assertTrue(Path(sync["path"]).exists())

    @unittest.skipUnless(os.environ.get("PAPERBOX_LIVE_TESTS") == "1", "Set PAPERBOX_LIVE_TESTS=1 for online arXiv & MT check")
    def test_08_live_arxiv_html_and_bilingual_translation(self) -> None:
        sr = unified_search("1706.03762", source="arxiv", limit=2)
        self.assertGreaterEqual(len(sr["results"]), 1)
        paper = sr["results"][0]

        doc_res = self._post("/api/paper/doc", {"paper": paper})
        self.assertTrue(doc_res["ok"])
        doc = doc_res["doc"]
        self.assertEqual(doc["mode"], "arxiv_html")
        self.assertGreater(len(doc["blocks"]), 15)

        paras = [b for b in doc["blocks"] if b["type"] == "paragraph"][:2]
        tr1 = self._post("/api/translate/batch", {"items": [{"id": b["id"], "html": b["html"]} for b in paras]})
        self.assertTrue(tr1["ok"])
        for b in paras:
            zh = tr1["translations"][b["id"]]
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh), zh)


if __name__ == "__main__":
    unittest.main()
