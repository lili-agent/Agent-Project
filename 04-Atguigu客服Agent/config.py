"""Atguigu 客服 Agent —— 全局配置。

所有可调参数集中在这里，方便部署时用环境变量覆盖，而不用改代码。
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------- 路径
BASE_DIR = Path(__file__).resolve().parent
# 优先用项目目录里的 .env，其次用上级目录（Agent-Project/.env）
for _env_file in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

KNOWLEDGE_FILE = BASE_DIR / "knowledge.txt"

# ---------------------------------------------------------------- 模型
MODEL_NAME = os.getenv("CS_MODEL", os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash"))
# 关掉思考模式：客服场景要的是快，而不是长篇推理
DISABLE_THINKING = os.getenv("DEEPSEEK_DISABLE_THINKING", "true").lower() != "false"

# ---------------------------------------------------------------- 向量与检索
EMBED_MODEL = os.getenv("CS_EMBED_MODEL", "BAAI/bge-m3")
EMBED_DIM = 1024  # BGE-M3 固定 1024 维
TOP_K = int(os.getenv("CS_TOP_K", "4"))
MIN_SCORE = float(os.getenv("CS_MIN_SCORE", "0.25"))

# 向量召回后可选地走一次重排（SiliconFlow BAAI/bge-reranker-v2-m3），显著提升命中精度
RERANK_ENABLED = os.getenv("CS_RERANK", "true").lower() != "false"
RERANK_MODEL = os.getenv("CS_RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_CANDIDATES = int(os.getenv("CS_RERANK_CANDIDATES", "8"))
RERANK_MIN_SCORE = float(os.getenv("CS_RERANK_MIN_SCORE", "0.05"))

# ---------------------------------------------------------------- 记忆
MAX_PAIRS_HISTORY = int(os.getenv("CS_MAX_PAIRS", "8"))   # 短期记忆：最近 8 轮
MAX_CONTEXT_CHARS = int(os.getenv("CS_MAX_CHARS", "12000"))
MAX_HISTORY_MESSAGES = MAX_PAIRS_HISTORY * 2

# ---------------------------------------------------------------- 服务
API_HOST = os.getenv("CS_API_HOST", "127.0.0.1")
API_PORT = int(os.getenv("CS_API_PORT", "8601"))
API_BASE = os.getenv("CS_API_BASE", f"http://{API_HOST}:{API_PORT}")
WEB_PORT = int(os.getenv("CS_WEB_PORT", "8503"))
# 为空表示不鉴权（本地演示）；线上部署务必设置
API_TOKEN = os.getenv("CS_API_TOKEN", "")

DB_URL = os.getenv("DB_URL", "")

if not DB_URL:
    raise RuntimeError("缺少 DB_URL，请在 Agent-Project/.env 中配置 PostgreSQL 连接串")
