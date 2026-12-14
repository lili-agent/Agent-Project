"""FastAPI 后端：会话管理、SSE 流式对话、知识库管理、工单查询。

启动：uvicorn api:app --host 127.0.0.1 --port 8601 --reload
文档：http://127.0.0.1:8601/docs
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

import agent as agent_module
import db
import knowledge
from config import API_TOKEN, MAX_CONTEXT_CHARS, MODEL_NAME

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("cs-api")


def _warm_kb() -> None:
    try:
        if db.kb_count() == 0:
            logger.info("知识库为空，开始首次建索引…")
            stats = knowledge.index_knowledge(force=False, verbose=True)
            logger.info("知识库索引完成：%s", stats)
    except Exception as exc:  # 建索引失败不应该阻塞服务启动
        logger.warning("知识库建索引失败：%s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    asyncio.create_task(asyncio.to_thread(_warm_kb))
    yield


app = FastAPI(title="Atguigu 客服 Agent API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def access_log(request, call_next):
    request_id = uuid.uuid4().hex[:8]
    start = time.perf_counter()
    response = await call_next(request)
    cost = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = request_id
    logger.info("%s %s %s -> %s %.1fms", request_id, request.method, request.url.path, response.status_code, cost)
    return response


def require_token(x_api_token: str | None = Header(default=None)) -> None:
    if API_TOKEN and x_api_token != API_TOKEN:
        raise HTTPException(status_code=401, detail="无效的 API Token")


# ---------------------------------------------------------------- 请求模型
class SessionIn(BaseModel):
    customer_id: str = Field(..., min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=80)


class ChatIn(BaseModel):
    customer_id: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=MAX_CONTEXT_CHARS)


class RenameIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)


# ---------------------------------------------------------------- 基础接口
@app.get("/")
def root():
    return {"service": "Atguigu 客服 Agent", "docs": "/docs", "health": "/api/health"}


@app.get("/api/health")
def health():
    return {
        "status": "ok" if db.ping() else "degraded",
        "model": MODEL_NAME,
        "kb_chunks": db.kb_count(),
        "kb_updated_at": db.kb_updated_at(),
    }


# ---------------------------------------------------------------- 会话
@app.post("/api/sessions", dependencies=[Depends(require_token)])
def create_session(body: SessionIn):
    return db.create_session(body.customer_id, body.title or "新对话")


@app.get("/api/sessions", dependencies=[Depends(require_token)])
def list_sessions(customer_id: str = Query(..., min_length=1)):
    return db.list_sessions(customer_id)


@app.get("/api/sessions/{session_id}", dependencies=[Depends(require_token)])
def get_session(session_id: str):
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(404, "会话不存在")
    return session


@app.delete("/api/sessions/{session_id}", dependencies=[Depends(require_token)])
def delete_session(session_id: str):
    if not db.delete_session(session_id):
        raise HTTPException(404, "会话不存在")
    return {"ok": True}


@app.patch("/api/sessions/{session_id}", dependencies=[Depends(require_token)])
def rename_session(session_id: str, body: RenameIn):
    if not db.get_session(session_id):
        raise HTTPException(404, "会话不存在")
    db.rename_session(session_id, body.title)
    return {"ok": True}


@app.get("/api/sessions/{session_id}/messages", dependencies=[Depends(require_token)])
def get_messages(session_id: str):
    if not db.get_session(session_id):
        raise HTTPException(404, "会话不存在")
    return db.get_messages(session_id)


# ---------------------------------------------------------------- 对话（SSE 流式）
@app.post("/api/sessions/{session_id}/chat", dependencies=[Depends(require_token)])
async def chat(session_id: str, body: ChatIn):
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(404, "会话不存在")
    if session["customer_id"] != body.customer_id:
        raise HTTPException(403, "该会话不属于此客户")

    async def event_stream():
        try:
            async for event in agent_module.stream_reply(session_id, body.customer_id, body.message):
                yield {"event": event["type"], "data": json.dumps(event, ensure_ascii=False)}
        except Exception as exc:  # 兜底：把异常变成 error 事件，前端能显示
            logger.exception("chat 失败")
            yield {"event": "error", "data": json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False)}

    return EventSourceResponse(event_stream(), ping=15)


# ---------------------------------------------------------------- 知识库管理
@app.get("/api/kb/stats", dependencies=[Depends(require_token)])
def kb_stats():
    return knowledge.stats()


@app.post("/api/kb/reindex", dependencies=[Depends(require_token)])
def kb_reindex(force: bool = True):
    return knowledge.index_knowledge(force=force)


# ---------------------------------------------------------------- 客户 / 工单
@app.get("/api/customers/{customer_id}", dependencies=[Depends(require_token)])
def customer(customer_id: str):
    return {"customer_id": customer_id, "facts": db.get_customer_facts(customer_id)}


@app.get("/api/tickets", dependencies=[Depends(require_token)])
def tickets(customer_id: str | None = None, limit: int = Query(20, ge=1, le=100)):
    return db.list_tickets(customer_id, limit)
