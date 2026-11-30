import html
import re
import time
from dataclasses import dataclass, field, asdict

import requests

UA = "Mozilla/5.0 (compatible; paper-daily-bot/1.0)"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA})


@dataclass
class Paper:
    id: str
    title: str
    abstract: str = ""
    authors: list = field(default_factory=list)
    url: str = ""
    pdf_url: str = ""
    doi: str = ""
    venue: str = ""
    source: str = ""          # arxiv / rss / openalex
    published: str = ""       # YYYY-MM-DD
    keyword_hits: int = 0
    # 由 LLM 填写
    score: float = 0.0
    relevant: bool = False
    reason: str = ""
    tags: list = field(default_factory=list)
    tldr: str = ""
    deep_read: str | None = None
    fulltext_used: bool = False

    def to_dict(self):
        return asdict(self)


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", "", (t or "").lower())


def clean_text(s: str) -> str:
    s = html.unescape(s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def http_get(url, *, params=None, timeout=40, retries=3, stream=False):
    last = None
    for i in range(retries):
        try:
            r = SESSION.get(url, params=params, timeout=timeout, stream=stream)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise last
