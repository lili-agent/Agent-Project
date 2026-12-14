"""Agent 可调用的工具集。

工具按“每次请求”构建，把 customer_id / session_id 闭包进去：
Agent 不需要自己知道用户是谁，工具内部就能落库、查订单、写长期记忆。
"""

from __future__ import annotations

from datetime import datetime, timezone

from langchain_core.tools import tool

import db
import knowledge


def _days_since(dt: datetime) -> int:
    return (datetime.now(timezone.utc) - dt).days


def build_tools(customer_id: str, session_id: str | None = None):
    @tool
    def search_knowledge_base(query: str) -> str:
        """检索 Atguigu 助手官方客服知识库（套餐、额度、计费、退款、发票、数据保留、企业版支持等）。

        用户询问产品政策、价格、规则时先调用本工具查证，回答必须基于检索结果。
        query 用简洁的中文关键词或完整问题。
        """
        hits = knowledge.search(query)
        return knowledge.format_hits(hits)

    @tool
    def lookup_order(order_id: str) -> str:
        """按订单号查询订单详情（套餐、金额、支付状态、购买时间、当月 AI 问答用量）。

        用户询问“我的订单/我的退款/为什么退款被拒”等涉及具体订单的问题时调用。
        订单号通常形如 A1002。
        """
        order = db.get_order(order_id)
        if not order:
            return f"没有找到订单 {order_id}。请让用户确认订单号，或建议转人工工单核实。"
        days = _days_since(order["purchase_at"])
        quota = order["monthly_quota"]
        used = order["ai_used"]
        pct = round(used / quota * 100, 1) if quota else 0.0
        return (
            f"订单 {order['order_id']}：\n"
            f"- 套餐：{order['plan']}\n"
            f"- 金额：￥{order['amount']}\n"
            f"- 支付状态：{order['status']}\n"
            f"- 支付时间：{order['purchase_at']:%Y-%m-%d %H:%M}（距今 {days} 天）\n"
            f"- 当月 AI 问答用量：{used}/{quota} 次（{pct}%）"
        )

    @tool
    def create_support_ticket(subject: str, detail: str = "") -> str:
        """创建人工客服工单并转人工。当用户明确要求转人工/投诉，或问题超出知识库范围时调用。

        subject 是一句话摘要；detail 写清楚用户诉求、订单号等关键信息。
        """
        subject = subject.strip()[:120] or "客户咨询"
        ticket = db.create_ticket(customer_id, session_id, subject, detail.strip())
        return (
            f"已创建工单 #{ticket['id']}（状态：{ticket['status']}）。"
            f"客服会在 1 个工作日内跟进，请把工单号告知用户。"
        )

    @tool
    def remember_customer(fact: str) -> str:
        """把关于当前用户的重要长期信息记下来（称呼、套餐、偏好、待办、已确认的订单号等）。

        只记稳定的、以后对话还用得上的事实，不要记一次性寒暄。
        """
        items = db.add_customer_fact(customer_id, fact)
        return f"已记住：{fact}（当前共 {len(items)} 条长期记忆）"

    @tool
    def get_customer_profile() -> str:
        """读取当前用户的长期记忆（称呼、套餐、偏好等），回答个性化问题前先调用。"""
        facts = db.get_customer_facts(customer_id)
        if not facts:
            return "暂无该用户的长期记忆。"
        return "该用户的长期记忆：\n" + "\n".join(f"- {f}" for f in facts)

    return [search_knowledge_base, lookup_order, create_support_ticket, remember_customer, get_customer_profile]
