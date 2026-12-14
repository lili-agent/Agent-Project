"""Embedding 客户端（SiliconFlow 的 BGE-M3，1024 维）。

直接走 OpenAI 兼容的 /v1/embeddings 接口（encoding_format="float"）。
注意：早期用 ``langchain.embeddings.init_embeddings`` 包一层时，向量语义会明显失真
（同一段文字经 LangChain 与 SDK 得到的向量余弦只有 0.3），因此这里不用那层封装。
"""

from __future__ import annotations

import os
import time

import numpy as np
from dotenv import load_dotenv
from openai import OpenAI

from config import BASE_DIR

load_dotenv(BASE_DIR / ".env", override=False)
load_dotenv(BASE_DIR.parent / ".env", override=False)

EMBED_MODEL = os.getenv("CS_EMBED_MODEL", "BAAI/bge-m3")
BATCH_SIZE = 16


class Embedder:
    def __init__(self) -> None:
        self.model_name = os.getenv("CS_EMBED_MODEL", EMBED_MODEL)
        self.client = OpenAI(
            api_key=os.getenv("SILICONFLOW_API_KEY"),
            base_url=os.getenv("SILICONFLOW_BASE_URL"),
            timeout=60.0,
            max_retries=2,
        )
        self.dim = int(os.getenv("CS_EMBED_DIM", "1024"))

    @staticmethod
    def _norm(vec: list[float]) -> np.ndarray:
        arr = np.asarray(vec, dtype=np.float32)
        n = np.linalg.norm(arr)
        return arr / n if n else arr

    def _embed(self, texts: list[str]) -> list[np.ndarray]:
        vectors: list[np.ndarray] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            for attempt in range(3):
                try:
                    resp = self.client.embeddings.create(
                        model=self.model_name, input=batch, encoding_format="float"
                    )
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(1.5 * (attempt + 1))
            vectors.extend(self._norm(d.embedding) for d in resp.data)
        return vectors

    def embed_documents(self, texts: list[str]) -> list[np.ndarray]:
        return self._embed(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([text])[0]


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder
