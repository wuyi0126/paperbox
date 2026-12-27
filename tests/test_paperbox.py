"""纸阅 PaperBox v2 端到端测试（arXiv HTML 解析、公式保护双语翻译、SQLite 缓存、PDF 导入与书架）"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from ai_engine import AIEngine, shield_html, unshield_html
from paper_api import clean_pdf_paste, format_citations, unified_search
from reader_engine import (
    build_compare_matrix,
    build_paper_doc,
    detect_skim_tag,
    extract_ai_spec_sheet,
    extract_math_and_algorithms,
)
from server import PaperLibrary, make_handler


class TestPaperBoxCore(unittest.TestCase):
    def test_01_formula_shield_roundtrip(self) -> None:
        raw = 'We compute <math><mi>Q</mi><msup><mi>K</mi><mi>T</mi></msup></math> scaled by <code>sqrt(d)</code>.'
        plain, tokens = shield_html(raw)
        self.assertEqual(len(tokens), 2)
        self.assertIn("⟦T0⟧", plain)
        restored = unshield_html("我们计算 ⟦T0⟧ 并除以 ⟦T1⟧。", tokens)
        self.assertIn("<math><mi>Q</mi><msup><mi>K</mi><mi>T</mi></msup></math>", restored)
        self.assertIn("<code>sqrt(d)</code>", restored)

    def test_02_skim_tag_and_clean_paste(self) -> None:
        self.assertEqual(detect_skim_tag("Our method outperforms strong baselines by +14.2% on ImageNet."), "result")
        self.assertEqual(detect_skim_tag("In this paper, we propose a simple architecture to address long context."), "goal")
        self.assertEqual(detect_skim_tag("However, a key limitation remains in extreme memory regimes."), "limit")
        self.assertEqual(clean_pdf_paste("opti-\nmized\nmethod"), "optimized method")

    def test_03_citations_and_config_mask(self) -> None:
        c = format_citations({"title": "Attention Is All You Need", "authors": ["Ashish Vaswani"], "year": 2017, "arxiv_id": "1706.03762"})
        self.assertIn("@article{vaswani2017attention,", c["bibtex"])
        with tempfile.TemporaryDirectory() as td:
            ai = AIEngine(Path(td))
            pub = ai.save_config({"provider": "deepseek", "api_key": "sk-test123456"})
            self.assertTrue(pub["has_key"])
            self.assertEqual(pub["masked_key"], "••••3456")

    def test_03b_ai_spec_math_and_compare_matrix(self) -> None:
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

        # Paper B with vaporware code promise & shared benchmark MMLU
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


class TestPaperBoxLiveHTTP(unittest.TestCase):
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

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self._op().open(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_04_live_arxiv_html_and_bilingual_translation(self) -> None:
        # 1. Search real paper on arXiv
        sr = unified_search("1706.03762", source="arxiv", limit=2)
        self.assertGreaterEqual(len(sr["results"]), 1)
        paper = sr["results"][0]

        # 2. Parse structured doc (arXiv HTML / ar5iv with formulas & sections)
        doc_res = self._post("/api/paper/doc", {"paper": paper})
        self.assertTrue(doc_res["ok"])
        doc = doc_res["doc"]
        self.assertEqual(doc["mode"], "arxiv_html")
        self.assertGreater(len(doc["blocks"]), 15)
        self.assertGreater(len(doc["sections"]), 4)

        # 3. Translate first 2 paragraphs for free (zero API key) + verify SQLite cache
        paras = [b for b in doc["blocks"] if b["type"] == "paragraph"][:2]
        tr1 = self._post("/api/translate/batch", {"items": [{"id": b["id"], "html": b["html"]} for b in paras]})
        self.assertTrue(tr1["ok"])
        for b in paras:
            zh = tr1["translations"][b["id"]]
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh), zh)

        # Second call hits SQLite cache immediately
        tr2 = self._post("/api/translate/batch", {"items": [{"id": b["id"], "html": b["html"]} for b in paras]})
        self.assertEqual(tr1["translations"], tr2["translations"])

    def test_05_upload_pdf_and_serve(self) -> None:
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

    def test_06_compare_endpoint(self) -> None:
        p1 = self._post("/api/library/save", {"paper": {"id": "cmp_1", "title": "Paper One", "abstract": "We train Llama-3-8B on 8x H100 using FP8 on MMLU."}})["paper"]
        p2 = self._post("/api/library/save", {"paper": {"id": "cmp_2", "title": "Paper Two", "abstract": "We train Qwen2.5-7B on 8x A100 using BF16 on MMLU and GSM8K."}})["paper"]
        res = self._post("/api/library/compare", {"ids": [p1["id"], p2["id"]]})
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["matrix"]["columns"]), 2)
        self.assertIn("mmlu", res["matrix"]["shared_benchmarks"])


if __name__ == "__main__":
    unittest.main()
