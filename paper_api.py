"""纸阅 PaperBox — 论文检索（arXiv + OpenAlex）、PDF 本地缓存与引用生成引擎（纯 Python 标准库）"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

USER_AGENT = "PaperBox/1.0 (mailto:local@paperbox.app)"
ARXIV_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}


def _http_get(url: str, timeout: int = 18) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _make_paper_id(seed: str) -> str:
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def _extract_arxiv_id(raw: str) -> str | None:
    s = (raw or "").strip()
    m = re.search(r"(\d{4}\.\d{4,5})(?:v\d+)?", s)
    if m:
        return m.group(1)
    m2 = re.search(r"arxiv\.org/(?:abs|pdf|html)/([a-z\-]+/\d{7})", s, re.IGNORECASE)
    if m2:
        return m2.group(1)
    return None


def _reconstruct_openalex_abstract(inv_idx: dict[str, list[int]] | None) -> str:
    if not inv_idx or not isinstance(inv_idx, dict):
        return ""
    pairs: list[tuple[int, str]] = []
    for word, positions in inv_idx.items():
        for pos in positions:
            pairs.append((pos, word))
    pairs.sort(key=lambda x: x[0])
    return _clean_ws(" ".join(w for _, w in pairs))


def format_citations(paper: dict[str, Any]) -> dict[str, str]:
    title = paper.get("title") or "Untitled"
    authors = paper.get("authors") or []
    year = str(paper.get("year") or "n.d.")
    venue = paper.get("venue") or ("arXiv preprint" if paper.get("arxiv_id") else "Preprint")
    arxiv_id = paper.get("arxiv_id") or ""
    doi = paper.get("doi") or ""
    url = paper.get("url") or ""

    first_surname = "paper"
    if authors:
        parts = re.findall(r"[A-Za-z]+", authors[0])
        if parts:
            first_surname = parts[-1].lower()
    title_word = "work"
    t_words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", title)]
    if t_words:
        title_word = t_words[0]
    cite_key = f"{first_surname}{year}{title_word}"

    bib_authors = " and ".join(authors) if authors else "Unknown"
    bib_lines = [
        f"@article{{{cite_key},",
        f"  title={{{title}}},",
        f"  author={{{bib_authors}}},",
        f"  journal={{{venue}}},",
        f"  year={{{year}}},",
    ]
    if arxiv_id:
        bib_lines.append(f"  eprint={{{arxiv_id}}},")
        bib_lines.append("  archivePrefix={arXiv},")
    if doi:
        bib_lines.append(f"  doi={{{doi}}},")
    if url:
        bib_lines.append(f"  url={{{url}}},")
    bib_lines.append("}")
    bibtex = "\n".join(bib_lines)

    # GB/T 7714 format
    if len(authors) > 3:
        gb_auth = ", ".join(authors[:3]) + ", 等"
    elif authors:
        gb_auth = ", ".join(authors)
    else:
        gb_auth = "佚名"
    gb_venue = f"arXiv:{arxiv_id}" if (arxiv_id and "arxiv" in venue.lower()) else venue
    gb_tag = "[EB/OL]" if arxiv_id else "[J]"
    gbt7714 = f"{gb_auth}. {title}{gb_tag}. {gb_venue}, {year}."
    if doi:
        gbt7714 += f" DOI:{doi}."

    return {"bibtex": bibtex, "gbt7714": gbt7714}


def search_arxiv(query: str, limit: int = 12, sort: str = "relevance") -> list[dict[str, Any]]:
    arxiv_id = _extract_arxiv_id(query)
    if arxiv_id and len(query.strip()) < 80:
        url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id)}"
    else:
        sort_by = "submittedDate" if sort == "date" else "relevance"
        q = urllib.parse.quote(f"all:{query}")
        url = (
            f"https://export.arxiv.org/api/query?search_query={q}"
            f"&start=0&max_results={limit}&sortBy={sort_by}&sortOrder=descending"
        )
    raw = _http_get(url, timeout=18)
    root = ET.fromstring(raw)
    items: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", ARXIV_NS):
        id_text = _clean_ws(entry.findtext("atom:id", "", ARXIV_NS))
        aid = _extract_arxiv_id(id_text) or id_text.rsplit("/", 1)[-1]
        title = _clean_ws(entry.findtext("atom:title", "", ARXIV_NS))
        if not title:
            continue
        abstract = _clean_ws(entry.findtext("atom:summary", "", ARXIV_NS))
        published = _clean_ws(entry.findtext("atom:published", "", ARXIV_NS))
        year = int(published[:4]) if published[:4].isdigit() else None
        authors = [
            _clean_ws(a.findtext("atom:name", "", ARXIV_NS))
            for a in entry.findall("atom:author", ARXIV_NS)
        ]
        authors = [a for a in authors if a]
        primary_cat = ""
        cat_el = entry.find("arxiv:primary_category", ARXIV_NS)
        if cat_el is not None:
            primary_cat = cat_el.attrib.get("term", "")
        pdf_url = f"https://arxiv.org/pdf/{aid}.pdf"
        abs_url = f"https://arxiv.org/abs/{aid}"
        paper = {
            "id": f"arxiv_{aid.replace('/', '_')}",
            "source": "arXiv",
            "arxiv_id": aid,
            "doi": "",
            "title": title,
            "authors": authors,
            "year": year,
            "published": published[:10],
            "venue": f"arXiv · {primary_cat}" if primary_cat else "arXiv",
            "citations": None,
            "abstract": abstract,
            "url": abs_url,
            "pdf_url": pdf_url,
            "has_pdf": True,
        }
        paper["citations_fmt"] = format_citations(paper)
        items.append(paper)
    return items


def search_openalex(
    query: str,
    limit: int = 12,
    sort: str = "relevance",
    year_from: int | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, str] = {
        "search": query,
        "per-page": str(limit),
    }
    if sort == "citations":
        params["sort"] = "cited_by_count:desc"
    elif sort == "date":
        params["sort"] = "publication_date:desc"
    if year_from:
        params["filter"] = f"from_publication_date:{year_from}-01-01"

    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    raw = _http_get(url, timeout=18)
    data = json.loads(raw.decode("utf-8"))
    items: list[dict[str, Any]] = []
    for w in data.get("results", []):
        title = _clean_ws(w.get("display_name") or w.get("title") or "")
        if not title:
            continue
        authors = [
            _clean_ws((au.get("author") or {}).get("display_name") or "")
            for au in (w.get("authorships") or [])[:12]
        ]
        authors = [a for a in authors if a]
        year = w.get("publication_year")
        pub_date = str(w.get("publication_date") or (f"{year}-01-01" if year else ""))
        primary_loc = w.get("primary_location") or {}
        src = primary_loc.get("source") or {}
        venue = _clean_ws(src.get("display_name") or "") or "OpenAlex"
        doi_raw = str(w.get("doi") or "")
        doi = doi_raw.replace("https://doi.org/", "").replace("http://doi.org/", "")

        # Find best open-access PDF URL
        pdf_url = ""
        best_oa = w.get("best_oa_location") or {}
        if best_oa.get("pdf_url"):
            pdf_url = str(best_oa["pdf_url"])
        elif primary_loc.get("pdf_url"):
            pdf_url = str(primary_loc["pdf_url"])
        else:
            for loc in w.get("locations") or []:
                if loc.get("pdf_url"):
                    pdf_url = str(loc["pdf_url"])
                    break

        landing = (
            best_oa.get("landing_page_url")
            or primary_loc.get("landing_page_url")
            or doi_raw
            or str(w.get("id") or "")
        )
        arxiv_id = _extract_arxiv_id(pdf_url) or _extract_arxiv_id(landing) or ""
        if arxiv_id and not pdf_url:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

        abstract = _reconstruct_openalex_abstract(w.get("abstract_inverted_index"))
        oa_short = str(w.get("id") or "").rsplit("/", 1)[-1] or _make_paper_id(title)
        paper = {
            "id": f"arxiv_{arxiv_id.replace('/', '_')}" if arxiv_id else f"oa_{oa_short}",
            "source": "OpenAlex",
            "arxiv_id": arxiv_id,
            "doi": doi,
            "title": title,
            "authors": authors,
            "year": year,
            "published": pub_date[:10],
            "venue": venue,
            "citations": int(w.get("cited_by_count") or 0),
            "abstract": abstract,
            "url": landing,
            "pdf_url": pdf_url,
            "has_pdf": bool(pdf_url),
        }
        paper["citations_fmt"] = format_citations(paper)
        items.append(paper)
    return items


def unified_search(
    query: str,
    source: str = "all",
    sort: str = "relevance",
    years: int | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    q = _clean_ws(query)
    if not q:
        return {"query": "", "results": [], "errors": []}

    year_from = (datetime.now().year - years) if years else None
    results: list[dict[str, Any]] = []
    errors: list[str] = []

    # Direct arXiv ID or URL shortcut
    direct_arxiv = _extract_arxiv_id(q)
    if direct_arxiv and len(q) < 90:
        try:
            results = search_arxiv(direct_arxiv, limit=3, sort="relevance")
            return {"query": q, "results": results, "errors": []}
        except Exception as exc:
            errors.append(f"arXiv 查询失败: {exc}")

    if source in ("all", "arxiv"):
        try:
            ax = search_arxiv(q, limit=limit if source == "arxiv" else max(8, limit // 2 + 2), sort=sort)
            if year_from:
                ax = [p for p in ax if (p.get("year") or 0) >= year_from]
            results.extend(ax)
        except Exception as exc:
            errors.append(f"arXiv 暂不可达: {exc}")

    if source in ("all", "openalex"):
        try:
            oa = search_openalex(
                q,
                limit=limit if source == "openalex" else max(8, limit // 2 + 2),
                sort=sort,
                year_from=year_from,
            )
            results.extend(oa)
        except Exception as exc:
            errors.append(f"OpenAlex 暂不可达: {exc}")

    # Deduplicate by normalized title or arxiv_id (keep richer metadata / citation count / PDF)
    seen: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for p in results:
        norm_title = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", p["title"].lower())
        key = p["arxiv_id"] or norm_title or p["id"]
        if key not in seen:
            seen[key] = p
            order.append(key)
        else:
            cur = seen[key]
            # Merge citation count, venue, PDF URL, abstract
            if cur.get("citations") is None and p.get("citations") is not None:
                cur["citations"] = p["citations"]
            if not cur.get("pdf_url") and p.get("pdf_url"):
                cur["pdf_url"] = p["pdf_url"]
                cur["has_pdf"] = True
            if not cur.get("abstract") and p.get("abstract"):
                cur["abstract"] = p["abstract"]
            if cur.get("source") == "OpenAlex" and p.get("source") == "arXiv" and not cur.get("arxiv_id"):
                cur["arxiv_id"] = p["arxiv_id"]
                cur["pdf_url"] = p["pdf_url"]
                cur["has_pdf"] = True

    merged = [seen[k] for k in order]
    if sort == "citations":
        merged.sort(key=lambda x: (x.get("citations") or -1, x.get("year") or 0), reverse=True)
    elif sort == "date":
        merged.sort(key=lambda x: x.get("published") or "", reverse=True)

    return {"query": q, "results": merged[:limit], "errors": errors}


def download_pdf(pdf_url: str, dest: Path, timeout: int = 35) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1024:
        return {"ok": True, "cached": True, "size_kb": round(dest.stat().st_size / 1024, 1)}

    req = urllib.request.Request(
        pdf_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept": "application/pdf,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()

    if not data.startswith(b"%PDF"):
        raise ValueError("目标链接返回的不是有效 PDF 文件（可能需要机构权限或验证码）")

    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return {"ok": True, "cached": False, "size_kb": round(len(data) / 1024, 1)}


def clean_pdf_paste(text: str) -> str:
    """修复从 PDF 复制文字时的断行、连字符断词与多余空格。"""
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    # Rejoin hyphenated line breaks: algo-\nrithm -> algorithm
    s = re.sub(r"([A-Za-z])-\n([A-Za-z])", r"\1\2", s)
    # Preserve real paragraph breaks (blank lines), join single line breaks
    paras = re.split(r"\n\s*\n", s)
    cleaned = []
    for p in paras:
        # Join single newlines inside a paragraph
        joined = re.sub(r"(?<=[\u4e00-\u9fff])\n(?=[\u4e00-\u9fff])", "", p)
        joined = re.sub(r"\n+", " ", joined)
        joined = re.sub(r"[ \t]+", " ", joined).strip()
        if joined:
            cleaned.append(joined)
    return "\n\n".join(cleaned)
