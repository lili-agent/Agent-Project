# -*- coding: utf-8 -*-
"""
chat_web.py —— 01.聊天机器人 的网页版（Streamlit）

启动方式（在 Agent-Project 目录下）：
    streamlit run 01.聊天机器人.py

01.聊天机器人.py 检测到自己被 Streamlit 运行时加载时，会自动导入本文件并渲染页面；
用 python 直接运行时仍然是终端版，两者共用同一套数据库和聊天历史。

这里复用了 AI_Project/02第二章/5.ai_partner2.py 的页面写法：
  * 左侧栏管“人设 + 会话列表”，主区域是聊天流；
  * 用 st.session_state 记住当前会话，切换页面不丢状态；
  * st.chat_message / st.chat_input 渲染对话；
  * 聊天记录通过 chat_store 存进 PostgreSQL（和终端版同一张表）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from chat_core import (  # noqa: E402 —— 先加好 sys.path 再导入同目录模块
    DEFAULT_AI_CHARACTER,
    DEFAULT_AI_NAME,
    MAX_CONTEXT_CHARS,
    MAX_PAIRS_HISTORY,
    MODEL_NAME,
    PERSONAS,
    SYSTEM_PROMPT_TEMPLATE,
    build_context,
    chunk_text,
    create_model,
    fmt_time,
    make_title,
)
from chat_store import ChatStore, MemoryStore, new_session_id  # noqa: E402


# ---------------------------------------------------------------------------
# 缓存资源：数据库连接和模型只创建一次，页面 rerun 时复用
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner="正在连接数据库…")
def _open_store() -> tuple[ChatStore | MemoryStore, str]:
    dsn = os.getenv("DB_URL")
    if not dsn:
        store = MemoryStore()
        store.open()
        return store, "内存（未配置 DB_URL，关闭页面即清空）"
    store = ChatStore(dsn)
    store.open()
    return store, store.describe()


@st.cache_resource(show_spinner="正在初始化模型…")
def _load_model(model_name: str):
    return create_model(model_name)


def _system_prompt(session) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(
        ai_name=session.ai_name, ai_character=session.ai_character
    )


def _export_markdown(session, messages) -> str:
    lines = [
        f"# {session.title}",
        "",
        f"- 会话 ID：{session.id}",
        f"- 人设：{session.ai_name} —— {session.ai_character}",
        f"- 创建时间：{fmt_time(session.created_at)}",
        "",
        "---",
        "",
    ]
    for message in messages:
        role = "我" if message.role == "user" else session.ai_name
        lines.append(f"**{role}**（{fmt_time(message.created_at, '%m-%d %H:%M')}）")
        lines.append("")
        lines.append(message.content)
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
def _render_sidebar(store, session, sessions) -> None:
    """左侧栏：新建会话、历史列表、人设编辑、导出。"""
    ss = st.session_state

    with st.sidebar:
        st.title("💬 01 · AI 伴侣")

        if st.button("＋ 新建对话", use_container_width=True, type="primary"):
            new = store.create_session(
                new_session_id(),
                session.ai_name,
                session.ai_character,
                model=ss.model_name,
            )
            ss.session_id = new.id
            st.rerun()

        st.divider()
        st.caption("历史会话")

        ids = [item.id for item in sessions]
        labels = {
            item.id: f"{fmt_time(item.updated_at, '%m-%d %H:%M')} · {item.title}（{item.message_count}）"
            for item in sessions
        }
        current_index = ids.index(session.id) if session.id in ids else 0
        picked = st.radio(
            "历史会话",
            ids,
            index=current_index,
            format_func=lambda sid: labels.get(sid, sid),
            label_visibility="collapsed",
        )
        if picked and picked != session.id:
            ss.session_id = picked
            st.rerun()

        model_name = st.selectbox(
            "模型",
            ["deepseek-v4-flash", "deepseek-v4-pro"],
            index=0 if ss.model_name == "deepseek-v4-flash" else 1,
        )
        ss.model_name = model_name

        st.divider()
        with st.expander("🎭 人设", expanded=False):
            preset = st.selectbox("预设", ["自定义", *PERSONAS])
            if st.button("套用预设", use_container_width=True, disabled=preset == "自定义"):
                persona = PERSONAS[preset]
                store.update_persona(session.id, persona["name"], persona["character"])
                st.rerun()

            new_name = st.text_input("昵称", value=session.ai_name)
            new_character = st.text_area("性格", value=session.ai_character, height=100)
            if st.button("保存人设", use_container_width=True):
                store.update_persona(
                    session.id,
                    new_name.strip() or DEFAULT_AI_NAME,
                    new_character.strip() or DEFAULT_AI_CHARACTER,
                )
                st.rerun()

        with st.expander("🗂 会话管理", expanded=False):
            st.caption(f"ID：`{session.id}`")
            st.caption(f"创建于 {fmt_time(session.created_at)}")
            messages = store.get_messages(session.id)
            st.download_button(
                "⬇ 导出 Markdown",
                _export_markdown(session, messages),
                file_name=f"{session.id}.md",
                mime="text/markdown",
                use_container_width=True,
            )
            confirm = st.checkbox("我确认要删除这个会话")
            if st.button("🗑 删除会话", use_container_width=True, disabled=not confirm):
                store.delete_session(session.id)
                ss.session_id = None
                st.rerun()


def _stream_reply(store, session, prompt: str) -> None:
    """发送一条消息：先存用户问题，再流式生成回答并保存。"""
    store.add_message(session.id, "user", prompt)
    if session.title == "新对话":
        store.update_title(session.id, make_title(prompt))

    with st.chat_message("user"):
        st.markdown(prompt)

    context, dropped = build_context(
        _system_prompt(session), store.get_messages(session.id)
    )
    if dropped:
        st.caption(f"（已裁剪 {dropped} 条更早的消息，只带最近 {MAX_PAIRS_HISTORY} 轮）")

    try:
        model = _load_model(st.session_state.model_name)
    except Exception as exc:  # noqa: BLE001
        st.error(f"初始化模型失败：{type(exc).__name__}: {exc}")
        st.rerun()

    placeholder = st.empty()
    parts: list[str] = []
    with st.chat_message("assistant"):
        try:
            for chunk in model.stream(context):
                text = chunk_text(chunk)
                if text:
                    parts.append(text)
                    placeholder.markdown("".join(parts))
        except Exception as exc:  # noqa: BLE001
            st.error(f"调用模型失败：{type(exc).__name__}: {exc}")

    reply = "".join(parts)
    if reply.strip():
        store.add_message(session.id, "assistant", reply)
    st.rerun()


def run() -> None:
    st.set_page_config(page_title="01 · AI 伴侣", page_icon="💬", layout="centered")

    try:
        store, storage_label = _open_store()
    except Exception as exc:  # noqa: BLE001
        st.error(f"连接 PostgreSQL 失败：{type(exc).__name__}: {exc}")
        st.info(
            "排查顺序：1) 云服务器安全组/防火墙放行 5432；2) pg_hba.conf 允许你的 IP；"
            "3) 密码和库名正确；4) 服务器上的 PostgreSQL 在运行。"
        )
        st.stop()

    ss = st.session_state
    ss.setdefault("model_name", MODEL_NAME)
    ss.setdefault("session_id", None)

    sessions = store.list_sessions(100)
    by_id = {item.id: item for item in sessions}

    if ss.session_id not in by_id:
        if sessions:
            ss.session_id = sessions[0].id
        else:
            created = store.create_session(
                new_session_id(), DEFAULT_AI_NAME, DEFAULT_AI_CHARACTER, model=ss.model_name
            )
            sessions = [created]
            by_id = {created.id: created}
            ss.session_id = created.id

    session = by_id[ss.session_id]

    _render_sidebar(store, session, sessions)

    st.header(f"{session.ai_name}")
    st.caption(
        f"{session.ai_character}　·　最近 {MAX_PAIRS_HISTORY} 轮 / {MAX_CONTEXT_CHARS} 字　·　{storage_label}"
    )

    messages = store.get_messages(session.id)
    if not messages:
        st.info(f"和 {session.ai_name} 打个招呼吧～ 聊天记录会保存到{storage_label}。")

    for message in messages:
        with st.chat_message(message.role):
            st.markdown(message.content)
            st.caption(fmt_time(message.created_at, "%m-%d %H:%M"))

    prompt = st.chat_input(f"和 {session.ai_name} 说点什么…")
    if prompt and prompt.strip():
        _stream_reply(store, session, prompt.strip())


if __name__ == "__main__":
    # 也支持单独运行：streamlit run chat_web.py
    run()
