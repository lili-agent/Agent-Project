"""PostgreSQL 数据层：会话 / 消息 / 客户长期记忆 / 订单 / 工单 / 知识库向量。

设计要点
--------
* 所有业务数据都落在同一个 PostgreSQL（langchain_db）里，表统一加 ``cs_`` 前缀。
* 知识库切片的向量以 ``double precision[]`` 存储（这台服务器没有 pgvector 扩展），
  检索时在 Python 侧用 numpy 做余弦相似度——对几百条切片完全够用，且不引入新服务。
* 每次建连接都从连接池取，FastAPI / Streamlit 两个进程可安全共用。
"""

from __future__ import annotations

import atexit
import functools
import time
import uuid
from datetime import datetime
from typing import Any, Iterable

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from config import DB_URL

SCHEMA_SQL = """
create table if not exists cs_sessions (
    id text primary key,
    customer_id text not null,
    title text not null default '新对话',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index if not exists idx_cs_sessions_customer on cs_sessions (customer_id, updated_at desc);

create table if not exists cs_messages (
    id bigserial primary key,
    session_id text not null references cs_sessions(id) on delete cascade,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    meta jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);
create index if not exists idx_cs_messages_session on cs_messages (session_id, id);

create table if not exists cs_customers (
    customer_id text primary key,
    name text,
    facts jsonb not null default '{"items": []}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists cs_orders (
    order_id text primary key,
    customer_id text not null,
    plan text not null,
    amount numeric(10, 2) not null,
    status text not null,
    purchase_at timestamptz not null,
    monthly_quota int,
    ai_used int not null default 0
);

create table if not exists cs_tickets (
    id bigserial primary key,
    customer_id text not null,
    session_id text,
    subject text not null,
    detail text not null default '',
    status text not null default 'open',
    created_at timestamptz not null default now()
);

create table if not exists kb_chunks (
    id serial primary key,
    chunk_index int not null unique,
    title text not null,
    content text not null,
    embedding double precision[] not null,
    source text not null default 'knowledge.txt',
    updated_at timestamptz not null default now()
);
"""

# 演示用订单：覆盖“7 天内可退 / 用量超 50% 不退 / 已退款”三种典型情况
SEED_ORDERS_SQL = """
insert into cs_orders (order_id, customer_id, plan, amount, status, purchase_at, monthly_quota, ai_used)
values
    ('A1002', 'demo-user', '基础版（月付）', 99.00,  'paid',    now() - interval '3 days',  5000, 400),
    ('A1001', 'demo-user', '专业版（年付）', 2388.00, 'paid',    now() - interval '20 days', 30000, 18600),
    ('A1003', 'demo-user', '专业版（月付）', 199.00, 'paid',    now() - interval '6 days',  30000, 9000),
    ('A1004', 'demo-user', '基础版（月付）', 99.00,  'refunded', now() - interval '60 days', 5000, 1200)
on conflict (order_id) do nothing;
"""

_pool: ConnectionPool | None = None


def _retry_db(func):
    """连接被服务端断开（空闲超时/重启）时，换新连接重试一次。"""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            time.sleep(0.3)
            return func(*args, **kwargs)

    return wrapper


def init_db() -> None:
    """建表 + 灌演示订单，幂等。"""
    global _pool
    _pool = ConnectionPool(
        DB_URL,
        min_size=1,
        max_size=8,
        open=True,
        check=ConnectionPool.check_connection,  # 取连接前先探活
        max_idle=60,  # 空闲超过 60 秒的连接主动回收，避开服务端空闲超时
        reconnect_timeout=30,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )
    with _pool.connection() as conn:
        conn.execute(SCHEMA_SQL)
        conn.execute(SEED_ORDERS_SQL)


def _pool_or_init() -> ConnectionPool:
    if _pool is None:
        init_db()
    assert _pool is not None
    return _pool


def ping() -> bool:
    try:
        with _pool_or_init().connection() as conn:
            conn.execute("select 1")
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 会话 / 消息
def create_session(customer_id: str, title: str = "新对话") -> dict[str, Any]:
    sid = uuid.uuid4().hex[:16]
    with _pool_or_init().connection() as conn:
        row = conn.execute(
            "insert into cs_sessions (id, customer_id, title) values (%s, %s, %s) returning *",
            (sid, customer_id, title),
        ).fetchone()
    assert row is not None
    return dict(row)


def list_sessions(customer_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with _pool_or_init().connection() as conn:
        rows = conn.execute(
            """select s.*, (select count(*) from cs_messages m where m.session_id = s.id) as msg_count
               from cs_sessions s where s.customer_id = %s
               order by s.updated_at desc limit %s""",
            (customer_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str) -> dict[str, Any] | None:
    with _pool_or_init().connection() as conn:
        row = conn.execute("select * from cs_sessions where id = %s", (session_id,)).fetchone()
    return dict(row) if row else None


def delete_session(session_id: str) -> bool:
    with _pool_or_init().connection() as conn:
        cur = conn.execute("delete from cs_sessions where id = %s", (session_id,))
        return cur.rowcount > 0


def rename_session(session_id: str, title: str) -> None:
    with _pool_or_init().connection() as conn:
        conn.execute("update cs_sessions set title = %s, updated_at = now() where id = %s", (title, session_id))


def add_message(session_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> int:
    with _pool_or_init().connection() as conn:
        row = conn.execute(
            "insert into cs_messages (session_id, role, content, meta) values (%s, %s, %s, %s) returning id",
            (session_id, role, content, Jsonb(meta or {})),
        ).fetchone()
        conn.execute("update cs_sessions set updated_at = now() where id = %s", (session_id,))
    assert row is not None
    return int(row["id"])


def get_messages(session_id: str) -> list[dict[str, Any]]:
    with _pool_or_init().connection() as conn:
        rows = conn.execute(
            "select id, role, content, meta, created_at from cs_messages where session_id = %s order by id",
            (session_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 长期记忆（客户画像）
def get_customer_facts(customer_id: str) -> list[str]:
    with _pool_or_init().connection() as conn:
        row = conn.execute("select facts from cs_customers where customer_id = %s", (customer_id,)).fetchone()
    if not row:
        return []
    facts = row["facts"] or {}
    items = facts.get("items", []) if isinstance(facts, dict) else []
    return [str(x) for x in items]


def add_customer_fact(customer_id: str, fact: str, name: str | None = None) -> list[str]:
    fact = fact.strip()
    with _pool_or_init().connection() as conn:
        with conn.transaction():
            row = conn.execute(
                "select facts from cs_customers where customer_id = %s for update", (customer_id,)
            ).fetchone()
            items: list[str] = []
            if row and isinstance(row["facts"], dict):
                items = [str(x) for x in row["facts"].get("items", [])]
            if fact and fact not in items:
                items.append(fact)
                items = items[-30:]  # 只保留最近 30 条，避免无限膨胀
            conn.execute(
                """insert into cs_customers (customer_id, name, facts) values (%s, %s, %s)
                   on conflict (customer_id) do update
                   set facts = excluded.facts, name = coalesce(excluded.name, cs_customers.name), updated_at = now()""",
                (customer_id, name, Jsonb({"items": items})),
            )
    return items


# ---------------------------------------------------------------- 订单 / 工单
def get_order(order_id: str) -> dict[str, Any] | None:
    with _pool_or_init().connection() as conn:
        row = conn.execute("select * from cs_orders where upper(order_id) = upper(%s)", (order_id.strip(),)).fetchone()
    return dict(row) if row else None


def create_ticket(customer_id: str, session_id: str | None, subject: str, detail: str = "") -> dict[str, Any]:
    with _pool_or_init().connection() as conn:
        row = conn.execute(
            """insert into cs_tickets (customer_id, session_id, subject, detail)
               values (%s, %s, %s, %s) returning *""",
            (customer_id, session_id, subject, detail),
        ).fetchone()
    assert row is not None
    return dict(row)


def list_tickets(customer_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    with _pool_or_init().connection() as conn:
        if customer_id:
            rows = conn.execute(
                "select * from cs_tickets where customer_id = %s order by id desc limit %s",
                (customer_id, limit),
            ).fetchall()
        else:
            rows = conn.execute("select * from cs_tickets order by id desc limit %s", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 知识库
def _vec_literal(vec: Iterable[float]) -> str:
    return "{" + ",".join(f"{x:.7f}" for x in vec) + "}"


def kb_replace_chunks(chunks: list[dict[str, Any]]) -> int:
    """整表替换（重建索引时调用）。每个 chunk: {chunk_index,title,content,embedding}"""
    with _pool_or_init().connection() as conn:
        with conn.transaction():
            conn.execute("delete from kb_chunks")
            for c in chunks:
                conn.execute(
                    """insert into kb_chunks (chunk_index, title, content, embedding, source, updated_at)
                       values (%s, %s, %s, %s::double precision[], %s, now())""",
                    (
                        c["chunk_index"],
                        c["title"],
                        c["content"],
                        _vec_literal(c["embedding"]),
                        c.get("source", "knowledge.txt"),
                    ),
                )
    return len(chunks)


def kb_load_chunks() -> list[dict[str, Any]]:
    with _pool_or_init().connection() as conn:
        rows = conn.execute(
            "select chunk_index, title, content, embedding, source from kb_chunks order by chunk_index"
        ).fetchall()
    return [dict(r) for r in rows]


def kb_count() -> int:
    with _pool_or_init().connection() as conn:
        row = conn.execute("select count(*) as n from kb_chunks").fetchone()
    return int(row["n"]) if row else 0


def kb_updated_at() -> datetime | None:
    with _pool_or_init().connection() as conn:
        row = conn.execute("select max(updated_at) as t from kb_chunks").fetchone()
    return row["t"] if row else None


# 对外函数统一套“断线重试”：远程 PG 会因空闲超时/重启踢掉池里的旧连接，
# 首次失败后换新连接重试一次即可，避免线上偶发 500。
for _name in (
    "ping",
    "create_session",
    "list_sessions",
    "get_session",
    "delete_session",
    "rename_session",
    "add_message",
    "get_messages",
    "get_customer_facts",
    "add_customer_fact",
    "get_order",
    "create_ticket",
    "list_tickets",
    "kb_replace_chunks",
    "kb_load_chunks",
    "kb_count",
    "kb_updated_at",
):
    globals()[_name] = _retry_db(globals()[_name])
del _name


def close_pool() -> None:
    if _pool is not None:
        _pool.close()


atexit.register(close_pool)
