"""下载 PDF 并提取文本，供精读使用。"""
import io
import re

from .common import Paper, http_get


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001
            continue
    text = "\n".join(pages)
    text = re.sub(r"-\n(\w)", r"\1", text)      # 断词连字符
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _drop_references(text: str) -> str:
    """去掉参考文献部分（只在它出现在后半部分时才截断）。"""
    m = None
    for m in re.finditer(r"\n\s*(References|REFERENCES|Bibliography)\s*\n", text):
        pass
    if m and m.start() > len(text) * 0.5:
        return text[:m.start()]
    return text


def get_fulltext(p: Paper, max_chars: int, max_mb: int) -> str:
    url = p.pdf_url
    if not url and p.id.startswith("arxiv:"):
        url = f"https://arxiv.org/pdf/{p.id.split(':', 1)[1]}"
    if not url:
        return ""
    try:
        r = http_get(url, timeout=90, retries=2, stream=True)
        if "pdf" not in r.headers.get("Content-Type", "").lower() and not url.endswith(".pdf") \
                and "arxiv.org/pdf" not in url:
            return ""
        buf = io.BytesIO()
        for chunk in r.iter_content(1 << 16):
            buf.write(chunk)
            if buf.tell() > max_mb * 1024 * 1024:
                return ""
        data = buf.getvalue()
        if not data.startswith(b"%PDF"):
            return ""
        text = _drop_references(_extract_pdf(data))
    except Exception as e:  # noqa: BLE001
        print(f"[fulltext] 获取失败 {url}: {e}", flush=True)
        return ""
    if len(text) < 2000:
        return ""
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[...全文过长，已截断...]"
    return text
