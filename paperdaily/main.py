"""每日流程：抓取 -> 去重 -> LLM 筛选 -> 全文精读 -> 写入 docs/data 供网站展示。

用法：
    python -m paperdaily.main                 # 正常运行（需要 LLM_API_KEY）
    python -m paperdaily.main --days 7        # 回看 7 天
    python -m paperdaily.main --no-llm        # 测试抓取与网站，不调用 LLM、不更新去重记录
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .common import Paper, norm_title
from .fulltext import get_fulltext
from .sources import enrich_from_openalex, fetch_all

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"
STATE = ROOT / "state" / "seen.json"
EXTRA_KEYWORDS = ["sql", "code generation", "large language model", "llm", "map", "agent", "benchmark"]


def load_dotenv(path: Path):
    """读取本地 .env（只在本地用；GitHub 上走 Secrets）。已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"\''))


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def dump_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def dedupe(papers: list[Paper], seen: dict) -> list[Paper]:
    out, ids, titles = [], set(), set()
    # arXiv 优先（有全文 PDF），其次 OpenAlex，最后 RSS
    order = {"arxiv": 0, "openalex": 1, "rss": 2}
    for p in sorted(papers, key=lambda x: order.get(x.source, 9)):
        t = norm_title(p.title)
        if p.id in ids or t in titles or p.id in seen or ("t:" + t) in seen:
            continue
        ids.add(p.id)
        titles.add(t)
        out.append(p)
    return out


def keyword_hits(p: Paper, keywords: list[str]) -> int:
    text = f"{p.title} {p.title} {p.abstract}".lower()  # 标题计两次
    return sum(text.count(k.lower()) for k in keywords)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="回看天数")
    ap.add_argument("--no-llm", action="store_true", help="不调用 LLM（测试用）")
    ap.add_argument("--max-screen", type=int, default=None)
    ap.add_argument("--max-deep", type=int, default=None)
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    scfg = cfg["screening"]
    tz = ZoneInfo(cfg["site"].get("timezone", "Asia/Shanghai"))
    today = dt.datetime.now(tz).strftime("%Y-%m-%d")
    days = args.days or cfg["sources"].get("lookback_days", 4)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    max_screen = args.max_screen or scfg["max_screen_per_run"]

    seen = load_json(STATE, {})
    day_path = DATA / "daily" / f"{today}.json"
    day = load_json(day_path, {"date": today, "papers": []})
    # 每天的精读总数上限（同一天多次运行时扣除已做的）
    done_deep = sum(1 for x in day["papers"] if x.get("deep_read"))
    max_deep = max(0, scfg["max_deep_reads_per_day"] - done_deep)
    if args.max_deep is not None:
        max_deep = min(max_deep, args.max_deep)

    # 1. 抓取 + 去重
    papers = dedupe(fetch_all(cfg["sources"], since), seen)
    rss_kws = [k.lower() for k in (cfg["sources"].get("rss", {}).get("require_keywords") or [])]
    if rss_kws:
        n0 = len(papers)
        papers = [p for p in papers if p.source != "rss"
                  or any(k in f"{p.title} {p.abstract}".lower() for k in rss_kws)]
        print(f"[main] 期刊关键词预过滤：去掉 {n0 - len(papers)} 篇", flush=True)
    kws =(cfg["sources"].get("arxiv", {}).get("keywords") or []) + EXTRA_KEYWORDS
    for p in papers:
        p.keyword_hits = keyword_hits(p, kws)
    # arXiv / OpenAlex 已经按关键词检索过，优先于期刊 RSS 进入筛选名额
    papers.sort(key=lambda p: (p.source != "rss", p.keyword_hits), reverse=True)
    print(f"[main] 去重后新论文 {len(papers)} 篇，本次筛选 {min(len(papers), max_screen)} 篇", flush=True)
    papers = papers[:max_screen]
    if not papers:
        print("[main] 没有新论文")

    # 2. 补摘要（RSS 条目）
    for p in papers:
        if not p.abstract:
            enrich_from_openalex(p)

    # 3. 筛选
    llm = None
    if args.no_llm:
        for p in papers:
            p.score = float(min(10, p.keyword_hits))
            p.relevant = p.score >= scfg["relevant_threshold"]
            p.tags = ["其他"]
            p.reason = "测试模式：未调用 LLM，按关键词命中数打分"
        screened = papers
    else:
        from .llm import LLM, deep_read, screen_batch

        llm = LLM(cfg["llm"])
        bs = scfg.get("batch_size", 8)
        for i in range(0, len(papers), bs):
            screen_batch(llm, papers[i:i + bs], cfg["interests"], cfg["tags"], scfg["relevant_threshold"])
            print(f"[screen] {min(i + bs, len(papers))}/{len(papers)}", flush=True)
        screened = [p for p in papers if p.reason or p.tldr]  # 失败的批次下次重试

    # 4. 精读
    if llm:
        cands = sorted((p for p in screened if p.score >= scfg["deep_read_threshold"]),
                       key=lambda p: p.score, reverse=True)[:max_deep]
        for p in cands:
            print(f"[deep] {p.score:.1f} {p.title[:80]}", flush=True)
            text = get_fulltext(p, cfg["fulltext"]["max_chars"], cfg["fulltext"]["max_pdf_mb"])
            p.fulltext_used = bool(text)
            try:
                p.deep_read = deep_read(llm, p, cfg["interests"], text)
            except Exception as e:  # noqa: BLE001
                print(f"[deep] 失败: {e}", flush=True)

    # 5. 写入当天数据（同一天多次运行会合并）
    existing = {p["id"]: p for p in day["papers"]}
    for p in screened:
        existing[p.id] = p.to_dict()
    day["papers"] = sorted(existing.values(), key=lambda x: (bool(x.get("deep_read")), x["score"]), reverse=True)
    # 每天最多推荐 N 篇：精读过的必入选，其余按分数补足
    cap = scfg.get("max_relevant_per_day", 15)
    for i, x in enumerate(day["papers"]):
        x["relevant"] = bool(x.get("deep_read")) or (i < cap and x["score"] >= scfg["relevant_threshold"])
    day["papers"].sort(key=lambda x: x["score"], reverse=True)
    day["generated_at"] = dt.datetime.now(tz).isoformat(timespec="seconds")
    if screened or day_path.exists():
        dump_json(day_path, day)

    # 6. 更新索引
    days_list = []
    for f in sorted((DATA / "daily").glob("*.json"), reverse=True):
        d = load_json(f, {})
        ps = d.get("papers", [])
        days_list.append({
            "date": d.get("date", f.stem),
            "total": len(ps),
            "relevant": sum(1 for x in ps if x.get("relevant")),
            "deep": sum(1 for x in ps if x.get("deep_read")),
        })
    dump_json(DATA / "index.json", {
        "title": cfg["site"]["title"],
        "tags": cfg["tags"],
        "relevant_threshold": scfg["relevant_threshold"],
        "updated": dt.datetime.now(tz).isoformat(timespec="seconds"),
        "days": days_list,
    })

    # 7. 去重记录（测试模式不写，保留 180 天）
    if not args.no_llm:
        for p in screened:
            seen[p.id] = today
            seen["t:" + norm_title(p.title)] = today
        cutoff = (dt.datetime.now(tz) - dt.timedelta(days=180)).strftime("%Y-%m-%d")
        seen = {k: v for k, v in seen.items() if v >= cutoff}
        dump_json(STATE, seen)

    print(f"[main] 完成：本次筛选 {len(screened)} 篇；今日推荐 {sum(1 for x in day['papers'] if x['relevant'])} 篇，"
          f"精读 {sum(1 for x in day['papers'] if x.get('deep_read'))} 篇 -> {day_path}", flush=True)


if __name__ == "__main__":
    main()
