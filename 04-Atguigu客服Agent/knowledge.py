"""知识库：解析 knowledge.txt → 语义切片 → 向量化入库（PostgreSQL）→ 余弦检索。

切片策略（比 notebook 里纯按字符切更贴近客服场景）
----------------------------------------------------
1. 先按 ``==============`` 分隔线切出 9 个业务章节，标题跟着切片走，避免“断章取义”；
2. “九、典型客服问答口径”按「问：/答：」成对切片，一问一答即一个独立单元；
3. 其余章节按空行分段、贪心打包到 450 字以内（超出则按句号再切）。

检索
----
向量存 ``kb_chunks.embedding double precision[]``，启动时读进内存做 numpy 余弦相似度。
几十～几千条切片都很快；数据量再大就换 pgvector / Milvus（README 有说明）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

import db
from config import (
    KNOWLEDGE_FILE,
    MIN_SCORE,
    RERANK_CANDIDATES,
    RERANK_ENABLED,
    RERANK_MIN_SCORE,
    RERANK_MODEL,
    TOP_K,
)
from embeddings import get_embedder

SECTION_RE = re.compile(r"^[一二三四五六七八九十]+、")
QA_SECTION_KEYWORD = "典型客服问答"
MAX_CHUNK_CHARS = 450


@dataclass
class Hit:
    chunk_index: int
    title: str
    content: str
    score: float
    source: str = "knowledge.txt"


# ---------------------------------------------------------------- 解析
def _is_title_segment(seg: str) -> bool:
    lines = [ln for ln in seg.splitlines() if ln.strip()]
    return len(lines) == 1 and bool(SECTION_RE.match(lines[0].strip()))


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=。)", text)
    return [p for p in parts if p.strip()]


def _pack_paragraphs(paragraphs: list[str], limit: int = MAX_CHUNK_CHARS) -> list[str]:
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(para) > limit:
            for sent in _split_sentences(para):
                if len(buf) + len(sent) <= limit:
                    buf += sent
                else:
                    if buf:
                        chunks.append(buf)
                    buf = sent
            continue
        if len(buf) + len(para) + 2 <= limit:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            if buf:
                chunks.append(buf)
            buf = para
    if buf:
        chunks.append(buf)
    return chunks


def split_knowledge(text: str) -> list[dict[str, str]]:
    """返回 [{"title": 章节标题, "content": 片段正文}]"""
    segments = re.split(r"\n=+\n", text)
    title = "文档说明"
    bodies: dict[str, list[str]] = {}
    order: list[str] = []

    for seg in segments:
        seg = seg.strip("\n")
        if not seg.strip():
            continue
        if _is_title_segment(seg):
            title = seg.strip()
            if title not in bodies:
                bodies[title] = []
                order.append(title)
        else:
            if title not in bodies:
                bodies[title] = []
                order.append(title)
            bodies[title].append(seg)

    items: list[dict[str, str]] = []
    for title in order:
        body = "\n\n".join(bodies[title]).strip()
        if not body:
            continue
        if QA_SECTION_KEYWORD in title:
            pairs = re.findall(r"问：(.+?)\n答：(.+?)(?=\n问：|\Z)", body, flags=re.S)
            if pairs:
                for q, a in pairs:
                    items.append({"title": title, "content": f"问：{q.strip()}\n答：{a.strip()}"})
                continue
        paragraphs = re.split(r"\n\s*\n", body)
        for chunk in _pack_paragraphs(paragraphs):
            if chunk.strip():
                items.append({"title": title, "content": chunk.strip()})
    return items


# ---------------------------------------------------------------- 建索引
def index_knowledge(force: bool = False, verbose: bool = True) -> dict[str, Any]:
    if not force and db.kb_count() > 0:
        return {"skipped": True, "chunks": db.kb_count(), "updated_at": str(db.kb_updated_at())}

    text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    items = split_knowledge(text)
    if not items:
        raise RuntimeError(f"{KNOWLEDGE_FILE} 没有解析出任何切片")

    embedder = get_embedder()
    payload = []
    for i, item in enumerate(items):
        embedding = embedder.embed_query(f"{item['title']}\n{item['content']}")
        payload.append(
            {
                "chunk_index": i,
                "title": item["title"],
                "content": item["content"],
                "embedding": [float(x) for x in embedding],
                "source": KNOWLEDGE_FILE.name,
            }
        )
        if verbose:
            print(f"  [{i + 1}/{len(items)}] {item['title']} ({len(item['content'])} 字)")

    db.kb_replace_chunks(payload)
    invalidate_cache()
    stats = {"skipped": False, "chunks": len(payload), "updated_at": str(db.kb_updated_at())}
    if verbose:
        print(f"✅ 已写入 {len(payload)} 个切片")
    return stats


# ---------------------------------------------------------------- 检索
_cache: dict[str, Any] = {"matrix": None, "meta": None, "mtime": None}


def invalidate_cache() -> None:
    _cache["matrix"] = None
    _cache["meta"] = None
    _cache["mtime"] = None


def _load_cache() -> tuple[np.ndarray, list[dict[str, Any]]]:
    mtime = db.kb_updated_at()
    if _cache["matrix"] is None or _cache["mtime"] != mtime:
        rows = db.kb_load_chunks()
        if not rows:
            _cache["matrix"] = np.zeros((0, 1), dtype=np.float32)
            _cache["meta"] = []
        else:
            _cache["matrix"] = np.asarray([r["embedding"] for r in rows], dtype=np.float32)
            _cache["meta"] = [
                {"chunk_index": r["chunk_index"], "title": r["title"], "content": r["content"], "source": r["source"]}
                for r in rows
            ]
            _cache["mtime"] = mtime
    return _cache["matrix"], _cache["meta"]


def search(query: str, k: int | None = None, min_score: float | None = None) -> list[Hit]:
    k = k or TOP_K
    min_score = MIN_SCORE if min_score is None else min_score
    matrix, meta = _load_cache()
    if matrix.size == 0:
        return []
    q = get_embedder().embed_query(query)
    scores = matrix @ q
    candidates = max(k, RERANK_CANDIDATES) if RERANK_ENABLED else k
    order = np.argsort(-scores)[:candidates]
    hits = []
    for idx in order:
        if float(scores[idx]) < min_score:
            continue
        m = meta[int(idx)]
        hits.append(Hit(m["chunk_index"], m["title"], m["content"], float(scores[idx]), m["source"]))
    if RERANK_ENABLED and hits:
        reranked = _rerank(query, hits)
        if reranked is not None:
            return reranked[:k]
    return hits[:k]


def _rerank(query: str, hits: list[Hit]) -> list[Hit] | None:
    """调用重排模型对候选片段重新打分；失败时返回 None，由调用方回退到向量分数。"""
    import os

    import httpx

    base_url = os.getenv("SILICONFLOW_BASE_URL", "").rstrip("/")
    api_key = os.getenv("SILICONFLOW_API_KEY", "")
    if not base_url or not api_key:
        return None
    try:
        resp = httpx.post(
            f"{base_url}/rerank",
            json={
                "model": RERANK_MODEL,
                "query": query,
                "documents": [h.content for h in hits],
                "top_n": len(hits),
                "return_documents": False,
            },
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        reranked = []
        for item in results:
            hit = hits[int(item["index"])]
            reranked.append(Hit(hit.chunk_index, hit.title, hit.content, float(item["relevance_score"]), hit.source))
        reranked.sort(key=lambda h: h.score, reverse=True)
        kept = [h for h in reranked if h.score >= RERANK_MIN_SCORE]
        return kept or None
    except Exception:
        return None


def format_hits(hits: list[Hit]) -> str:
    if not hits:
        return "（知识库没有检索到相关内容）"
    blocks = []
    for i, hit in enumerate(hits, 1):
        blocks.append(f"[片段{i}] 来源：{hit.title}，相似度 {hit.score:.3f}\n{hit.content}")
    return "\n\n".join(blocks)


def stats() -> dict[str, Any]:
    return {"chunks": db.kb_count(), "updated_at": str(db.kb_updated_at()), "file": str(KNOWLEDGE_FILE)}


if __name__ == "__main__":
    import sys

    force = "--force" in sys.argv
    db.init_db()
    print(index_knowledge(force=force))
    db._pool.close()
