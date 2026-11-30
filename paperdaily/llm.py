"""OpenAI 兼容接口的 LLM 封装 + 筛选 / 精读提示词。"""
import json
import os
import re
import time

from .common import Paper

SCREEN_SYSTEM = """你是一名严谨的科研助理，负责帮一位 GIS 方向的研究者每天从新论文中挑出与其研究相关的文章。
你会收到研究者的兴趣画像和一批论文（标题+摘要）。请对每篇论文独立打分并给出判断。
评分标准（0-10）：
- 9-10：直接命中核心方向（GeoSQL/空间SQL生成、LLM 地学代码生成），必须精读
- 7-8：与核心方向高度相关，或是 Text-to-SQL / 代码生成中有明确可借鉴到 GeoSQL 的新方法、新 benchmark
- 5-6：属于 LLM4GIS 大方向或次要方向，值得浏览
- 3-4：沾边但借鉴价值有限
- 0-2：无关
只输出 JSON，不要输出其他文字。"""

SCREEN_USER_TMPL = """## 研究兴趣画像
{interests}

## 可选标签（tags 只能从中选 1-3 个）
{tags}

## 待筛选论文
{papers}

## 输出格式
{{"results": [{{"idx": 论文编号(整数), "score": 0-10 的数字(可一位小数), "tags": ["..."], "tldr": "一句话中文概括论文做了什么(≤60字)", "reason": "为什么相关/不相关，对我的研究(尤其 GeoSQL)有什么借鉴(≤80字)"}}]}}
必须覆盖全部 {n} 篇论文。"""

DEEP_SYSTEM = """你是一名资深的 GIS 与大模型交叉方向研究员，擅长精读论文并为同行撰写高质量的中文解读。
要求：忠于原文，不编造原文没有的数字和结论；关键术语保留英文；用 Markdown 输出；结构清晰、信息密度高。"""

DEEP_USER_TMPL = """## 读者的研究兴趣
{interests}

## 论文信息
标题：{title}
作者：{authors}
来源：{venue}  {published}
链接：{url}

## 论文内容（{content_kind}）
{content}

---
请按以下结构撰写中文精读（Markdown，二级标题用 ##）：

## 一句话总结
## 研究问题与动机
（要解决什么问题？现有方法的不足？）
## 方法详解
（核心思路、整体框架/流程、关键模块与技术细节；如有公式/算法，用文字讲清楚其作用）
## 数据集与实验
（数据集/benchmark、对比基线、评价指标、主要结果数字、消融实验的关键发现）
## 创新点与贡献
## 局限性与可疑之处
（作者承认的局限 + 你作为审稿人视角发现的问题）
## 对我的研究的启发
（结合读者兴趣，特别是 GeoSQL 生成与地学代码生成：哪些方法、数据构造方式、评测设计可以借鉴？可以怎么改造？给出 2-4 条具体可执行的想法）
## 值得关注的相关工作
（文中引用的、值得追读的 2-5 篇工作，若信息不足可省略）
{abstract_note}"""


class LLM:
    def __init__(self, cfg: dict):
        from openai import OpenAI

        key = os.environ.get("LLM_API_KEY")
        if not key:
            raise RuntimeError("缺少环境变量 LLM_API_KEY")
        self.client = OpenAI(
            api_key=key,
            base_url=os.environ.get("LLM_BASE_URL") or cfg.get("base_url"),
            timeout=300,
        )
        self.screen_model = os.environ.get("LLM_SCREEN_MODEL") or cfg["screen_model"]
        self.deep_model = os.environ.get("LLM_DEEP_MODEL") or cfg["deep_model"]
        self.cfg = cfg

    def chat(self, model, system, user, max_tokens, retries=3) -> str:
        last = None
        for i in range(retries):
            try:
                r = self.client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                    max_tokens=max_tokens,
                    temperature=self.cfg.get("temperature", 0.2),
                )
                return r.choices[0].message.content or ""
            except Exception as e:  # noqa: BLE001
                last = e
                print(f"[llm] 调用失败({i + 1}/{retries}): {e}", flush=True)
                time.sleep(5 * (i + 1))
        raise last


def _parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else {}


def screen_batch(llm: LLM, papers: list[Paper], interests: str, tags: list[str],
                 relevant_threshold: float) -> None:
    blocks = []
    for i, p in enumerate(papers):
        abstract = p.abstract[:2500] if p.abstract else "（无摘要，仅根据标题判断）"
        blocks.append(f"[{i}] 标题：{p.title}\n来源：{p.venue}\n摘要：{abstract}")
    user = SCREEN_USER_TMPL.format(interests=interests.strip(), tags="、".join(tags),
                                   papers="\n\n".join(blocks), n=len(papers))
    try:
        data = _parse_json(llm.chat(llm.screen_model, SCREEN_SYSTEM, user,
                                    llm.cfg.get("screen_max_tokens", 2000)))
    except Exception as e:  # noqa: BLE001
        print(f"[screen] 批次失败: {e}", flush=True)
        return
    for r in data.get("results", []):
        try:
            p = papers[int(r["idx"])]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        try:
            p.score = float(r.get("score", 0))
        except (TypeError, ValueError):
            p.score = 0.0
        p.tags = [t for t in r.get("tags", []) if t in tags][:3] or ["其他"]
        p.tldr = str(r.get("tldr", ""))[:200]
        p.reason = str(r.get("reason", "") or "（未给出理由）")[:300]
        p.relevant = p.score >= relevant_threshold


def deep_read(llm: LLM, p: Paper, interests: str, fulltext: str) -> str:
    if fulltext:
        content, kind, note = fulltext, "全文提取，可能有排版噪声", ""
    else:
        content = p.abstract or "（无摘要）"
        kind = "仅摘要，未能获取全文"
        note = "\n注意：只拿到了摘要，请在开头用引用块注明“本解读仅基于摘要”，不要臆测实验细节，无法确定的部分写“摘要未提及”。"
    user = DEEP_USER_TMPL.format(
        interests=interests.strip(), title=p.title, authors=", ".join(p.authors[:12]),
        venue=p.venue, published=p.published, url=p.url, content=content,
        content_kind=kind, abstract_note=note)
    return llm.chat(llm.deep_model, DEEP_SYSTEM, user, llm.cfg.get("deep_max_tokens", 6000))
