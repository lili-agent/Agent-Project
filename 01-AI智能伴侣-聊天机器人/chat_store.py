# -*- coding: utf-8 -*-
"""
chat_store.py —— AI 伴侣聊天记录的持久化层

设计思路：
1. 会话表 ai_chat_sessions 只存“元数据”：会话 ID、标题、人设（昵称/性格）、模型、时间；
2. 消息表 ai_chat_messages 存每一句对话，按自增 id 升序即对话顺序；
3. 两表用外键 + ON DELETE CASCADE 关联，删除会话时消息自动清理；
4. 同时提供 ChatStore（PostgreSQL）和 MemoryStore（内存）两套实现，
   接口完全一致，业务代码不用关心底层是数据库还是内存。

首次连接数据库时会自动建表（CREATE TABLE IF NOT EXISTS，幂等，可重复执行）。
如果你更喜欢用 LangGraph 的 PostgresSaver 存 Agent 状态，那是另一条路线；
本项目存的是“可读、可查、可导出”的聊天记录，两者并不冲突。
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

__all__ = [
    "Session",
    "Message",
    "ChatStore",
    "MemoryStore",
    "new_session_id",
]


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class Session:
    """一个聊天会话（相当于 5.ai_partner2.py 里的一个 sessions/*.json 文件）。"""

    id: str
    title: str
    ai_name: str
    ai_character: str
    model: str | None
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


@dataclass
class Message:
    """一条聊天消息。"""

    id: int
    session_id: str
    role: str  # user / assistant
    content: str
    created_at: datetime


def new_session_id() -> str:
    """生成人类可读的会话 ID，例如 20261212-143500-4f2a。"""
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


# ---------------------------------------------------------------------------
# 建表语句
# ---------------------------------------------------------------------------
_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS ai_chat_sessions (
        id           TEXT        PRIMARY KEY,
        title        TEXT        NOT NULL DEFAULT '新对话',
        ai_name      TEXT        NOT NULL DEFAULT '西西',
        ai_character TEXT        NOT NULL DEFAULT '',
        model        TEXT,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_chat_messages (
        id         BIGSERIAL   PRIMARY KEY,
        session_id TEXT        NOT NULL
                               REFERENCES ai_chat_sessions(id) ON DELETE CASCADE,
        role       TEXT        NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
        content    TEXT        NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_ai_chat_messages_session
        ON ai_chat_messages (session_id, id)
    """,
)


def _normalize_dsn(dsn: str) -> str:
    """兼容部分平台给出的 postgres:// 前缀。"""
    dsn = dsn.strip()
    if dsn.startswith("postgres://"):
        return "postgresql://" + dsn[len("postgres://"):]
    return dsn


def _explain_connect_error(exc: Exception) -> str:
    """把底层连接异常翻译成一句能直接照着排查的话。"""
    text = str(exc).strip()
    text = text.splitlines()[0] if text else "未知错误"
    lowered = text.lower()
    if "password authentication" in lowered or "认证" in text:
        return f"密码或用户名不正确（{text}）"
    if "does not exist" in lowered and "database" in lowered:
        return f"数据库不存在（{text}）"
    if "connection refused" in lowered or "无法连接" in text:
        return f"目标端口没有响应，检查服务器是否启动、安全组是否放行（{text}）"
    if "timeout" in lowered or "timed out" in lowered:
        return f"连接超时，检查公网 IP、安全组和防火墙（{text}）"
    return text


def _row_to_session(row: dict) -> Session:
    return Session(
        id=row["id"],
        title=row["title"],
        ai_name=row["ai_name"],
        ai_character=row["ai_character"],
        model=row.get("model"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        message_count=int(row.get("message_count") or 0),
    )


def _row_to_message(row: dict) -> Message:
    return Message(
        id=row["id"],
        session_id=row["session_id"],
        role=row["role"],
        content=row["content"],
        created_at=row["created_at"],
    )


# ---------------------------------------------------------------------------
# PostgreSQL 实现
# ---------------------------------------------------------------------------
class ChatStore:
    """基于 PostgreSQL 的聊天记录存储（连接池 + 自动建表）。"""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 4) -> None:
        self._dsn = _normalize_dsn(dsn)
        self._pool = ConnectionPool(
            self._dsn,
            min_size=min_size,
            max_size=max_size,
            open=False,  # 显式 open，方便把“连不上”的错误暴露在启动阶段
            timeout=10,
            kwargs={"row_factory": dict_row, "application_name": "ai_partner_cli"},
        )

    # ---- 生命周期 --------------------------------------------------------
    def open(self, timeout: float = 10.0) -> None:
        """连接数据库并确保表结构存在。"""
        # 先用单连接做一次预检：网络/认证错误能立刻给出明确原因，
        # 而不是等连接池后台线程重试 10 秒后抛一个笼统的 PoolTimeout。
        try:
            with psycopg.connect(self._dsn, connect_timeout=5):
                pass
        except psycopg.Error as exc:
            self.close()
            raise psycopg.OperationalError(_explain_connect_error(exc)) from exc
        self._pool.open(wait=True, timeout=timeout)
        try:
            self.ensure_schema()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._pool.close()

    def describe(self) -> str:
        """给界面显示用的安全连接描述（不包含密码）。"""
        try:
            info = conninfo_to_dict(self._dsn)
        except Exception:
            return "PostgreSQL"
        return "PostgreSQL · {host}:{port}/{dbname}".format(
            host=info.get("host", "?"),
            port=info.get("port", "5432"),
            dbname=info.get("dbname", "?"),
        )

    def ensure_schema(self) -> None:
        with self._pool.connection() as conn:
            for statement in _SCHEMA_STATEMENTS:
                conn.execute(statement)

    # ---- 会话 ------------------------------------------------------------
    def create_session(
        self,
        session_id: str,
        ai_name: str,
        ai_character: str,
        title: str = "新对话",
        model: str | None = None,
    ) -> Session:
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO ai_chat_sessions (id, title, ai_name, ai_character, model)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING *
                """,
                (session_id, title, ai_name, ai_character, model),
            ).fetchone()
        return _row_to_session(row)

    def get_session(self, session_id: str) -> Session | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       (SELECT count(*) FROM ai_chat_messages m
                         WHERE m.session_id = s.id) AS message_count
                  FROM ai_chat_sessions s
                 WHERE s.id = %s
                """,
                (session_id,),
            ).fetchone()
        return _row_to_session(row) if row else None

    def list_sessions(self, limit: int = 20) -> list[Session]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       COALESCE(c.n, 0) AS message_count
                  FROM ai_chat_sessions s
                  LEFT JOIN (
                        SELECT session_id, count(*) AS n
                          FROM ai_chat_messages
                         GROUP BY session_id
                  ) c ON c.session_id = s.id
                 ORDER BY s.updated_at DESC
                 LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [_row_to_session(r) for r in rows]

    def update_title(self, session_id: str, title: str) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                "UPDATE ai_chat_sessions SET title = %s WHERE id = %s",
                (title, session_id),
            )

    def update_persona(self, session_id: str, ai_name: str, ai_character: str) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                "UPDATE ai_chat_sessions SET ai_name = %s, ai_character = %s WHERE id = %s",
                (ai_name, ai_character, session_id),
            )

    def delete_session(self, session_id: str) -> bool:
        """删除会话；由于外键是 ON DELETE CASCADE，消息会一起删除。"""
        with self._pool.connection() as conn:
            cur = conn.execute("DELETE FROM ai_chat_sessions WHERE id = %s", (session_id,))
            return cur.rowcount > 0

    # ---- 消息 ------------------------------------------------------------
    def add_message(self, session_id: str, role: str, content: str) -> Message:
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO ai_chat_messages (session_id, role, content)
                VALUES (%s, %s, %s)
                RETURNING id, session_id, role, content, created_at
                """,
                (session_id, role, content),
            ).fetchone()
            # 有来有回才算“活跃”，用 updated_at 支持按最近使用排序
            conn.execute(
                "UPDATE ai_chat_sessions SET updated_at = now() WHERE id = %s",
                (session_id,),
            )
        return _row_to_message(row)

    def get_messages(self, session_id: str, limit: int | None = None) -> list[Message]:
        """按时间升序返回消息；limit 表示“最近 N 条”。"""
        base = (
            "SELECT id, session_id, role, content, created_at "
            "FROM ai_chat_messages WHERE session_id = %s"
        )
        with self._pool.connection() as conn:
            if limit:
                rows = conn.execute(
                    f"SELECT * FROM ({base} ORDER BY id DESC LIMIT %s) t ORDER BY id",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(f"{base} ORDER BY id", (session_id,)).fetchall()
        return [_row_to_message(r) for r in rows]

    def count_messages(self, session_id: str) -> int:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*) AS n FROM ai_chat_messages WHERE session_id = %s",
                (session_id,),
            ).fetchone()
        return int(row["n"])

    # ---- 导出 ------------------------------------------------------------
    def export_markdown(self, session_id: str) -> str:
        session = self.get_session(session_id)
        if session is None:
            raise ValueError(f"会话不存在: {session_id}")
        messages = self.get_messages(session_id)
        return render_markdown(session, messages)


# ---------------------------------------------------------------------------
# 内存实现（--memory 模式 / 单元测试）
# ---------------------------------------------------------------------------
class MemoryStore:
    """接口与 ChatStore 一致，但数据只在当前进程内存里，退出即丢失。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._messages: dict[str, list[Message]] = {}
        self._next_id = 1

    def open(self, timeout: float = 10.0) -> None:  # 保持接口一致
        pass

    def close(self) -> None:
        pass

    def describe(self) -> str:
        return "内存（不持久化）"

    def ensure_schema(self) -> None:
        pass

    def create_session(
        self,
        session_id: str,
        ai_name: str,
        ai_character: str,
        title: str = "新对话",
        model: str | None = None,
    ) -> Session:
        now = datetime.now(timezone.utc)
        session = Session(session_id, title, ai_name, ai_character, model, now, now, 0)
        self._sessions[session_id] = session
        self._messages[session_id] = []
        return session

    def get_session(self, session_id: str) -> Session | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        session.message_count = len(self._messages.get(session_id, []))
        return session

    def list_sessions(self, limit: int = 20) -> list[Session]:
        sessions = sorted(
            self._sessions.values(), key=lambda s: s.updated_at, reverse=True
        )
        for s in sessions:
            s.message_count = len(self._messages.get(s.id, []))
        return sessions[:limit]

    def update_title(self, session_id: str, title: str) -> None:
        if session_id in self._sessions:
            self._sessions[session_id].title = title

    def update_persona(self, session_id: str, ai_name: str, ai_character: str) -> None:
        if session_id in self._sessions:
            self._sessions[session_id].ai_name = ai_name
            self._sessions[session_id].ai_character = ai_character

    def delete_session(self, session_id: str) -> bool:
        existed = self._sessions.pop(session_id, None) is not None
        self._messages.pop(session_id, None)
        return existed

    def add_message(self, session_id: str, role: str, content: str) -> Message:
        message = Message(
            id=self._next_id,
            session_id=session_id,
            role=role,
            content=content,
            created_at=datetime.now(timezone.utc),
        )
        self._next_id += 1
        self._messages.setdefault(session_id, []).append(message)
        if session_id in self._sessions:
            self._sessions[session_id].updated_at = message.created_at
        return message

    def get_messages(self, session_id: str, limit: int | None = None) -> list[Message]:
        messages = self._messages.get(session_id, [])
        return list(messages[-limit:]) if limit else list(messages)

    def count_messages(self, session_id: str) -> int:
        return len(self._messages.get(session_id, []))

    def export_markdown(self, session_id: str) -> str:
        session = self.get_session(session_id)
        if session is None:
            raise ValueError(f"会话不存在: {session_id}")
        return render_markdown(session, self.get_messages(session_id))


# ---------------------------------------------------------------------------
# 导出为 Markdown
# ---------------------------------------------------------------------------
def _fmt_time(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def render_markdown(session: Session, messages: Iterable[Message]) -> str:
    lines = [
        f"# {session.title}",
        "",
        f"- 会话 ID：`{session.id}`",
        f"- 人设：{session.ai_name}（{session.ai_character}）",
        f"- 创建时间：{_fmt_time(session.created_at)}",
        f"- 导出时间：{_fmt_time(datetime.now(timezone.utc))}",
        "",
        "---",
        "",
    ]
    for message in messages:
        who = "我" if message.role == "user" else session.ai_name
        lines.append(f"**{who}**（{_fmt_time(message.created_at)}）：")
        lines.append("")
        lines.append(message.content)
        lines.append("")
    return "\n".join(lines)
