# Agent-Project

AI Agent / LLM 应用开发实践集：从 **工具调用**、**多轮记忆** 到 **RAG 检索重排 + FastAPI/SSE 服务化**，每个子项目都可以单独运行，并配有独立的 README。

> 说明：`03-Atguigu Assistant客服知识库` 是课程知识库练习，按需求**不纳入本仓库**；本仓库保留 01、02、04 三个可展示项目。

## 项目一览

| 目录 | 项目 | 技术栈 | 核心内容 |
| --- | --- | --- | --- |
| [`01-AI智能伴侣-聊天机器人`](01-AI智能伴侣-聊天机器人/README_01_聊天机器人.md) | AI 伴侣聊天机器人（终端 + Web） | Python、LangChain、DeepSeek、PostgreSQL、Streamlit | 人设系统、多会话管理、流式输出、云端持久化、上下文裁剪 |
| [`02-多功能智能助手-demo`](02-多功能智能助手-demo/README_02_多功能智能助手.md) | 多功能智能助手 | Python、LangChain 1.x、DeepSeek | `create_agent` + 5 个工具（天气/计算/时间/汇率/搜索）的 Tool Calling Demo |
| [`04-Atguigu客服Agent`](04-Atguigu客服Agent/README_04_客服Agent.md) | 智能客服 Agent（RAG + 记忆 + 工单） | FastAPI、LangChain 1.x、PostgreSQL、BGE-M3、Streamlit | 5 个工具、4 个 Middleware、知识库检索重排、短期/长期记忆、SSE 流式、管理后台 |

### 01 · AI 智能伴侣聊天机器人

- 同一个入口支持 **终端 CLI** 与 **Streamlit Web**；
- 人设（昵称 + 性格）、多会话新建/切换/重命名/删除/导出 Markdown；
- 消息写入 PostgreSQL，重启/换机器不丢；未配置数据库时自动退化为内存模式；
- 上下文只带最近 N 轮且不超过字符上限，保证首条为 `user`；
- 默认关闭 DeepSeek 思考链，首 token 约 1.3s → 0.3s。

### 02 · 多功能智能助手

- 用 `create_agent` 把 5 个 `@tool` 交给模型自主路由；
- 覆盖天气、数学、时间、货币、信息搜索五类任务；
- 代码短、依赖少，适合作为 **Tool Calling 入门示例**；
- 天气/汇率/搜索为本地演示数据，重点是 Agent 的工具编排与多轮上下文。

### 04 · 智能客服 Agent

- **后端**：FastAPI + SSE 流式，REST 管理接口；
- **Agent**：`create_agent` + 5 个工具（知识库检索、订单查询、建工单、长期记忆读写）；
- **上下文治理**：4 个 Middleware（历史裁剪、工具重试、单轮工具上限 8、模型调用上限 6）；
- **RAG**：9 章客服知识 → 21 个 chunk → BGE-M3 向量召回 8 条 → bge-reranker-v2-m3 重排 Top4；
- **记忆**：PostgreSQL 短期会话（最近 8 轮 / 12000 字符）+ 长期客户档案（jsonb，跨会话）；
- **前端**：Streamlit 双页面（客户对话 + 管理后台），含健康检查、重建索引、工单/客户记忆查看。

## 运行截图

> 截图均来自本地实际运行：01、04 为 Streamlit 页面，02 为终端运行输出。

### 01 · AI 智能伴侣聊天机器人

![01 运行界面](<01-AI智能伴侣-聊天机器人/web_page.png>)

### 02 · 多功能智能助手

![02 终端运行输出](<02-多功能智能助手-demo/run_02.png>)

### 04 · 智能客服 Agent

![04 运行界面](<04-Atguigu客服Agent/web_04.png>)

## 目录结构

```text
Agent-Project/
├── 01-AI智能伴侣-聊天机器人/
│   ├── 01.聊天机器人.py          # 入口：python=终端，streamlit run=Web
│   ├── chat_core.py              # 配置、人设、模型、上下文裁剪
│   ├── chat_store.py             # PostgreSQL / 内存存储
│   ├── chat_web.py               # Streamlit 界面
│   ├── README_01_聊天机器人.md
│   └── web_page.png
├── 02-多功能智能助手-demo/
│   ├── 02-多功能智能助手.py
│   ├── README_02_多功能智能助手.md
│   └── run_02.png                # 终端运行截图
├── 04-Atguigu客服Agent/
│   ├── agent.py                  # 模型 + 中间件 + 系统提示词 + SSE 事件流
│   ├── api.py                    # FastAPI 路由
│   ├── config.py                 # 路径 / .env / 模型 / 检索 / 端口
│   ├── db.py                     # PostgreSQL 连接池 + 建表 + CRUD
│   ├── embeddings.py             # BGE-M3 向量化
│   ├── knowledge.py              # 切片 / 建索引 / 检索 / 重排
│   ├── tools.py                  # 5 个 Agent 工具
│   ├── web.py                    # Streamlit 前端
│   ├── knowledge.txt             # 客服知识库语料
│   ├── README_04_客服Agent.md
│   └── web_04.png
├── .env.example                  # 环境变量占位符（无真实密钥）
├── .gitignore
├── 01.聊天机器人_旧版备份.py      # 01 改造前备份，仅作对照
├── requirements_full.txt
└── README.md
```

## 快速开始

```powershell
git clone <你的仓库地址> Agent-Project
cd Agent-Project

# 1) 建议使用虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2) 安装依赖（完整环境；也可按子项目 README 只装需要的包）
pip install -r requirements_full.txt

# 3) 复制环境变量模板，填入自己的 Key
Copy-Item .env.example .env
notepad .env

# 4) 按子项目 README 启动
cd "01-AI智能伴侣-聊天机器人"
python "01.聊天机器人.py"
```

- **01**：`python "01.聊天机器人.py"` 走终端；`streamlit run "01.聊天机器人.py"` 走 Web；不配置 `DB_URL` 自动使用内存模式。
- **02**：`python "02-多功能智能助手.py"`。
- **04**：先 `python knowledge.py --force` 建索引，再 `python -m uvicorn api:app --port 8601`，另开终端 `python -m streamlit run web.py --server.port 8503`。

## 环境变量

所有真实值只放在根目录 `.env`（已被 `.gitignore` 忽略）。仓库中的 `.env.example` 只有占位符。

| 变量 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | DeepSeek 模型调用 |
| `SILICONFLOW_API_KEY` / `SILICONFLOW_BASE_URL` | BGE-M3 Embedding、BGE Reranker（04 使用） |
| `ZHIPUAI_API_KEY` / `ZHIPUAI_BASE_URL` | 智谱模型备用通道 |
| `TAVILY_API_KEY` | Tavily 搜索（可选） |
| `MINERU_API_TOKEN` | MinerU 文档解析（可选） |
| `QWEATHER_API_KEY` | 和风天气（可选） |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | LangSmith 调用链追踪（可选） |
| `DB_URL` | PostgreSQL 连接串；01 不填则内存模式，04 需要 |
| `CS_API_TOKEN` | 04 的可选 API Token（请求头 `X-API-Token`） |
| `MAX_PAIRS_HISTORY` / `MAX_CONTEXT_CHARS` | 01 上下文轮数 / 字符上限 |
| `CS_TOP_K` / `CS_MIN_SCORE` / `CS_RERANK` / `CS_MAX_PAIRS` | 04 检索与记忆参数 |

## 安全说明

- `.env`、`.env.*` 已加入 `.gitignore`，仓库只保留 `.env.example`；
- README 截图中的数据库主机地址已脱敏为 `***.***.***.***`；服务器用户名/密码只存在于本地 `.env`，未提交；
- 代码中不硬编码真实 API Key；数据库连接串、JWT/Token 等敏感值均从环境变量读取；
- 如果某个 Key 曾经出现在提交历史或截图中，请立即到对应平台**吊销并重新生成**；
- 公开部署 04 时，建议把可选的 `X-API-Token` 换成 JWT / 网关鉴权，并限制 PostgreSQL 安全组来源 IP。

## 各项目独立 README

- [01 · AI 智能伴侣聊天机器人](01-AI智能伴侣-聊天机器人/README_01_聊天机器人.md)
- [02 · 多功能智能助手](02-多功能智能助手-demo/README_02_多功能智能助手.md)
- [04 · 智能客服 Agent](04-Atguigu客服Agent/README_04_客服Agent.md)
