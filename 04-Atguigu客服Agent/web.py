"""Streamlit 前端：客服对话页 + 管理后台。

启动：streamlit run web.py --server.port 8503
（由 FastAPI 提供 /api/*，本文件只是客户端；两个进程分别部署）
"""

from __future__ import annotations

import json
from typing import Any, Iterator

import httpx
import streamlit as st

from config import API_BASE, API_TOKEN, WEB_PORT

HEADERS = {"X-API-Token": API_TOKEN} if API_TOKEN else {}
TIMEOUT = 180.0

st.set_page_config(page_title="Atguigu 客服 Agent", page_icon="🎧", layout="wide")


# ---------------------------------------------------------------- API 封装
def api_get(path: str, **params) -> Any:
    try:
        r = httpx.get(f"{API_BASE}{path}", params=params, headers=HEADERS, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        st.error(f"接口请求失败：{exc}（后端是否已启动？{API_BASE}）")
        return None


def api_post(path: str, payload: dict[str, Any]) -> Any:
    try:
        r = httpx.post(f"{API_BASE}{path}", json=payload, headers=HEADERS, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        st.error(f"接口请求失败：{exc}")
        return None


def api_delete(path: str) -> bool:
    try:
        r = httpx.delete(f"{API_BASE}{path}", headers=HEADERS, timeout=30)
        r.raise_for_status()
        return True
    except Exception as exc:
        st.error(f"删除失败：{exc}")
        return False


def stream_chat(session_id: str, customer_id: str, message: str) -> Iterator[dict[str, Any]]:
    with httpx.stream(
        "POST",
        f"{API_BASE}/api/sessions/{session_id}/chat",
        json={"customer_id": customer_id, "message": message},
        headers=HEADERS,
        timeout=TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            try:
                yield json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue


# ---------------------------------------------------------------- 侧边栏
customer_id = st.sidebar.text_input("客户 ID", value=st.session_state.get("customer_id", "demo-user"))
st.session_state["customer_id"] = customer_id or "demo-user"

sessions = api_get("/api/sessions", customer_id=customer_id) or []

if "session_id" not in st.session_state or not any(s["id"] == st.session_state.session_id for s in sessions):
    st.session_state.session_id = sessions[0]["id"] if sessions else None

st.sidebar.markdown("## 🎧 Atguigu 客服")
if st.sidebar.button("＋ 新建对话", width="stretch"):
    created = api_post("/api/sessions", {"customer_id": customer_id})
    if created:
        st.session_state.session_id = created["id"]
        st.rerun()

if sessions:
    labels = {s["id"]: f"{s['title']}（{s['msg_count']}）" for s in sessions}
    current = st.session_state.session_id or sessions[0]["id"]
    picked = st.sidebar.radio(
        "历史会话",
        options=list(labels),
        index=list(labels).index(current) if current in labels else 0,
        format_func=lambda sid: labels[sid],
    )
    if picked != st.session_state.session_id:
        st.session_state.session_id = picked
        st.rerun()
else:
    st.sidebar.info("还没有会话，点上面“新建对话”开始。")

page = st.sidebar.radio("页面", ["💬 客服对话", "🛠 管理后台"])

if st.session_state.session_id:
    if st.sidebar.button("🗑 删除当前会话", width="stretch"):
        if api_delete(f"/api/sessions/{st.session_state.session_id}"):
            st.session_state.session_id = None
            st.rerun()

# ---------------------------------------------------------------- 对话页
if page == "💬 客服对话":
    st.title("Atguigu 助手 · 在线客服")
    st.caption("产品政策、套餐额度、退款发票、工单转接 —— 回答会标注知识库依据，涉及订单先查订单事实。")

    sid = st.session_state.session_id
    if not sid:
        st.info("左侧新建一个对话，就可以开始咨询了。")
        st.stop()

    messages = api_get(f"/api/sessions/{sid}/messages") or []
    for msg in messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            tools = (msg.get("meta") or {}).get("tools") or []
            if tools:
                st.caption("🔧 调用工具：" + " → ".join(tools))

    prompt = st.chat_input("请输入你的问题，例如：为什么我 7 天内申请退款还被拒？")
    if prompt:
        with st.chat_message("user"):
            st.markdown(prompt)
        placeholder = st.empty()
        answer, tools_used, error = "", [], None

        with st.spinner("客服正在检索知识库…"):
            for event in stream_chat(sid, customer_id, prompt):
                if event["type"] == "token":
                    answer += event["text"]
                    placeholder.markdown(answer + "▌")
                elif event["type"] == "tool":
                    tools_used.append(event["name"])
                elif event["type"] == "error":
                    error = event["message"]
                elif event["type"] == "done":
                    answer = event.get("text") or answer

        if error:
            st.error(error)
        placeholder.markdown(answer)
        if tools_used:
            st.caption("🔧 调用工具：" + " → ".join(dict.fromkeys(tools_used)))
        st.rerun()

# ---------------------------------------------------------------- 管理后台
else:
    st.title("🛠 客服 Agent 管理后台")
    health = api_get("/api/health") or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("服务状态", health.get("status", "-"))
    c2.metric("知识库切片", health.get("kb_chunks", "-"))
    c3.metric("模型", health.get("model", "-"))
    c4.metric("会话数（当前客户）", len(sessions))

    st.subheader("知识库")
    st.json(health)
    if st.button("🔄 重建知识库索引", type="primary"):
        with st.spinner("正在重新切分并向量化 knowledge.txt …"):
            stats = api_post("/api/kb/reindex?force=true", {})
        if stats:
            st.success(f"重建完成：{stats.get('chunks')} 个切片")

    st.subheader("工单")
    tickets = api_get("/api/tickets", customer_id=customer_id) or []
    if tickets:
        st.dataframe(
            [{"工单号": t["id"], "摘要": t["subject"], "状态": t["status"], "创建时间": t["created_at"]} for t in tickets],
            width="stretch",
        )
    else:
        st.info("暂无工单。")

    st.subheader("当前客户长期记忆")
    profile = api_get(f"/api/customers/{customer_id}") or {}
    st.write(profile.get("facts") or "（暂无）")

    st.subheader("会话列表")
    if sessions:
        st.dataframe(
            [{"标题": s["title"], "消息数": s["msg_count"], "更新时间": s["updated_at"]} for s in sessions],
            width="stretch",
        )

st.sidebar.caption(f"前端 {WEB_PORT} · 后端 {API_BASE}")
