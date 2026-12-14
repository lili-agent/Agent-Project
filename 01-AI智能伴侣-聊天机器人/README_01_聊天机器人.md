# 01.聊天机器人 · AI 伴侣（终端版 + 网页版）

把 `chapter04_chatbot` 的 `01.聊天机器人.py` 和 `AI_Project/5.ai_partner` 的人设玩法合到一起，
聊天记录持久化到云服务器 PostgreSQL，既能用终端聊，也能在浏览器里聊。

网页界面参考了 `AI_Project/02第二章/5.ai_partner2.py` 的 Streamlit 写法：
左侧栏管“人设 + 会话列表”，主区域是聊天流，`st.session_state` 记住当前会话。

## 功能一览

- **人设系统**：昵称 + 性格，默认“西西 —— 一个温柔搞怪的台湾姑娘”；内置预设 `西西`、`麦麦姐姐`，也支持自定义 `昵称 | 性格`。
- **流式输出**：逐字打印，首 token 前失败自动重试，`Ctrl+C` 可中断并保留已生成内容。
- **多会话管理**：新建、列表、按序号/ID 前缀切换、重命名、删除、导出 Markdown。
- **云端持久化**：每个会话的每条消息写入 PostgreSQL，重启、换机器都不丢；表在首次运行时自动创建。
- **上下文治理**：只带最近 `MAX_PAIRS_HISTORY` 轮、总字数不超过 `MAX_CONTEXT_CHARS`，且保证首条是 user，超长对话不炸 TPM。
- **省 token**：默认关闭 DeepSeek 的思考链（首 token 从 ~1.3s 降到 ~0.3s），可用环境变量打开。
- **安全**：数据库密码只从 `.env` 读取，界面和日志只显示 `主机:端口/库名`，不打印密码。

## 文件

| 文件 | 说明 |
| --- | --- |
| `01.聊天机器人.py` | 主程序（入口）：`python` 直接运行是终端版，`streamlit run` 运行是网页版 |
| `chat_core.py` | 公共核心：配置、人设预设、系统提示词、模型初始化、上下文裁剪 |
| `chat_web.py` | 网页版界面（Streamlit） |
| `chat_store.py` | 存储层：`ChatStore`（PostgreSQL）/ `MemoryStore`（内存） |
| `.env` | 密钥与配置（`DB_URL`、`DEEPSEEK_API_KEY` 等），不要提交到 git |
| `01.聊天机器人_旧版备份.py` | 改造前的原始版本，留作对照 |
| `exports/` | `/export` 导出的 Markdown 文件 |

## 快速开始

```powershell
cd E:\PythonProject\Agent-Project

# 默认：连云端 PostgreSQL，并自动接着最近的会话聊
python "01.聊天机器人.py"

# 强制开一个新会话
python "01.聊天机器人.py" --new

# 不落库（本地临时聊）
python "01.聊天机器人.py" --memory

# 恢复指定会话（支持 ID 前缀）
python "01.聊天机器人.py" --session 20261212-1433

# 只列会话
python "01.聊天机器人.py" --list

# 临时换模型
python "01.聊天机器人.py" --model deepseek-v4-pro
```

依赖（已装则跳过）：

```powershell
pip install "psycopg[binary]==3.3.3" "psycopg-pool==3.3.0" langchain langchain-deepseek python-dotenv streamlit
```

## 网页版（浏览器里聊）

```powershell
cd E:\PythonProject\Agent-Project
streamlit run "01.聊天机器人.py"
```

浏览器会自动打开 `http://localhost:8501`。同一个文件两种启动方式：

- `python "01.聊天机器人.py"` → 终端版；
- `streamlit run "01.聊天机器人.py"` → 网页版（程序检测到 Streamlit 运行时后自动加载 `chat_web.py`）。

> 端口提示：如果之前用 `streamlit run 5.ai_partner2.py` 占着 8501，新命令会报 “Port 8501 is already in use”。
> 要么先关掉旧的那个窗口，要么指定端口：`streamlit run "01.聊天机器人.py" --server.port 8502`
> （8502 已为你启动好，直接打开 http://localhost:8502 就能看到）。

网页版和终端版共用数据库里的同一批会话，网页里发的消息终端能接着聊，反之亦然。
页面左侧栏可以：新建对话、切换历史会话、切换模型、编辑人设（含预设一键套用）、导出 Markdown、删除会话；
主区域用 `st.chat_message` 渲染历史，`st.chat_input` 发送，回复逐字流式显示。

网页版排障：

- **页面空白**：确认命令是 `streamlit run "01.聊天机器人.py"`，不要用 `python` 启动；终端里应看到
  `Local URL: http://localhost:8501`，关掉旧的 streamlit 进程再重开。
- **端口被占用**：`streamlit run "01.聊天机器人.py" --server.port 8503`。
- **连不上数据库**：页面会直接显示错误并给出排查顺序，不会白屏。

## 聊天中的命令

| 命令 | 作用 |
| --- | --- |
| `/help` | 帮助 |
| `/new` | 新建会话（沿用当前人设） |
| `/list` | 最近会话列表，`●` 标记当前会话 |
| `/switch <序号\|ID前缀>` | 切换会话（不带参数显示列表） |
| `/rename <标题>` | 重命名当前会话 |
| `/delete` | 删除当前会话（需输入 `y` 确认，级联删除消息） |
| `/history [条数]` | 查看当前会话最近消息（默认 10 条） |
| `/export` | 导出当前会话为 `exports/<会话ID>.md` |
| `/persona` | 查看当前人设 |
| `/persona 昵称 \| 性格` | 修改人设（只影响之后的对话） |
| `/persona 西西` | 使用内置预设 |
| `/exit` | 保存并退出（`exit` / `quit` / `bye` / `退出` 同效） |

## 数据表结构

首次运行自动 `CREATE TABLE IF NOT EXISTS`：

```sql
-- 会话
ai_chat_sessions(
  id             TEXT PRIMARY KEY,        -- 20261212-143311-62ca
  title          TEXT NOT NULL,           -- 默认取第一句用户消息
  ai_name        TEXT NOT NULL,
  ai_character   TEXT NOT NULL,
  model          TEXT NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
)

-- 消息
ai_chat_messages(
  id          BIGSERIAL PRIMARY KEY,
  session_id  TEXT NOT NULL REFERENCES ai_chat_sessions(id) ON DELETE CASCADE,
  role        TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
  content     TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
)
CREATE INDEX idx_ai_chat_messages_session ON ai_chat_messages(session_id, id);
```

想直接用 SQL 看聊天记录：

```sql
SELECT s.title, m.role, left(m.content, 60), m.created_at
FROM ai_chat_messages m JOIN ai_chat_sessions s ON s.id = m.session_id
ORDER BY m.id DESC LIMIT 20;
```

> 课程里用的 `checkpoints` 系列表是 LangGraph 的 `PostgresSaver` 存的“图状态”，结构和业务聊天记录不同。
> 本项目存的是可读、可查、可导出的业务消息；如果以后要做带工具调用的 Agent，再引入 `PostgresSaver` 做断点续跑更合适，两者可以共存于同一个库。

## 配置（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | — | 必填 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 兼容 OpenAI 协议 |
| `DB_URL` | — | 不填则退化为内存模式；格式 `postgresql://用户:密码@主机:5432/库名` |
| `DEEPSEEK_MODEL` | `deepseek-v4-flash` | 也可用 `--model` 临时覆盖 |
| `MAX_PAIRS_HISTORY` | `10` | 每次请求带最近多少轮（1 轮 = user + assistant） |
| `MAX_CONTEXT_CHARS` | `12000` | 上下文总字数上限，超出从最早整轮丢弃 |
| `DEEPSEEK_DISABLE_THINKING` | `true` | `true` 关闭思考链，更快更省；复杂推理可设 `false` |

上下文策略：先按轮数截断 → 再从最早整轮裁剪到字数上限以内 → 保证第一条是 `user`，且至少保留 1 轮，避免“只有半句话”的请求。

## 安全与排障

- **强烈建议改掉数据库密码**，并在腾讯云安全组把 5432 只放行你自己的公网 IP，别对 `0.0.0.0/0` 开放。
- 连接串可以加 `?sslmode=require`（前提是服务器开了 SSL；没开就用 `disable`）。
- 连不上数据库时程序会打印 `无法连接数据库` 并退出，先用下面的命令确认：
  ```powershell
  Test-NetConnection <云服务器IP> -Port 5432
  ```
  能通但认证失败，就是密码/库名/用户不对；不通就是安全组或 `pg_hba.conf` 的问题。
- Windows 终端若中文乱码：`chcp 65001`，程序内部已把 stdout/stderr 设为 UTF-8。
- 想看 LangChain 调用链：`.env` 里 `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` 即可。
