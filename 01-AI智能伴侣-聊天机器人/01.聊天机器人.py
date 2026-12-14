# -*- coding: utf-8 -*-
"""
01.聊天机器人.py —— AI 伴侣 · 终端聊天机器人（PostgreSQL 持久化）

这是旧版 01 和 AI_Project/02第二章/5.ai_partner2.py 的结合与升级：
  * 保留旧版“多轮对话 + 最近 N 轮裁剪 + 流式输出”的主干；
  * 接入 5.ai_partner2.py 的“伴侣人设（昵称 + 性格）+ 多会话管理”；
  * 聊天记录不再只放在内存或本地 JSON，而是存进云服务器的 PostgreSQL，
    关掉程序、换台电脑，重新打开还能接着聊；
  * 在健壮性和体验上做了优化：重试、UTF-8、上下文裁剪、命令面板、导出等。

用法：
    python 01.聊天机器人.py                 # 连接数据库，自动续上最近一次会话
    python 01.聊天机器人.py --new           # 强制新建会话（沿用上一个人设）
    python 01.聊天机器人.py --session 2026  # 恢复指定会话（支持 ID 前缀）
    python 01.聊天机器人.py --list          # 只看历史会话，不进聊天
    python 01.聊天机器人.py --memory        # 不连数据库，用内存演示（退出即丢失）

    streamlit run 01.聊天机器人.py          # 网页版：浏览器里聊天（界面见 chat_web.py）

数据库连接串在 .env 的 DB_URL 中配置，表结构首次运行会自动创建。
公共逻辑（配置、人设、模型、上下文裁剪）在 chat_core.py，存储层在 chat_store.py。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from chat_core import (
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
from chat_store import (
    ChatStore,
    MemoryStore,
    Message,
    Session,
    new_session_id,
)

# ---------------------------------------------------------------------------
# 0. 基础配置（常量与模型逻辑集中在 chat_core.py，终端版和网页版共用）
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = SCRIPT_DIR / ".env"

# 显式指定 .env 路径：无论从哪个目录运行脚本都能读到配置
load_dotenv(ENV_FILE, override=True)

EXIT_WORDS = {"exit", "quit", "bye", "退出"}


# ---------------------------------------------------------------------------
# 1. 终端彩色输出（不支持 ANSI 时自动退化为纯文本）
# ---------------------------------------------------------------------------
def _enable_windows_ansi() -> None:
    """让 Windows 的 cmd/PowerShell 支持 ANSI 颜色转义。"""
    if os.name == "nt":
        os.system("")


_COLOR_ENABLED = (
    sys.stdout.isatty()
    and os.getenv("NO_COLOR") is None
    and os.getenv("TERM") != "dumb"
)


def _paint(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR_ENABLED else text


def bold(text: str) -> str:
    return _paint("1", text)


def dim(text: str) -> str:
    return _paint("2", text)


def cyan(text: str) -> str:
    return _paint("36", text)


def green(text: str) -> str:
    return _paint("32", text)


def yellow(text: str) -> str:
    return _paint("33", text)


def red(text: str) -> str:
    return _paint("31", text)


# ---------------------------------------------------------------------------
# 2. 模型调用（模型初始化与上下文裁剪在 chat_core.py，这里只做终端流式输出）
# ---------------------------------------------------------------------------
def stream_reply(model, messages: list[dict], speaker: str, max_attempts: int = 3) -> str:
    """
    流式输出模型回复并返回完整文本。

    * 在收到第一个字之前失败会自动重试（已经输出过半截内容就不再重试，
      否则用户会看到重复的回答）；
    * 用户按 Ctrl+C 时保留已生成的内容，不会丢掉整段回复。
    """
    for attempt in range(1, max_attempts + 1):
        parts: list[str] = []
        started = False
        try:
            for chunk in model.stream(messages):
                text = chunk_text(chunk)
                if not text:
                    continue
                if not started:
                    print(f"{speaker}: ", end="", flush=True)
                    started = True
                parts.append(text)
                print(text, end="", flush=True)
            if started:
                print()
            return "".join(parts)
        except KeyboardInterrupt:
            print("\n" + dim("（本次回复已中断，已生成的内容会保存）"))
            return "".join(parts)
        except Exception as exc:  # noqa: BLE001 —— 网络/API 错误统一处理
            if parts:
                print("\n" + red(f"（生成中断：{type(exc).__name__}: {exc}）"))
                return "".join(parts)
            if attempt >= max_attempts:
                print(red(f"（调用模型失败：{type(exc).__name__}: {exc}）"))
                return ""
            delay = 1.5 * attempt
            print(dim(f"（第 {attempt} 次调用失败，{delay:.1f}s 后重试：{type(exc).__name__}）"))
            time.sleep(delay)
    return ""


# ---------------------------------------------------------------------------
# 3. 终端工具函数
# ---------------------------------------------------------------------------
def one_line(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def open_store(args) -> tuple[ChatStore | MemoryStore, str]:
    """打开存储；数据库失败时给出可操作的排查提示。"""
    if args.memory:
        store = MemoryStore()
        store.open()
        return store, store.describe()

    dsn = args.db_url or os.getenv("DB_URL")
    if not dsn:
        print(red("未配置数据库连接串 DB_URL。"))
        print(dim("请在 .env 中加一行：DB_URL=postgresql://用户:密码@主机:5432/库名"))
        print(dim("也可以先用  python 01.聊天机器人.py --memory  在内存模式下体验。"))
        raise SystemExit(2)

    store = ChatStore(dsn)
    try:
        store.open()
    except Exception as exc:  # noqa: BLE001
        store.close()
        print(red(f"连接 PostgreSQL 失败：{type(exc).__name__}: {exc}"))
        print(dim("排查顺序：1) 云服务器安全组/防火墙是否放行 5432；"
                  "2) pg_hba.conf 是否允许你的 IP；3) 密码和库名是否正确；"
                  "4) 服务器上 PostgreSQL 是否在运行。"))
        print(dim("临时离线使用：python 01.聊天机器人.py --memory"))
        raise SystemExit(1)
    return store, store.describe()


# ---------------------------------------------------------------------------
# 5. 聊天机器人主体
# ---------------------------------------------------------------------------
class ChatBot:
    def __init__(
        self,
        store: ChatStore | MemoryStore,
        model,
        session: Session,
        model_name: str,
        storage_label: str,
    ) -> None:
        self.store = store
        self.model = model
        self.session = session
        self.model_name = model_name
        self.storage_label = storage_label
        self.messages: list[Message] = store.get_messages(session.id)
        self._listed: list[Session] = []

    # ---- 界面 ------------------------------------------------------------
    def banner(self) -> None:
        width = 62
        print()
        print(cyan("=" * width))
        print(f"  {bold('AI 伴侣 · 终端聊天机器人')}")
        print(f"  人设：{bold(self.session.ai_name)}  {dim(self.session.ai_character)}")
        print(f"  会话：{self.session.id}  {dim(self.session.title)}")
        print(f"  模型：{self.model_name}")
        print(f"  存储：{self.storage_label}")
        print(f"  历史：{len(self.messages)} 条消息")
        print(cyan("=" * width))
        print(dim("  /help 查看命令    /new 新建会话    /list 历史会话    /exit 退出"))
        print()

    def show_recent(self, count: int = 4) -> None:
        recent = self.messages[-count:]
        if not recent:
            return
        print(dim("—— 最近的对话 ——"))
        for message in recent:
            who = "你" if message.role == "user" else self.session.ai_name
            print(f"{bold(who)}: {one_line(message.content)}")
        print(dim("-" * 40))

    def farewell(self) -> None:
        print()
        if isinstance(self.store, MemoryStore):
            print(dim(f"会话 {self.session.id} 结束（内存模式，未持久化）。再见！"))
        else:
            print(dim(f"会话 {self.session.id} 已保存到 {self.storage_label}，"
                      f"共 {len(self.messages)} 条消息。再见！"))

    # ---- 主循环 ----------------------------------------------------------
    def run(self) -> None:
        self.banner()
        if self.messages:
            self.show_recent()

        while True:
            try:
                raw = input(cyan("你 > ")).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                self.farewell()
                return

            if not raw:
                continue
            if raw.lower() in EXIT_WORDS or raw in EXIT_WORDS:
                self.farewell()
                return
            if raw.startswith("/"):
                if not self.handle_command(raw):
                    self.farewell()
                    return
                continue

            self.chat(raw)

    # ---- 一轮对话 --------------------------------------------------------
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT_TEMPLATE.format(
            ai_name=self.session.ai_name,
            ai_character=self.session.ai_character,
        )

    def chat(self, text: str) -> None:
        # 1. 先把用户消息落库，即使后面调用失败也不会丢
        user_message = self.store.add_message(self.session.id, "user", text)
        self.messages.append(user_message)

        # 2. 第一句话自动生成会话标题
        if self.session.title == "新对话":
            self.session.title = make_title(text)
            self.store.update_title(self.session.id, self.session.title)

        # 3. 裁剪上下文并调用模型
        context, dropped = build_context(
            self.system_prompt(), self.messages, MAX_PAIRS_HISTORY, MAX_CONTEXT_CHARS
        )
        if dropped:
            print(dim(f"  〔上下文已裁剪：省略较早的 {dropped} 条消息〕"))

        reply = stream_reply(self.model, context, self.session.ai_name)

        # 4. 保存回复（空回复不保存，避免污染历史）
        if not reply.strip():
            print(dim("  〔模型没有返回内容，本条未保存〕"))
            return
        assistant_message = self.store.add_message(self.session.id, "assistant", reply)
        self.messages.append(assistant_message)

    # ---- 命令处理 --------------------------------------------------------
    def handle_command(self, line: str) -> bool:
        """返回 False 表示退出程序。"""
        parts = line.split(maxsplit=1)
        command = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if command in ("/help", "/?", "/h"):
            self.print_help()
        elif command in ("/exit", "/quit", "/q"):
            return False
        elif command == "/new":
            self.new_session()
        elif command == "/list":
            self.list_sessions()
        elif command == "/switch":
            self.switch_session(arg)
        elif command == "/rename":
            self.rename_session(arg)
        elif command == "/delete":
            self.delete_session()
        elif command == "/history":
            self.show_history(arg)
        elif command == "/export":
            self.export_session()
        elif command == "/persona":
            self.change_persona(arg)
        else:
            print(dim(f"未知命令 {command}，输入 /help 查看可用命令。"))
        return True

    def print_help(self) -> None:
        print()
        print(bold("可用命令："))
        for line in (
            "  /help                 显示本帮助",
            "  /new                  新建会话（沿用当前人设）",
            "  /list                 列出最近的会话",
            "  /switch <序号|ID>      切换会话（ID 支持前缀匹配）",
            "  /rename <标题>         重命名当前会话",
            "  /delete               删除当前会话（需确认）",
            "  /history [条数]        查看当前会话的历史消息（默认 10 条）",
            "  /export               导出当前会话为 Markdown 文件",
            "  /persona              查看人设",
            "  /persona 昵称 | 性格    修改人设",
            "  /persona 西西          使用内置人设预设",
            "  /exit                 保存并退出（也可直接输入 exit / quit）",
        ):
            print(dim(line))
        print()

    # ---- 会话管理 --------------------------------------------------------
    def new_session(self, inherit: bool = True) -> None:
        name, character = (
            (self.session.ai_name, self.session.ai_character)
            if inherit
            else (DEFAULT_AI_NAME, DEFAULT_AI_CHARACTER)
        )
        self.session = self.store.create_session(
            new_session_id(), name, character, model=self.model_name
        )
        self.messages = []
        print(green(f"✓ 已新建会话 {self.session.id}（人设：{name}）"))

    def list_sessions(self) -> None:
        self._listed = self.store.list_sessions(20)
        if not self._listed:
            print(dim("还没有历史会话。"))
            return
        print()
        print(bold("最近的会话（按最近活跃排序）："))
        for index, session in enumerate(self._listed, 1):
            mark = "●" if session.id == self.session.id else " "
            print(
                f" {mark}{index:>2}. {session.id}  {fmt_time(session.updated_at, '%m-%d %H:%M')}"
                f"  {session.message_count:>3} 条  {session.title}"
            )
        print(dim("  用 /switch <序号> 或 /switch <会话ID> 切换"))
        print()

    def _find_sessions(self, keyword: str) -> list[Session]:
        sessions = self.store.list_sessions(200)
        return [s for s in sessions if s.id == keyword or s.id.startswith(keyword)]

    def switch_session(self, arg: str) -> None:
        if not arg:
            print(dim("用法：/switch <序号|ID>，可先执行 /list 查看列表。"))
            return

        target: Session | None = None
        if arg.isdigit():
            index = int(arg)
            if not self._listed:
                self._listed = self.store.list_sessions(20)
            if 1 <= index <= len(self._listed):
                target = self._listed[index - 1]
            else:
                print(red(f"序号超出范围（当前列表共 {len(self._listed)} 条）。"))
                return
        else:
            matches = self._find_sessions(arg)
            if len(matches) > 1:
                exact = [s for s in matches if s.id == arg]
                if exact:
                    matches = exact
                else:
                    print(red(f"“{arg}”匹配到多个会话，请提供更完整的 ID："))
                    for session in matches[:5]:
                        print(dim(f"  {session.id}  {session.title}"))
                    return
            target = matches[0] if matches else None

        if target is None:
            print(red(f"找不到会话：{arg}"))
            return
        if target.id == self.session.id:
            print(dim("这已经是当前会话了。"))
            return

        self.session = target
        self.messages = self.store.get_messages(target.id)
        print(green(f"✓ 已切换到 {target.id}（{target.title}，{len(self.messages)} 条消息）"))
        self.show_recent()

    def rename_session(self, title: str) -> None:
        if not title:
            print(dim("用法：/rename <新标题>"))
            return
        title = title[:60]
        self.store.update_title(self.session.id, title)
        self.session.title = title
        print(green(f"✓ 会话已重命名为：{title}"))

    def delete_session(self) -> None:
        try:
            answer = input(
                yellow(f"确认删除会话 {self.session.id}（{len(self.messages)} 条消息）？[y/N] ")
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if answer not in ("y", "yes", "是", "确认"):
            print(dim("已取消。"))
            return

        deleted_title = self.session.title
        self.store.delete_session(self.session.id)
        print(green(f"✓ 已删除会话：{deleted_title}"))

        remaining = self.store.list_sessions(1)
        if remaining:
            self.session = remaining[0]
            self.messages = self.store.get_messages(self.session.id)
            print(dim(f"已切换到最近的会话 {self.session.id}（{self.session.title}）"))
            self.show_recent()
        else:
            self.new_session()

    # ---- 历史与导出 ------------------------------------------------------
    def show_history(self, arg: str) -> None:
        limit = 10
        if arg:
            if not arg.isdigit():
                print(dim("用法：/history [条数]"))
                return
            limit = max(1, min(int(arg), 100))

        messages = self.store.get_messages(self.session.id, limit=limit)
        if not messages:
            print(dim("当前会话还没有消息。"))
            return
        print()
        print(bold(f"最近 {len(messages)} 条消息："))
        for message in messages:
            who = "你" if message.role == "user" else self.session.ai_name
            stamp = fmt_time(message.created_at, "%m-%d %H:%M")
            print(f"{dim(stamp)} {bold(who)}: {one_line(message.content, 300)}")
        print()

    def export_session(self) -> None:
        exports_dir = SCRIPT_DIR / "exports"
        exports_dir.mkdir(exist_ok=True)
        path = exports_dir / f"{self.session.id}.md"
        path.write_text(self.store.export_markdown(self.session.id), encoding="utf-8")
        print(green(f"✓ 已导出：{path}"))

    # ---- 人设 ------------------------------------------------------------
    def change_persona(self, arg: str) -> None:
        if not arg:
            print(f"当前人设：{bold(self.session.ai_name)}")
            print(f"性格设定：{self.session.ai_character}")
            print(dim("修改：/persona 昵称 | 性格   或   /persona 西西（预设）"))
            return

        if arg in PERSONAS:
            name = PERSONAS[arg]["name"]
            character = PERSONAS[arg]["character"]
        elif "|" in arg or "｜" in arg:
            separator = "|" if "|" in arg else "｜"
            name, character = (part.strip() for part in arg.split(separator, 1))
            if not name or not character:
                print(dim("格式：/persona 昵称 | 性格"))
                return
        else:
            print(dim("格式：/persona 昵称 | 性格   或   /persona 西西（预设）"))
            return

        self.store.update_persona(self.session.id, name, character)
        self.session.ai_name = name
        self.session.ai_character = character
        print(green(f"✓ 人设已更新：{name}（{character}）"))
        print(dim("只影响之后的对话，历史消息保持不变。"))


# ---------------------------------------------------------------------------
# 6. 启动入口
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AI 伴侣 · 终端聊天机器人（聊天记录保存到 PostgreSQL）"
    )
    parser.add_argument("--memory", action="store_true", help="使用内存存储，不连接数据库")
    parser.add_argument("--new", action="store_true", help="强制新建会话")
    parser.add_argument("--session", metavar="ID", help="恢复指定会话（支持 ID 前缀）")
    parser.add_argument("--model", metavar="NAME", help="临时指定模型名")
    parser.add_argument("--db-url", metavar="URL", help="临时指定数据库连接串")
    parser.add_argument("--list", action="store_true", help="列出历史会话后退出")
    return parser.parse_args(argv)


def print_session_list(store: ChatStore | MemoryStore) -> None:
    sessions = store.list_sessions(20)
    if not sessions:
        print(dim("还没有历史会话。"))
        return
    print()
    print(bold("历史会话（最近 20 条）："))
    for index, session in enumerate(sessions, 1):
        print(
            f" {index:>2}. {session.id}  {fmt_time(session.updated_at, '%m-%d %H:%M')}"
            f"  {session.message_count:>3} 条  {session.ai_name} · {session.title}"
        )
    print()


def ensure_session(
    store: ChatStore | MemoryStore, args, model_name: str
) -> Session:
    """决定本次启动进入哪个会话：指定 > 新建 > 最近一次。"""
    if args.session:
        matches = [
            s for s in store.list_sessions(500)
            if s.id == args.session or s.id.startswith(args.session)
        ]
        if not matches:
            print(red(f"找不到会话：{args.session}"))
            print(dim("可以用 --list 查看现有会话。"))
            raise SystemExit(2)
        if len(matches) > 1:
            exact = [s for s in matches if s.id == args.session]
            if not exact:
                print(red(f"“{args.session}”匹配到多个会话，请提供更完整的 ID："))
                for session in matches[:5]:
                    print(dim(f"  {session.id}  {session.title}"))
                raise SystemExit(2)
            matches = exact
        return matches[0]

    latest = store.list_sessions(1)
    if args.new:
        if latest:
            return store.create_session(
                new_session_id(),
                latest[0].ai_name,
                latest[0].ai_character,
                model=model_name,
            )
        return store.create_session(
            new_session_id(), DEFAULT_AI_NAME, DEFAULT_AI_CHARACTER, model=model_name
        )

    if latest:
        return latest[0]
    return store.create_session(
        new_session_id(), DEFAULT_AI_NAME, DEFAULT_AI_CHARACTER, model=model_name
    )


def main(argv: list[str] | None = None) -> int:
    # 让 Windows 控制台支持颜色和 emoji，避免 GBK 编码报错
    _enable_windows_ansi()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    args = parse_args(argv)
    store, storage_label = open_store(args)

    try:
        if args.list:
            print_session_list(store)
            return 0

        model_name = args.model or MODEL_NAME
        try:
            model = create_model(model_name)
        except Exception as exc:  # noqa: BLE001
            print(red(f"初始化模型失败：{type(exc).__name__}: {exc}"))
            return 1

        session = ensure_session(store, args, model_name)
        ChatBot(store, model, session, model_name, storage_label).run()
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    # 同一份文件既是终端程序也是网页程序：
    #   python 01.聊天机器人.py                     → 终端聊天
    #   streamlit run 01.聊天机器人.py              → 浏览器里的聊天界面（见 chat_web.py）
    #
    # Streamlit 运行脚本时，它的运行时已经在本进程里，sys.modules 中必有 "streamlit"；
    # 用 python 直接运行时没有，所以终端模式连这次导入都省掉了。
    running_in_streamlit = False
    if "streamlit" in sys.modules:
        from streamlit import runtime as _runtime

        running_in_streamlit = _runtime.exists()

    if running_in_streamlit:
        import chat_web

        chat_web.run()
    else:
        raise SystemExit(main())
