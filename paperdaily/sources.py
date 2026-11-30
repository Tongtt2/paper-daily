"""论文来源：arXiv API、期刊 RSS、OpenAlex 关键词检索。"""
import datetime as dt
import os
import re
import time

import feedparser

from .common import Paper, clean_text, http_get

ARXIV_API = "https://export.arxiv.org/api/query"
OPENALEX = "https://api.openalex.org"
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>?#]+", re.I)


def _log(*a):
    print("[fetch]", *a, flush=True)


# ---------------------------------------------------------------- arXiv
def _arxiv_term(k: str) -> str:
    k = k.replace('"', "")
    return f'abs:"{k}"' if re.search(r"[\s-]", k) else f"abs:{k}"


def fetch_arxiv(cfg: dict, since: dt.datetime) -> list[Paper]:
    cats = " OR ".join(f"cat:{c}" for c in cfg["categories"])
    query = f"({cats})"
    if cfg.get("keywords"):
        query += " AND (" + " OR ".join(_arxiv_term(k) for k in cfg["keywords"]) + ")"
    out, start, page = [], 0, 100
    max_results = cfg.get("max_results", 300)
    while start < max_results:
        params = {
            "search_query": query,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "start": start,
            "max_results": page,
        }
        feed = feedparser.parse(http_get(ARXIV_API, params=params, timeout=60).content)
        if not feed.entries:
            break
        reached_old = False
        for e in feed.entries:
            pub = dt.datetime(*e.published_parsed[:6], tzinfo=dt.timezone.utc)
            if pub < since:
                reached_old = True
                continue
            aid = re.sub(r"v\d+$", "", e.id.rsplit("/abs/", 1)[-1])
            pdf = next((l.href for l in e.get("links", []) if l.get("type") == "application/pdf"), "")
            cats = [t["term"] for t in e.get("tags", [])]
            out.append(Paper(
                id=f"arxiv:{aid}",
                title=clean_text(e.title),
                abstract=clean_text(e.summary),
                authors=[a.name for a in e.get("authors", [])],
                url=f"https://arxiv.org/abs/{aid}",
                pdf_url=pdf.replace("http://", "https://") or f"https://arxiv.org/pdf/{aid}",
                doi=e.get("arxiv_doi", ""),
                venue="arXiv " + (cats[0] if cats else ""),
                source="arxiv",
                published=pub.strftime("%Y-%m-%d"),
            ))
        if reached_old or len(feed.entries) < page:
            break
        start += page
        time.sleep(3)  # arXiv API 要求请求间隔 >= 3s
    _log(f"arXiv: {len(out)} 篇")
    return out


# ---------------------------------------------------------------- RSS
def fetch_rss(cfg: dict, since: dt.datetime) -> list[Paper]:
    out = []
    for f in cfg.get("feeds", []):
        try:
            feed = feedparser.parse(http_get(f["url"], timeout=40).content)
        except Exception as e:  # noqa: BLE001
            _log(f"RSS 失败 {f['name']}: {e}")
            continue
        n = 0
        for e in feed.entries:
            tp = e.get("published_parsed") or e.get("updated_parsed")
            if tp:
                pub = dt.datetime(*tp[:6], tzinfo=dt.timezone.utc)
                if pub < since - dt.timedelta(days=10):  # 期刊 RSS 日期不太可靠，放宽一些
                    continue
                pub_s = pub.strftime("%Y-%m-%d")
            else:
                pub_s = ""
            link = e.get("link", "")
            blob = " ".join(str(e.get(k, "")) for k in ("prism_doi", "dc_identifier", "id", "link"))
            m = DOI_RE.search(blob)
            doi = m.group(0).rstrip(".,;") if m else ""
            title = clean_text(e.get("title", ""))
            if not title:
                continue
            abstract = clean_text(e.get("summary", "") or e.get("description", ""))
            # 一些出版社的 summary 只是期刊信息，太短就当作没有摘要
            if len(abstract) < 200:
                abstract = ""
            out.append(Paper(
                id=f"doi:{doi.lower()}" if doi else f"url:{link}",
                title=title,
                abstract=abstract,
                authors=[a.get("name", "") for a in e.get("authors", [])] if e.get("authors") else [],
                url=link,
                doi=doi,
                venue=f["name"],
                source="rss",
                published=pub_s,
            ))
            n += 1
        _log(f"RSS {f['name']}: {n} 篇")
    return out


# ---------------------------------------------------------------- OpenAlex
def _oa_params(extra: dict) -> dict:
    key = os.environ.get("OPENALEX_API_KEY")
    if key:
        extra["api_key"] = key
    return extra


def _inverted_to_text(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))


def _oa_to_paper(w: dict) -> Paper | None:
    title = clean_text(w.get("title") or w.get("display_name") or "")
    if not title:
        return None
    doi = (w.get("doi") or "").replace("https://doi.org/", "")
    loc = w.get("primary_location") or {}
    oa = w.get("best_oa_location") or {}
    venue = ((loc.get("source") or {}).get("display_name")) or ""
    ids = w.get("ids") or {}
    arxiv_m = re.search(r"arxiv\.org/abs/([\w.\-/]+)", str(loc.get("landing_page_url", "")))
    if arxiv_m:
        pid = "arxiv:" + re.sub(r"v\d+$", "", arxiv_m.group(1))
    elif doi:
        pid = "doi:" + doi.lower()
    else:
        pid = "openalex:" + str(ids.get("openalex", w.get("id", "")))
    return Paper(
        id=pid,
        title=title,
        abstract=_inverted_to_text(w.get("abstract_inverted_index")),
        authors=[(a.get("author") or {}).get("display_name", "") for a in w.get("authorships", [])][:30],
        url=loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else w.get("id", "")),
        pdf_url=oa.get("pdf_url") or "",
        doi=doi,
        venue=venue,
        source="openalex",
        published=w.get("publication_date", ""),
    )


def fetch_openalex(cfg: dict, since: dt.datetime) -> list[Paper]:
    out = []
    for q in cfg.get("queries", []):
        params = _oa_params({
            "search": q,
            "filter": f"from_publication_date:{since.strftime('%Y-%m-%d')}",
            "sort": "publication_date:desc",
            "per-page": cfg.get("per_query", 25),
        })
        try:
            data = http_get(f"{OPENALEX}/works", params=params).json()
        except Exception as e:  # noqa: BLE001
            _log(f"OpenAlex 失败 '{q}': {e}")
            continue
        got = [p for p in (_oa_to_paper(w) for w in data.get("results", [])) if p]
        out.extend(got)
        _log(f"OpenAlex '{q}': {len(got)} 篇")
        time.sleep(0.5)
    return out


def enrich_from_openalex(p: Paper) -> None:
    """RSS 条目常常没有摘要，用 DOI 去 OpenAlex 补摘要、作者和 OA PDF。"""
    if not p.doi or (p.abstract and p.authors and p.pdf_url):
        return
    try:
        w = http_get(f"{OPENALEX}/works/doi:{p.doi}", params=_oa_params({}), retries=2).json()
    except Exception:  # noqa: BLE001
        return
    q = _oa_to_paper(w)
    if not q:
        return
    p.abstract = p.abstract or q.abstract
    p.authors = p.authors or q.authors
    p.pdf_url = p.pdf_url or q.pdf_url
    p.published = p.published or q.published


def fetch_all(src_cfg: dict, since: dt.datetime) -> list[Paper]:
    papers = []
    for name, fn in (("arxiv", fetch_arxiv), ("rss", fetch_rss), ("openalex", fetch_openalex)):
        c = src_cfg.get(name) or {}
        if not c.get("enabled", False):
            continue
        try:
            papers.extend(fn(c, since))
        except Exception as e:  # noqa: BLE001
            _log(f"{name} 整体失败: {e}")
    return papers
