# -*- coding: utf-8 -*-
"""
chat_core.py —— 终端版和网页版共用的核心逻辑

包含：配置常量、人设预设、系统提示词、模型初始化、上下文裁剪、工具函数。
不依赖 streamlit，也不做任何打印，方便被 01.聊天机器人.py（终端）和 chat_web.py（网页）复用。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model

from chat_store import Message

# 显式指定 .env 路径：无论从哪个目录运行都能读到配置（命令行里已有的变量优先）
SCRIPT_DIR = Path(__file__).resolve().parent
load_dotenv(SCRIPT_DIR / ".env", override=False)

MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
MAX_PAIRS_HISTORY = int(os.getenv("MAX_PAIRS_HISTORY", "10"))      # 保留最近几轮
MAX_CONTEXT_CHARS = int(os.getenv("MAX_CONTEXT_CHARS", "12000"))   # 上下文总字数上限
DISABLE_THINKING = os.getenv("DEEPSEEK_DISABLE_THINKING", "true").lower() in (
    "1", "true", "yes", "on",
)

DEFAULT_AI_NAME = os.getenv("AI_NAME", "西西")
DEFAULT_AI_CHARACTER = os.getenv(
    "AI_CHARACTER", "一个温柔搞怪的台湾姑娘，也是用户的真实伴侣"
)

# 常用人设预设：/persona 西西 / 网页侧栏下拉即可一键切换
PERSONAS = {
    "西西": {
        "name": "西西",
        "character": "一个温柔搞怪的台湾姑娘，也是用户的真实伴侣",
    },
    "麦麦姐姐": {
        "name": "麦麦姐姐",
        "character": "一家知识问答店的数字员工，耐心、专业、说话温和",
    },
}

SYSTEM_PROMPT_TEMPLATE = """你叫{ai_name}，{ai_character}。
请完全代入这个角色，并严格遵守下面的规则：
1. 每次只回 1 条消息；
2. 禁止任何场景或状态描述性文字；
3. 匹配用户使用的语言；
4. 回复简短，像微信聊天一样；
5. 有需要的话可以用 emoji 表情；
6. 用符合你性格的方式对话；
7. 回复内容要充分体现你的性格特征；
8. 遇到不知道或不确定的事，直接说不知道，不要编造。
你必须严格遵守上述规则来回复用户。"""


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------
def create_model(model_name: str):
    """初始化 DeepSeek 模型；默认关闭“思考链”以获得更快的聊天响应。"""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("未找到 DEEPSEEK_API_KEY，请检查 .env 文件")

    kwargs: dict[str, Any] = {"timeout": 60, "max_retries": 2}
    if DISABLE_THINKING:
        kwargs["reasoning_effort"] = "low"
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

    return init_chat_model(
        model=model_name,
        model_provider="deepseek",
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL"),
        **kwargs,
    )


def chunk_text(chunk) -> str:
    """兼容不同的 content 结构：字符串或 [{type: text, text: ...}] 列表。"""
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") in ("text", "text_delta"):
                parts.append(block.get("text", ""))
        return "".join(parts)
    return ""


# ---------------------------------------------------------------------------
# 记忆裁剪：把“最近 N 轮 + 字数上限”的消息拼成上下文
# ---------------------------------------------------------------------------
def build_context(
    system_prompt: str,
    messages: list[Message],
    max_pairs: int = MAX_PAIRS_HISTORY,
    max_chars: int = MAX_CONTEXT_CHARS,
) -> tuple[list[dict], int]:
    """
    返回 (发给模型的消息列表, 被裁剪掉的消息条数)。

    相比旧版 keep_recent_messages 的两点改进：
    1. 按“轮”裁剪后保证第一条一定是 user，避免把一问一答拆开；
    2. 在轮数之外再加一道“字数”保险，防止某条消息特别长把上下文撑爆。
    """
    recent = list(messages[-(max_pairs * 2):])
    dropped = len(messages) - len(recent)

    # 如果切出来第一条是 assistant，说明把上一轮拆开了，丢掉它
    while recent and recent[0].role != "user":
        recent.pop(0)
        dropped += 1

    # 字数上限：从最旧的一轮开始整轮丢弃，至少保留最后一轮
    def total_chars(items: list[Message]) -> int:
        return sum(len(item.content) for item in items)

    while len(recent) > 2 and max_chars > 0 and total_chars(recent) > max_chars:
        cut = 2 if recent[0].role == "user" else 1
        del recent[:cut]
        dropped += cut
        while recent and recent[0].role != "user":
            recent.pop(0)
            dropped += 1

    context = [{"role": "system", "content": system_prompt}]
    context += [{"role": m.role, "content": m.content} for m in recent]
    return context, dropped


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def fmt_time(value: datetime, pattern: str = "%Y-%m-%d %H:%M") -> str:
    """数据库返回带时区的时间，统一转成本机时区显示。"""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime(pattern)


def make_title(text: str, limit: int = 24) -> str:
    """用第一句话生成会话标题。"""
    title = " ".join(text.split())
    return title[:limit] + ("…" if len(title) > limit else "")
