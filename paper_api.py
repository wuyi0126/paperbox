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


def _urlopen_resilient(req: urllib.request.Request, timeout: int = 18):
    """Try system/env proxy first; if proxy refuses connection (e.g. closed local proxy), auto-fallback to direct."""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except (urllib.error.URLError, ConnectionRefusedError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        # Only bypass proxy if a proxy is actually configured and connection was refused/failed
        if urllib.request.getproxies():
            try:
                direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                return direct.open(req, timeout=timeout)
            except Exception:
                pass
        raise exc


def _http_get(url: str, timeout: int = 18) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _urlopen_resilient(req, timeout=timeout) as resp:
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
    with _urlopen_resilient(req, timeout=timeout) as resp:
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


def _openalex_work_to_paper(w: dict[str, Any]) -> dict[str, Any] | None:
    """Convert an OpenAlex work dict into a normalized PaperBox paper record."""
    title = _clean_ws(w.get("display_name") or w.get("title") or "")
    if not title:
        return None
    authors = [
        _clean_ws((au.get("author") or {}).get("display_name") or "")
        for au in (w.get("authorships") or [])[:10]
    ]
    authors = [a for a in authors if a]
    year = w.get("publication_year")
    pub_date = str(w.get("publication_date") or (f"{year}-01-01" if year else ""))
    primary_loc = w.get("primary_location") or {}
    src = primary_loc.get("source") or {}
    venue = _clean_ws(src.get("display_name") or "") or "OpenAlex"
    doi_raw = str(w.get("doi") or "")
    doi = doi_raw.replace("https://doi.org/", "").replace("http://doi.org/", "")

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
        "openalex_id": oa_short,
    }
    paper["citations_fmt"] = format_citations(paper)
    return paper


def fetch_daily_papers(date_str: str = "", limit: int = 20) -> list[dict[str, Any]]:
    """Fetch trending AI papers from HuggingFace Daily Papers public API (Zero API Key)."""
    url = "https://huggingface.co/api/daily_papers"
    if date_str and re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        url += f"?date={date_str}"
    raw = _http_get(url, timeout=16)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        p = item.get("paper") or {}
        aid = str(p.get("id") or "").strip()
        title = _clean_ws(p.get("title") or item.get("title") or "")
        if not aid or not title:
            continue
        authors = [_clean_ws(a.get("name") or "") for a in (p.get("authors") or [])[:10] if isinstance(a, dict)]
        authors = [a for a in authors if a]
        pub = str(p.get("publishedAt") or item.get("publishedAt") or "")[:10]
        year = int(pub[:4]) if pub[:4].isdigit() else datetime.now().year
        upvotes = int(p.get("upvotes") or item.get("upvotes") or 0)
        summary = _clean_ws(p.get("summary") or item.get("summary") or "")
        ai_summary = _clean_ws(p.get("ai_summary") or "")
        paper = {
            "id": f"arxiv_{aid.replace('/', '_')}",
            "source": "HF Daily",
            "arxiv_id": aid,
            "doi": "",
            "title": title,
            "authors": authors,
            "year": year,
            "published": pub,
            "venue": f"HF Daily · ▲{upvotes}",
            "upvotes": upvotes,
            "citations": None,
            "abstract": summary or ai_summary,
            "url": f"https://arxiv.org/abs/{aid}",
            "pdf_url": f"https://arxiv.org/pdf/{aid}.pdf",
            "hf_url": f"https://huggingface.co/papers/{aid}",
            "alphaxiv_url": f"https://www.alphaxiv.org/abs/{aid}",
            "has_pdf": True,
        }
        paper["citations_fmt"] = format_citations(paper)
        out.append(paper)
    out.sort(key=lambda x: x.get("upvotes", 0), reverse=True)
    return out[:limit]


def fetch_citation_lineage(paper: dict[str, Any]) -> dict[str, Any]:
    """Fetch Prior Works (referenced_works) and Subsequent Works (cited_by) via free OpenAlex API."""
    doi = (paper.get("doi") or "").strip()
    arxiv_id = (paper.get("arxiv_id") or "").strip()
    title = _clean_ws(paper.get("title") or "")

    work: dict[str, Any] | None = None
    # 1. Exact lookup by DOI or arXiv DOI (10.48550/arXiv.xxx)
    doi_candidates = []
    if doi:
        doi_candidates.append(doi)
    if arxiv_id and re.match(r"^\d{4}\.\d{4,5}", arxiv_id):
        doi_candidates.append(f"10.48550/arXiv.{arxiv_id}")
    for d in doi_candidates:
        try:
            u = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(d, safe='/.')}"
            work = json.loads(_http_get(u, timeout=14).decode("utf-8"))
            if work and work.get("id"):
                break
        except Exception:
            work = None

    # 2. Fallback title search on OpenAlex
    if not work and title:
        try:
            u = "https://api.openalex.org/works?" + urllib.parse.urlencode({"search": title[:140], "per-page": "3"})
            res = json.loads(_http_get(u, timeout=14).decode("utf-8")).get("results") or []
            norm_t = re.sub(r"[^a-z0-9]+", "", title.lower())[:50]
            for cand in res:
                ct = re.sub(r"[^a-z0-9]+", "", (cand.get("display_name") or "").lower())[:50]
                if norm_t and ct and (norm_t in ct or ct in norm_t):
                    work = cand
                    break
            if not work and res:
                work = res[0]
        except Exception:
            work = None

    if not work or not work.get("id"):
        return {"found": False, "openalex_id": "", "cited_by_count": 0, "prior": [], "citing_top": [], "citing_recent": []}

    oa_id = str(work["id"]).rsplit("/", 1)[-1]
    cited_by_count = int(work.get("cited_by_count") or 0)

    # Prior works (referenced_works -> batch query sorted by citations desc)
    prior: list[dict[str, Any]] = []
    ref_ids = [str(r).rsplit("/", 1)[-1] for r in (work.get("referenced_works") or [])[:40] if r]
    if ref_ids:
        try:
            filt = "|".join(ref_ids[:30])
            u = "https://api.openalex.org/works?" + urllib.parse.urlencode(
                {"filter": f"openalex:{filt}", "sort": "cited_by_count:desc", "per-page": "6"}
            )
            for rw in json.loads(_http_get(u, timeout=14).decode("utf-8")).get("results") or []:
                p = _openalex_work_to_paper(rw)
                if p:
                    prior.append(p)
        except Exception:
            pass

    # Subsequent works: Top cited + Most recent
    citing_top: list[dict[str, Any]] = []
    citing_recent: list[dict[str, Any]] = []
    if cited_by_count > 0:
        try:
            u = "https://api.openalex.org/works?" + urllib.parse.urlencode(
                {"filter": f"cites:{oa_id}", "sort": "cited_by_count:desc", "per-page": "6"}
            )
            for cw in json.loads(_http_get(u, timeout=14).decode("utf-8")).get("results") or []:
                p = _openalex_work_to_paper(cw)
                if p:
                    citing_top.append(p)
        except Exception:
            pass
        try:
            u = "https://api.openalex.org/works?" + urllib.parse.urlencode(
                {"filter": f"cites:{oa_id}", "sort": "publication_date:desc", "per-page": "6"}
            )
            for cw in json.loads(_http_get(u, timeout=14).decode("utf-8")).get("results") or []:
                p = _openalex_work_to_paper(cw)
                if p:
                    citing_recent.append(p)
        except Exception:
            pass

    return {
        "found": True,
        "openalex_id": oa_id,
        "cited_by_count": cited_by_count,
        "prior": prior,
        "citing_top": citing_top,
        "citing_recent": citing_recent,
    }


def inspect_github_repo(repo_url: str) -> dict[str, Any]:
    """Check public GitHub repo stars, freshness & detect README-only / empty placeholder repos (Zero API Key)."""
    m = re.search(r"github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)", repo_url or "", re.IGNORECASE)
    if not m:
        return {"ok": False, "url": repo_url, "error": "非标准 GitHub 仓库链接"}
    owner, repo = m.group(1), m.group(2).removesuffix(".git")
    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "PaperBox/2.0", "Accept": "application/vnd.github+json"},
    )
    try:
        with _urlopen_resilient(req, timeout=12) as resp:
            d = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {
                "ok": True,
                "url": f"https://github.com/{owner}/{repo}",
                "full_name": f"{owner}/{repo}",
                "exists": False,
                "empty_warning": True,
                "warning_reason": "404 仓库不存在或未公开",
            }
        # Graceful fallback when unauthenticated GitHub REST API hits IP rate limit (HTTP 403)
        if e.code == 403:
            try:
                html_req = urllib.request.Request(
                    f"https://github.com/{owner}/{repo}",
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                with urllib.request.urlopen(html_req, timeout=10) as hr:
                    page_html = hr.read().decode("utf-8", errors="ignore")
                sm = re.search(r'id="repo-stars-counter-star"[^>]*title="([\d,]+)"', page_html)
                stars_fb = int(sm.group(1).replace(",", "")) if sm else 0
                return {
                    "ok": True,
                    "exists": True,
                    "url": f"https://github.com/{owner}/{repo}",
                    "full_name": f"{owner}/{repo}",
                    "stars": stars_fb,
                    "forks": 0,
                    "language": "",
                    "size_kb": 0,
                    "pushed_at": "",
                    "archived": False,
                    "empty_warning": False,
                    "warning_reason": "",
                }
            except Exception:
                pass
        return {"ok": False, "url": repo_url, "error": f"GitHub API HTTP {e.code}"}
    except Exception as exc:
        return {"ok": False, "url": repo_url, "error": str(exc)}

    size_kb = int(d.get("size") or 0)
    lang = d.get("language") or ""
    stars = int(d.get("stargazers_count") or 0)
    forks = int(d.get("forks_count") or 0)
    pushed = str(d.get("pushed_at") or "")[:10]
    archived = bool(d.get("archived"))

    empty_warning = False
    warning_reason = ""
    if size_kb <= 15 and not lang:
        empty_warning = True
        warning_reason = "疑似空仓库 / 仅 README 占位"
    elif not lang and size_kb <= 40:
        empty_warning = True
        warning_reason = "未检测到代码语言，可能仅含文档"
    elif archived:
        warning_reason = "已归档"

    return {
        "ok": True,
        "exists": True,
        "url": d.get("html_url") or f"https://github.com/{owner}/{repo}",
        "full_name": d.get("full_name") or f"{owner}/{repo}",
        "stars": stars,
        "forks": forks,
        "language": lang,
        "size_kb": size_kb,
        "pushed_at": pushed,
        "archived": archived,
        "empty_warning": empty_warning,
        "warning_reason": warning_reason,
    }


def parse_bibtex_entries(bib_text: str) -> list[dict[str, Any]]:
    """Zero-dependency BibTeX parser for importing Zotero / Better BibTeX / Google Scholar libraries."""
    if not bib_text:
        return []
    entries: list[dict[str, Any]] = []
    # Split on @type{key,
    raw_chunks = re.split(r"(?=@[A-Za-z]+\s*\{)", bib_text)
    for chunk in raw_chunks:
        chunk = chunk.strip()
        if not chunk.startswith("@"):
            continue
        head_m = re.match(r"@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,([\s\S]*)\}\s*$", chunk)
        if not head_m:
            continue
        etype, cite_key, body = head_m.group(1).lower(), head_m.group(2), head_m.group(3)
        if etype in ("comment", "preamble", "string"):
            continue

        # Parse field = {value} or "value" or bareword
        fields: dict[str, str] = {}
        i, n = 0, len(body)
        while i < n:
            fm = re.match(r"\s*([A-Za-z0-9_\-]+)\s*=\s*", body[i:])
            if not fm:
                i += 1
                continue
            fname = fm.group(1).lower()
            i += fm.end()
            if i >= n:
                break
            ch = body[i]
            if ch == "{":
                depth = 0
                start = i + 1
                while i < n:
                    if body[i] == "{":
                        depth += 1
                    elif body[i] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    i += 1
                val = body[start:i]
                i += 1
            elif ch == '"':
                start = i + 1
                i += 1
                while i < n and not (body[i] == '"' and body[i - 1] != "\\"):
                    i += 1
                val = body[start:i]
                i += 1
            else:
                start = i
                while i < n and body[i] not in ",\n}":
                    i += 1
                val = body[start:i]
            val = _clean_ws(val.replace("{", "").replace("}", ""))
            fields[fname] = val
            while i < n and body[i] in " ,\t\r\n":
                i += 1

        title = fields.get("title") or ""
        if not title:
            continue
        raw_auth = fields.get("author") or ""
        authors = [_clean_ws(a) for a in re.split(r"\s+and\s+", raw_auth, flags=re.I) if _clean_ws(a)]
        year_s = re.search(r"(19|20)\d{2}", fields.get("year") or "")
        year = int(year_s.group(0)) if year_s else None
        venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "BibTeX 导入"
        doi = (fields.get("doi") or "").replace("https://doi.org/", "").replace("http://doi.org/", "")
        url = fields.get("url") or ""
        arxiv_id = (
            _extract_arxiv_id(fields.get("eprint") or "")
            or _extract_arxiv_id(url)
            or _extract_arxiv_id(fields.get("journal") or "")
            or ""
        )
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""
        if arxiv_id and not url:
            url = f"https://arxiv.org/abs/{arxiv_id}"
        tags = [_clean_ws(t) for t in re.split(r"[,;]+", fields.get("keywords") or "") if _clean_ws(t)][:8]
        pid = f"arxiv_{arxiv_id.replace('/', '_')}" if arxiv_id else f"bib_{_make_paper_id(cite_key + title)}"
        paper = {
            "id": pid,
            "source": "BibTeX",
            "arxiv_id": arxiv_id,
            "doi": doi,
            "title": title,
            "authors": authors,
            "year": year,
            "published": f"{year}-01-01" if year else "",
            "venue": venue,
            "abstract": fields.get("abstract") or "",
            "url": url,
            "pdf_url": pdf_url,
            "has_pdf": bool(pdf_url),
            "tags": tags,
            "status": "todo",
        }
        paper["citations_fmt"] = format_citations(paper)
        entries.append(paper)
    return entries
