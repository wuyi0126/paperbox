#!/usr/bin/env python3
"""纸阅 PaperBox v2 — 找论文 · 沉浸式双语精读 · AI 伴读本地服务器（纯 Python 3 标准库）"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

APP_ROOT = Path(__file__).resolve().parent
STATIC_DIR = APP_ROOT / "static"
LIB_DIR = APP_ROOT / "library"
PDF_DIR = LIB_DIR / "pdfs"
DOC_DIR = LIB_DIR / "docs"
DB_FILE = LIB_DIR / "library.json"

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from ai_engine import AIEngine
from paper_api import (
    _make_paper_id,
    _urlopen_resilient,
    clean_pdf_paste,
    download_pdf,
    fetch_citation_lineage,
    fetch_daily_papers,
    format_citations,
    inspect_github_repo,
    parse_bibtex_entries,
    unified_search,
)
from reader_engine import build_compare_matrix, build_paper_doc, build_pdf_pages_doc, get_pdf_meta, render_pdf_page_png


def _reveal_in_file_manager(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    elif sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])


def _safe_id(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.\-]+", "_", raw).strip("_")[:80] or "paper"


class PaperLibrary:
    def __init__(self, db_path: Path, pdf_dir: Path) -> None:
        self.db_path = db_path
        self.pdf_dir = pdf_dir
        self._lock = threading.Lock()
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            self._write({"papers": {}, "folders": []})

    def _read(self) -> dict:
        try:
            d = json.loads(self.db_path.read_text(encoding="utf-8"))
            d.setdefault("papers", {})
            d.setdefault("folders", [])
            return d
        except Exception:
            return {"papers": {}, "folders": []}

    def list_folders(self) -> list[dict]:
        with self._lock:
            return list(self._read().get("folders", []))

    def create_folder(self, name: str) -> dict:
        clean = re.sub(r"\s+", " ", (name or "")).strip()[:40]
        if not clean:
            raise ValueError("文件夹名称不能为空")
        with self._lock:
            data = self._read()
            folders = data.setdefault("folders", [])
            for f in folders:
                if f["name"] == clean:
                    return f
            fid = f"fld_{_make_paper_id(clean + str(time.time()))[:8]}"
            entry = {"id": fid, "name": clean, "created_at": datetime.now().isoformat(timespec="seconds")}
            folders.append(entry)
            self._write(data)
            return entry

    def rename_folder(self, fid: str, new_name: str) -> dict | None:
        clean = re.sub(r"\s+", " ", (new_name or "")).strip()[:40]
        if not clean:
            return None
        with self._lock:
            data = self._read()
            for f in data.get("folders", []):
                if f["id"] == fid:
                    f["name"] = clean
                    self._write(data)
                    return f
        return None

    def delete_folder(self, fid: str) -> bool:
        with self._lock:
            data = self._read()
            folders = data.get("folders", [])
            new_folders = [f for f in folders if f["id"] != fid]
            if len(new_folders) == len(folders):
                return False
            data["folders"] = new_folders
            # Move papers in deleted folder back to uncategorized ("")
            for p in data.get("papers", {}).values():
                if p.get("folder_id") == fid:
                    p["folder_id"] = ""
            self._write(data)
            return True

    def _write(self, data: dict) -> None:
        tmp = self.db_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.db_path)

    def _enrich(self, item: dict) -> dict:
        pid = _safe_id(item["id"])
        pdf_file = self.pdf_dir / f"{pid}.pdf"
        item["local_pdf"] = pdf_file.exists() and pdf_file.stat().st_size > 1024
        item["local_pdf_path"] = str(pdf_file) if item["local_pdf"] else ""
        if "citations_fmt" not in item:
            item["citations_fmt"] = format_citations(item)
        return item

    def list_papers(self) -> list[dict]:
        with self._lock:
            items = list(self._read().get("papers", {}).values())
        items = [self._enrich(it) for it in items]
        items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return items

    def get(self, paper_id: str) -> dict | None:
        pid = _safe_id(paper_id)
        with self._lock:
            p = self._read().get("papers", {}).get(pid)
        return self._enrich(dict(p)) if p else None

    def upsert(self, paper: dict) -> dict:
        pid = _safe_id(str(paper.get("id") or _make_paper_id(paper.get("title", str(time.time())))))
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            data = self._read()
            papers = data.setdefault("papers", {})
            cur = papers.get(pid, {})
            # Preserve existing rich title in library if incoming payload only has a short/fallback title
            cur_title = cur.get("title") or ""
            in_title = paper.get("title") or ""
            best_title = cur_title if (cur_title and cur_title != "Local Paper" and (not in_title or in_title == "Local Paper")) else (in_title or cur_title or "未命名论文")
            merged = {
                "id": pid,
                "source": paper.get("source", cur.get("source", "本地导入")),
                "arxiv_id": paper.get("arxiv_id", cur.get("arxiv_id", "")),
                "doi": paper.get("doi", cur.get("doi", "")),
                "title": best_title,
                "authors": paper.get("authors", cur.get("authors", [])),
                "year": paper.get("year", cur.get("year")),
                "published": paper.get("published", cur.get("published", "")),
                "venue": paper.get("venue", cur.get("venue", "")),
                "citations": paper.get("citations", cur.get("citations")),
                "abstract": paper.get("abstract", cur.get("abstract", "")),
                "url": paper.get("url", cur.get("url", "")),
                "pdf_url": paper.get("pdf_url", cur.get("pdf_url", "")),
                "has_pdf": bool(paper.get("has_pdf", cur.get("has_pdf", False))),
                "status": paper.get("status", cur.get("status", "todo")),
                "folder_id": paper.get("folder_id", cur.get("folder_id", "")),
                "starred": bool(paper.get("starred", cur.get("starred", False))),
                "tags": paper.get("tags", cur.get("tags", [])),
                "notes": paper.get("notes", cur.get("notes", "")),
                "added_at": cur.get("added_at", now),
                "updated_at": now,
            }
            merged["citations_fmt"] = format_citations(merged)
            papers[pid] = merged
            self._write(data)
        return self._enrich(merged)

    def patch(self, paper_id: str, updates: dict) -> dict | None:
        pid = _safe_id(paper_id)
        with self._lock:
            data = self._read()
            papers = data.setdefault("papers", {})
            cur = papers.get(pid)
            if not cur:
                return None
            for k in ("status", "folder_id", "starred", "tags", "notes", "title", "venue", "year", "abstract"):
                if k in updates:
                    cur[k] = updates[k]
            cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
            cur["citations_fmt"] = format_citations(cur)
            self._write(data)
            res = dict(cur)
        return self._enrich(res)

    def delete(self, paper_id: str, remove_pdf: bool = True) -> bool:
        pid = _safe_id(paper_id)
        with self._lock:
            data = self._read()
            papers = data.get("papers", {})
            if pid not in papers:
                return False
            del papers[pid]
            self._write(data)
        if remove_pdf:
            pdf_file = self.pdf_dir / f"{pid}.pdf"
            if pdf_file.exists():
                pdf_file.unlink()
            doc_file = DOC_DIR / f"{pid}.json"
            if doc_file.exists():
                doc_file.unlink()
        return True

    def pdf_path(self, paper_id: str) -> Path:
        return self.pdf_dir / f"{_safe_id(paper_id)}.pdf"


def make_handler(lib: PaperLibrary, ai: AIEngine, doc_dir: Path = DOC_DIR):
    class PaperHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            if os.environ.get("PAPERBOX_VERBOSE"):
                super().log_message(fmt, *args)

        def _send_json(self, payload: dict, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path, inline_pdf: bool = False, download_name: str = "") -> None:
            if not path.exists() or not path.is_file():
                self._send_json({"error": "文件不存在"}, 404)
                return
            ctype, _ = mimetypes.guess_type(str(path))
            ctype = "application/pdf" if (inline_pdf or download_name) else (ctype or "application/octet-stream")
            size = path.stat().st_size
            range_hdr = self.headers.get("Range")
            disp = ""
            if download_name:
                safe_dl = re.sub(r'[\\/:*?"<>|\r\n]+', "_", download_name).strip()[:80] or path.stem
                if not safe_dl.lower().endswith(".pdf"):
                    safe_dl += ".pdf"
                disp = f"attachment; filename*=UTF-8''{urllib.parse.quote(safe_dl)}"
            elif inline_pdf:
                disp = f'inline; filename="{path.name}"'

            if range_hdr and range_hdr.startswith("bytes="):
                rng = range_hdr.replace("bytes=", "").split(",")[0].strip()
                parts = rng.split("-")
                start = int(parts[0]) if parts[0] else 0
                end = int(parts[1]) if len(parts) > 1 and parts[1] else size - 1
                end = min(end, size - 1)
                if start > end or start >= size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                length = end - start + 1
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                if disp:
                    self.send_header("Content-Disposition", disp)
                self.end_headers()
                with path.open("rb") as fh:
                    fh.seek(start)
                    rem = length
                    while rem > 0:
                        chunk = fh.read(min(65536, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            if disp:
                self.send_header("Content-Disposition", disp)
            if path.suffix.lower() in (".html", ".js", ".css"):
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _read_json(self) -> dict:
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n <= 0:
                return {}
            return json.loads(self.rfile.read(min(n, 5_000_000)).decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html")
                return
            if path.startswith("/static/"):
                rel = unquote(path[len("/static/"):])
                target = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() not in target.parents:
                    self._send_json({"error": "Forbidden"}, 403)
                    return
                self._send_file(target)
                return

            if path == "/api/health":
                self._send_json({"ok": True, "app": "PaperBox v2"})
                return

            if path == "/api/config":
                self._send_json(ai.public_config())
                return

            if path == "/api/search":
                q = qs.get("q", [""])[0]
                source = qs.get("source", ["all"])[0]
                sort = qs.get("sort", ["relevance"])[0]
                years_s = qs.get("years", [""])[0]
                years = int(years_s) if years_s.isdigit() else None
                res = unified_search(q, source=source, sort=sort, years=years, limit=18)
                saved_ids = {p["id"]: p for p in lib.list_papers()}
                for item in res["results"]:
                    sid = _safe_id(item["id"])
                    if sid in saved_ids:
                        item["in_library"] = True
                        item["local_pdf"] = saved_ids[sid]["local_pdf"]
                        item["status"] = saved_ids[sid]["status"]
                        item["starred"] = saved_ids[sid]["starred"]
                    else:
                        item["in_library"] = False
                        item["local_pdf"] = False
                self._send_json(res)
                return

            if path == "/api/library":
                self._send_json({"papers": lib.list_papers(), "folders": lib.list_folders()})
                return

            if path == "/api/radar/daily":
                date_s = qs.get("date", [""])[0].strip()
                ckey = f"hf_daily:{date_s or 'today'}"
                cached = ai.kv_get(ckey)
                if cached is None:
                    try:
                        cached = fetch_daily_papers(date_str=date_s, limit=20)
                        if cached:
                            ai.kv_set(ckey, cached, ttl_seconds=3600)
                    except Exception as exc:
                        self._send_json({"ok": False, "papers": [], "error": str(exc)}, 502)
                        return
                saved_ids = {p["id"]: p for p in lib.list_papers()}
                enriched = []
                for item in cached:
                    it = dict(item)
                    sid = _safe_id(it["id"])
                    it["in_library"] = sid in saved_ids
                    it["local_pdf"] = bool(saved_ids[sid]["local_pdf"]) if sid in saved_ids else False
                    enriched.append(it)
                self._send_json({"ok": True, "papers": enriched})
                return

            if path == "/api/library/search":
                q = qs.get("q", [""])[0].strip()
                if not q:
                    self._send_json({"ok": True, "hits": []})
                    return
                hits = ai.search_library_fts(q, limit=28)
                self._send_json({"ok": True, "hits": hits})
                return

            if path.startswith("/api/pdf/meta/"):
                pid = _safe_id(unquote(path[len("/api/pdf/meta/"):]).strip("/"))
                pdf_file = lib.pdf_path(pid)
                if not pdf_file.exists():
                    self._send_json({"ok": False, "page_count": 0, "aspect_ratio": 1.294}, 404)
                    return
                meta = get_pdf_meta(pdf_file)
                self._send_json({"ok": True, **meta})
                return

            if path.startswith("/api/pdf/"):
                pid = _safe_id(unquote(path[len("/api/pdf/"):]).strip("/"))
                dl_flag = qs.get("download", ["0"])[0] == "1"
                dl_name = ""
                if dl_flag:
                    p_rec = lib.get(pid)
                    dl_name = (p_rec.get("title") if p_rec else pid) or pid
                self._send_file(lib.pdf_path(pid), inline_pdf=not dl_flag, download_name=dl_name)
                return

            if path.startswith("/api/pdf_fig/"):
                parts = unquote(path[len("/api/pdf_fig/"):]).strip("/").split("/")
                if len(parts) != 2 or not parts[1].endswith(".png"):
                    self._send_json({"error": "Invalid figure path"}, 400)
                    return
                pid = _safe_id(parts[0])
                fname = Path(parts[1]).name
                target = (doc_dir / "figs" / pid / fname).resolve()
                if (doc_dir / "figs").resolve() not in target.parents:
                    self._send_json({"error": "Forbidden"}, 403)
                    return
                self._send_file(target)
                return

            if path.startswith("/api/pdf_page/"):
                # /api/pdf_page/<pid>/<page>.png
                parts = unquote(path[len("/api/pdf_page/"):]).strip("/").split("/")
                if len(parts) != 2 or not parts[1].endswith(".png"):
                    self._send_json({"error": "Invalid page request"}, 400)
                    return
                pid = _safe_id(parts[0])
                pnum_s = parts[1][:-4]
                if not pnum_s.isdigit():
                    self._send_json({"error": "Invalid page number"}, 400)
                    return
                pdf_file = lib.pdf_path(pid)
                if not pdf_file.exists():
                    self._send_json({"error": "PDF not found"}, 404)
                    return
                out_png = doc_dir / "pages" / pid / f"p{int(pnum_s)}.png"
                try:
                    render_pdf_page_png(pdf_file, int(pnum_s), out_png)
                    self._send_file(out_png)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 500)
                return

            # Safe image proxy for arXiv / ar5iv figures
            if path == "/api/proxy_img":
                img_url = qs.get("url", [""])[0]
                u = urlparse(img_url)
                if u.scheme not in ("http", "https") or not any(
                    u.netloc.endswith(d) for d in ("arxiv.org", "ar5iv.org", "labs.arxiv.org")
                ):
                    self._send_json({"error": "Disallowed image host"}, 403)
                    return
                try:
                    req = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"})
                    with _urlopen_resilient(req, timeout=15) as resp:
                        data = resp.read()
                        ctype = resp.headers.get("Content-Type") or ("image/svg+xml" if img_url.lower().endswith(".svg") else "image/png")
                    if img_url.lower().endswith(".svg") and "svg" not in ctype.lower():
                        ctype = "image/svg+xml"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 502)
                return

            self._send_json({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/library/upload":
                qs = parse_qs(parsed.query)
                filename = unquote(qs.get("filename", ["paper.pdf"])[0])
                attach_id = qs.get("attach_id", [""])[0].strip()
                folder_id = qs.get("folder_id", [""])[0].strip()
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n <= 0 or n > 120_000_000:
                    self._send_json({"error": "PDF 大小无效（上限 120MB）"}, 400)
                    return
                data = self.rfile.read(n)
                if not data.startswith(b"%PDF"):
                    self._send_json({"error": "上传的文件不是有效 PDF"}, 400)
                    return
                if attach_id and lib.get(attach_id):
                    pid = _safe_id(attach_id)
                    lib.pdf_path(pid).write_bytes(data)
                    df = doc_dir / f"{pid}.json"
                    if df.exists():
                        df.unlink()
                    updated = lib.patch(pid, {"status": "reading"})
                    self._send_json({"ok": True, "paper": updated})
                    return

                clean_title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or "本地论文"
                pid = f"local_{_make_paper_id(filename + str(len(data)))}"
                lib.pdf_path(pid).write_bytes(data)
                saved = lib.upsert(
                    {
                        "id": pid,
                        "source": "本地 PDF",
                        "title": clean_title,
                        "authors": [],
                        "year": datetime.now().year,
                        "published": datetime.now().strftime("%Y-%m-%d"),
                        "venue": "本地导入",
                        "folder_id": folder_id,
                        "has_pdf": True,
                        "status": "todo",
                    }
                )
                self._send_json({"ok": True, "paper": saved})
                return

            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"error": f"JSON 解析错误: {exc}"}, 400)
                return

            if path == "/api/config":
                self._send_json({"ok": True, "config": ai.save_config(body)})
                return

            if path == "/api/library/save":
                saved = lib.upsert(body.get("paper") or body)
                self._send_json({"ok": True, "paper": saved})
                return

            if path == "/api/library/update":
                updated = lib.patch(str(body.get("id", "")), body.get("updates", {}))
                if not updated:
                    self._send_json({"error": "论文不在书架中"}, 404)
                    return
                # Refresh metadata/notes in FTS5 index if cached doc exists
                df = doc_dir / f"{_safe_id(updated['id'])}.json"
                if df.exists():
                    try:
                        ai.index_paper_doc(updated, json.loads(df.read_text(encoding="utf-8")))
                    except Exception:
                        pass
                else:
                    ai.index_paper_doc(updated, {})
                self._send_json({"ok": True, "paper": updated})
                return

            if path == "/api/library/delete":
                pid_del = str(body.get("id", ""))
                ok = lib.delete(pid_del, remove_pdf=True)
                if ok:
                    ai.delete_paper_index(_safe_id(pid_del))
                self._send_json({"ok": ok})
                return

            if path == "/api/library/import_bib":
                bib_text = str(body.get("bibtex") or "")
                folder_id = str(body.get("folder_id") or "")
                folder_name = str(body.get("folder_name") or "").strip()
                if folder_name and not folder_id:
                    try:
                        folder_id = lib.create_folder(folder_name)["id"]
                    except Exception:
                        pass
                entries = parse_bibtex_entries(bib_text)
                if not entries:
                    self._send_json({"ok": False, "error": "未解析到有效的 BibTeX 条目"}, 400)
                    return
                imported = []
                for ent in entries[:200]:
                    if folder_id:
                        ent["folder_id"] = folder_id
                    saved = lib.upsert(ent)
                    ai.index_paper_doc(saved, {})
                    imported.append(saved)
                self._send_json({"ok": True, "count": len(imported), "folder_id": folder_id, "papers": imported})
                return

            if path == "/api/library/sync_obsidian":
                pid = str(body.get("id") or "")
                paper = lib.get(pid)
                if not paper:
                    self._send_json({"ok": False, "error": "找不到论文"}, 404)
                    return
                vault_dir_s = str(body.get("vault_path") or ai.get_config().get("obsidian_vault") or "").strip()
                if not vault_dir_s:
                    self._send_json({"ok": False, "error": "请先在右上角「AI / 同步设置」中填写本地 Obsidian Vault 路径"}, 400)
                    return
                vault_dir = Path(vault_dir_s).expanduser().resolve()
                if not vault_dir.exists() or not vault_dir.is_dir():
                    self._send_json({"ok": False, "error": f"Obsidian 目录不存在：{vault_dir}"}, 400)
                    return
                out_dir = vault_dir / "PaperBox"
                out_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", paper.get("title") or pid).strip()[:80] or pid
                md_path = out_dir / f"{safe_name}.md"
                md_content = str(body.get("markdown") or "")
                if not md_content:
                    self._send_json({"ok": False, "error": "Markdown 内容为空"}, 400)
                    return
                tmp_md = md_path.with_suffix(".tmp")
                tmp_md.write_text(md_content, encoding="utf-8")
                tmp_md.replace(md_path)
                self._send_json({"ok": True, "path": str(md_path)})
                return

            if path == "/api/paper/lineage":
                paper = body.get("paper") or lib.get(str(body.get("id") or ""))
                if not paper:
                    self._send_json({"ok": False, "error": "缺少论文信息"}, 400)
                    return
                ckey = f"lineage:{_safe_id(paper.get('id') or paper.get('title', ''))}"
                cached = ai.kv_get(ckey)
                if cached is None or body.get("force"):
                    try:
                        cached = fetch_citation_lineage(paper)
                        ai.kv_set(ckey, cached, ttl_seconds=86400)
                    except Exception as exc:
                        self._send_json({"ok": False, "error": str(exc)}, 502)
                        return
                saved_ids = {p["id"] for p in lib.list_papers()}
                for group in ("prior", "citing_top", "citing_recent"):
                    for item in cached.get(group) or []:
                        item["in_library"] = _safe_id(item["id"]) in saved_ids
                self._send_json({"ok": True, **cached})
                return

            if path == "/api/paper/repo_health":
                urls = body.get("urls") or []
                results = []
                for u in urls[:4]:
                    ckey = f"gh_repo:{u}"
                    info = ai.kv_get(ckey)
                    if info is None:
                        info = inspect_github_repo(str(u))
                        if info.get("ok"):
                            ai.kv_set(ckey, info, ttl_seconds=86400)
                    results.append(info)
                self._send_json({"ok": True, "repos": results})
                return

            if path == "/api/folders/create":
                try:
                    f = lib.create_folder(str(body.get("name", "")))
                    self._send_json({"ok": True, "folder": f, "folders": lib.list_folders()})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/folders/rename":
                f = lib.rename_folder(str(body.get("id", "")), str(body.get("name", "")))
                self._send_json({"ok": bool(f), "folder": f, "folders": lib.list_folders()})
                return

            if path == "/api/folders/delete":
                ok = lib.delete_folder(str(body.get("id", "")))
                self._send_json({"ok": ok, "folders": lib.list_folders()})
                return

            if path == "/api/pdf/fetch":
                paper = body.get("paper") or {}
                saved = lib.upsert(paper)
                pdf_url = saved.get("pdf_url") or ""
                dest = lib.pdf_path(saved["id"])
                if dest.exists() and dest.stat().st_size > 1024:
                    self._send_json({"ok": True, "cached": True, "paper": lib.get(saved["id"])})
                    return
                if not pdf_url:
                    self._send_json({"ok": False, "error": "该论文暂无公开 PDF 链接，可拖入本地 PDF"}, 400)
                    return
                try:
                    info = download_pdf(pdf_url, dest)
                    if saved.get("status") == "todo":
                        lib.patch(saved["id"], {"status": "reading"})
                    self._send_json({"ok": True, **info, "paper": lib.get(saved["id"])})
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"PDF 下载失败：{exc}"}, 502)
                return

            # Page-locked exact PDF + per-page paragraphs for content-identical 左图右译 mode
            if path == "/api/paper/pdf_pages":
                paper = body.get("paper") or {}
                saved = lib.upsert(paper)
                pdf_file = lib.pdf_path(saved["id"])
                if not pdf_file.exists() and saved.get("pdf_url"):
                    try:
                        download_pdf(saved["pdf_url"], pdf_file)
                    except Exception as exc:
                        self._send_json({"ok": False, "error": f"PDF 下载失败：{exc}"}, 502)
                        return
                if not pdf_file.exists():
                    self._send_json({"ok": False, "error": "该论文暂无本地 PDF，可拖入本地 PDF 使用左图右译"}, 400)
                    return
                try:
                    pages_doc = build_pdf_pages_doc(pdf_file, saved["id"], doc_dir)
                    self._send_json({"ok": True, "paper": lib.get(saved["id"]), "pages_doc": pages_doc})
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"解析 PDF 页面失败：{exc}"}, 500)
                return

            # Parse structured PaperDoc for bilingual assisted reading (arXiv HTML -> PDFKit -> Abstract)
            if path == "/api/paper/doc":
                paper = body.get("paper") or {}
                saved = lib.upsert(paper)
                pdf_file = lib.pdf_path(saved["id"])
                # If non-arXiv paper has a PDF URL and not cached yet, fetch PDF first so PDFKit can extract full text!
                if not saved.get("arxiv_id") and not pdf_file.exists() and saved.get("pdf_url"):
                    try:
                        download_pdf(saved["pdf_url"], pdf_file)
                    except Exception:
                        pass
                doc = build_paper_doc(saved, pdf_file if pdf_file.exists() else None, doc_dir)
                # Backfill detected abstract / title for local imported PDFs!
                patch_meta = {}
                if not saved.get("abstract") and doc.get("detected_abstract"):
                    patch_meta["abstract"] = doc["detected_abstract"]
                if (
                    saved.get("source") == "本地 PDF"
                    and doc.get("detected_title")
                    and len(saved.get("title") or "") < 20
                ):
                    patch_meta["title"] = doc["detected_title"]
                if patch_meta:
                    lib.patch(saved["id"], patch_meta)
                fresh_paper = lib.get(saved["id"]) or saved
                try:
                    ai.index_paper_doc(fresh_paper, doc)
                except Exception:
                    pass
                cached_brief = ai.get_cached_brief(saved["id"])
                self._send_json(
                    {
                        "ok": True,
                        "paper": fresh_paper,
                        "doc": doc,
                        "ai_brief": cached_brief,
                    }
                )
                return

            if path == "/api/translate/batch":
                items = body.get("items") or []
                prefer_llm = body.get("prefer_llm")
                glossary = body.get("glossary")
                paper_id = str(body.get("paper_id") or "")
                paper_title = str(body.get("paper_title") or "")
                force = bool(body.get("force"))
                res = ai.translate_blocks(
                    items[:16],
                    prefer_llm=prefer_llm,
                    glossary=glossary,
                    paper_title=paper_title,
                    force=force,
                )
                if paper_id and res.get("translations"):
                    try:
                        ai.index_paper_translations(paper_id, paper_title, res["translations"])
                    except Exception:
                        pass
                self._send_json({"ok": True, **res})
                return

            if path == "/api/translate/quick":
                text = str(body.get("text", "")).strip()
                if not text:
                    self._send_json({"ok": True, "translated": ""})
                    return
                self._send_json({"ok": True, **ai.translate_text_quick(text)})
                return

            if path == "/api/ai/brief":
                pid = str(body.get("id", ""))
                paper = lib.get(pid) or body.get("paper")
                if not paper:
                    self._send_json({"ok": False, "error": "找不到论文"}, 404)
                    return
                pdf_file = lib.pdf_path(paper["id"])
                doc = build_paper_doc(paper, pdf_file if pdf_file.exists() else None, doc_dir)
                try:
                    res = ai.generate_ai_brief(paper, doc, force=bool(body.get("force")))
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/ai/ask":
                pid = str(body.get("id", ""))
                question = str(body.get("question", "")).strip()
                paper = lib.get(pid) or body.get("paper")
                if not paper or not question:
                    self._send_json({"ok": False, "error": "缺少论文或问题"}, 400)
                    return
                pdf_file = lib.pdf_path(paper["id"])
                doc = build_paper_doc(paper, pdf_file if pdf_file.exists() else None, doc_dir)
                try:
                    res = ai.ask_paper(paper, doc, question, history=body.get("history") or [])
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/ai/explain":
                pid = str(body.get("id", ""))
                selection = str(body.get("selection", "")).strip()
                context = str(body.get("context", ""))
                mode = str(body.get("mode", "general"))
                paper = lib.get(pid) or body.get("paper") or {}
                if not selection:
                    self._send_json({"ok": False, "error": "请先选中文字"}, 400)
                    return
                try:
                    res = ai.explain_selection(paper, selection, context, mode=mode)
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/ai/audit":
                pid = str(body.get("id", ""))
                paper = lib.get(pid) or body.get("paper")
                if not paper:
                    self._send_json({"ok": False, "error": "找不到论文"}, 404)
                    return
                pdf_file = lib.pdf_path(paper["id"])
                doc = build_paper_doc(paper, pdf_file if pdf_file.exists() else None, doc_dir)
                try:
                    res = ai.generate_ai_audit(paper, doc, force=bool(body.get("force")))
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/library/compare":
                ids = body.get("ids") or []
                if len(ids) < 2 or len(ids) > 4:
                    self._send_json({"ok": False, "error": "请选择 2 到 4 篇论文进行对比"}, 400)
                    return
                pairs = []
                for pid in ids:
                    p = lib.get(str(pid))
                    if not p:
                        continue
                    pf = lib.pdf_path(p["id"])
                    d = build_paper_doc(p, pf if pf.exists() else None, doc_dir)
                    pairs.append((p, d))
                if len(pairs) < 2:
                    self._send_json({"ok": False, "error": "有效论文不足 2 篇"}, 400)
                    return
                matrix = build_compare_matrix(pairs)
                self._send_json({"ok": True, "matrix": matrix})
                return

            if path == "/api/ai/compare":
                ids = body.get("ids") or []
                pairs = []
                for pid in ids[:4]:
                    p = lib.get(str(pid))
                    if not p:
                        continue
                    pf = lib.pdf_path(p["id"])
                    d = build_paper_doc(p, pf if pf.exists() else None, doc_dir)
                    pairs.append((p, d))
                if len(pairs) < 2:
                    self._send_json({"ok": False, "error": "请选择 2 到 4 篇论文"}, 400)
                    return
                matrix = build_compare_matrix(pairs)
                try:
                    res = ai.compare_papers(matrix, force=bool(body.get("force")))
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/ai/ask_library":
                question = str(body.get("question") or "").strip()
                ids = body.get("ids") or None
                if not question:
                    self._send_json({"ok": False, "error": "请输入问题"}, 400)
                    return
                try:
                    res = ai.ask_library(question, lib.list_papers(), paper_ids=ids, history=body.get("history") or [])
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                return

            if path == "/api/text/clean":
                self._send_json({"cleaned": clean_pdf_paste(str(body.get("text", "")))})
                return

            if path == "/api/finder/reveal":
                pid = _safe_id(str(body.get("id", "")))
                pdf_file = lib.pdf_path(pid)
                if not pdf_file.exists():
                    self._send_json({"error": "本地尚无缓存 PDF"}, 404)
                    return
                _reveal_in_file_manager(pdf_file)
                self._send_json({"ok": True})
                return

            self._send_json({"error": "Not found"}, 404)

    return PaperHandler


def _warmup_fts_index(lib: PaperLibrary, ai: AIEngine, doc_dir: Path) -> None:
    """Background warm-up so existing bookshelf papers are immediately searchable via FTS5."""
    try:
        for p in lib.list_papers():
            df = doc_dir / f"{_safe_id(p['id'])}.json"
            doc = {}
            if df.exists():
                try:
                    doc = json.loads(df.read_text(encoding="utf-8"))
                except Exception:
                    doc = {}
            ai.index_paper_doc(p, doc)
    except Exception:
        pass


def run_server(host: str = "127.0.0.1", port: int = 4830, open_browser: bool = False) -> None:
    lib = PaperLibrary(DB_FILE, PDF_DIR)
    ai = AIEngine(LIB_DIR)
    threading.Thread(target=_warmup_fts_index, args=(lib, ai, DOC_DIR), daemon=True).start()
    server = ThreadingHTTPServer((host, port), make_handler(lib, ai, DOC_DIR))
    url = f"http://{host}:{port}"
    print(f"纸阅 PaperBox v2 running at {url}", flush=True)
    if open_browser:
        import webbrowser

        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    ap = argparse.ArgumentParser(description="纸阅 PaperBox v2 Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PAPERBOX_PORT", "4830")))
    ap.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")
    args = ap.parse_args()
    run_server(args.host, args.port, open_browser=args.open)


if __name__ == "__main__":
    main()
