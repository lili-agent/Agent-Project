# 04 · Atguigu 客服 Agent（前端 + 后端 + 知识库 + 记忆）

把 `03.Atguigu Assistant客服知识库.ipynb` 里的「Milvus RAG 演示」，重做成一个可运行、可展示的**真·Agent 项目**：

- **后端**：FastAPI（`api.py`），SSE 流式输出，REST 管理接口
- **前端**：Streamlit 双页面（`web.py`）——客户对话页 + 管理后台
- **Agent**：LangChain 1.x `create_agent` + 4 个中间件 + 5 个工具
- **知识库**：`knowledge.txt`（9 章客服知识，256 行）→ 21 个切片 → 向量检索 + 重排
- **记忆**：短期会话（PostgreSQL `cs_messages`，最近 8 轮）+ 长期客户档案（`cs_customers.facts`，跨会话）
- **持久化**：PostgreSQL 远程库（复用 chapter10 的 `langchain_db`），不依赖 Milvus / pgvector

```
E:\PythonProject\Agent-Project\04-Atguigu客服Agent\
├── config.py          # 路径 / .env / 模型 / 检索 / 端口等全部配置
├── db.py              # PostgreSQL：连接池 + 建表 + 订单/会话/消息/工单/知识库 CRUD
├── embeddings.py      # BAAI/bge-m3 向量化（直连 OpenAI SDK，见“踩坑”）
├── knowledge.py       # 切片、建索引、检索（向量召回 → 重排）  CLI: python knowledge.py --force
├── tools.py           # 5 个 Agent 工具
├── agent.py           # 模型 + 中间件 + 系统提示词 + SSE 事件流
├── api.py             # FastAPI 路由          uvicorn api:app --port 8601
├── web.py             # Streamlit 前端        streamlit run web.py --server.port 8503
├── knowledge.txt      # 客服知识库语料
└── web_04.png         # 前端截图
```

---

## 一、架构

```
┌────────────┐  HTTP/SSE   ┌─────────────────────────────────────────────┐
│ 浏览器      │ ──────────▶ │ FastAPI :8601  (api.py)                     │
│ Streamlit  │             │  /api/sessions/{id}/chat  → SSE token/tool  │
│ :8503      │ ◀────────── │                                             │
└────────────┘             │  agent.py: create_agent(deepseek-v4-flash)  │
                           │   ├─ 中间件: trim_history / ToolRetry        │
                           │   │        ToolCallLimit / ModelCallLimit   │
                           │   ├─ 工具: search_knowledge_base / lookup_order
                           │   │        create_support_ticket / remember
                           │   │        get_customer_profile             │
                           │   └─ 记忆: 最近 8 轮消息 + 客户 facts        │
                           └───────────────┬─────────────────────────────┘
                                           │ psycopg3 连接池
                    ┌──────────────────────▼──────────────────────┐
                    │ PostgreSQL <云服务器IP>:5432/langchain_db    │
                    │ cs_sessions / cs_messages / cs_customers     │
                    │ cs_orders / cs_tickets / kb_chunks           │
                    └─────────────────────────────────────────────┘
```

为什么是「FastAPI + Streamlit 两个进程」而不是纯 Streamlit 直连？

1. 业务逻辑（工具、检索、记忆）只有一份，放后端；将来加移动端 / 企业微信 / 网页 JS 前端时不用重写。
2. FastAPI 的 `EventSourceResponse` 天然支持 SSE 流式；Streamlit 进程重启不会断掉 API 服务。
3. `/api/*` 可单独用 curl / Postman / 自动化测试验证——`_e2e` 脚本就是直接打 API。

为什么**不用 MCP**：MCP 解决的是「多个应用共享同一批工具」，本项目的 5 个工具只服务这一个 Agent，进程内 `@tool` 最简单；将来要接 CRM/工单系统等外部 MCP Server，再把工具换成 `langchain-mcp-adapters` 即可，Agent 主体不用动。

---

## 二、快速启动

```powershell
cd E:\PythonProject\Agent-Project\04-Atguigu客服Agent
$env:PYTHONUTF8 = "1"          # Windows 控制台中文/emoji 输出需要

# 1) 首次：建表 + 灌演示订单 + 建知识库索引（已建好可跳过）
python knowledge.py --force

# 2) 起后端（8601）
python -m uvicorn api:app --host 127.0.0.1 --port 8601

# 3) 另开一个终端起前端（8503）
python -m streamlit run web.py --server.port 8503

# 浏览器打开 http://localhost:8503
```

> 注意：8501 被 `5.ai_partner2.py` 占用，8502 被 01 的 web 占用，所以本项目用 **8503**。
> 数据库 / 模型密钥都从项目根目录 `E:\PythonProject\Agent-Project\.env` 读取（`DB_URL`、`DEEPSEEK_API_KEY`、`SILICONFLOW_API_KEY`）。

可选环境变量（`config.py` 均有默认值）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CS_API_TOKEN` | 空 | 非空时 `/api/*` 要求 `X-API-Token` 头 |
| `CS_TOP_K` | 4 | 检索返回切片数 |
| `CS_MIN_SCORE` | 0.25 | 低于该分数视为“知识库没有依据” |
| `CS_RERANK` | true | 是否调用 bge-reranker-v2-m3 重排 |
| `CS_MAX_PAIRS` | 8 | 短期记忆保留的问答轮数 |
| `CS_MAX_CONTEXT_CHARS` | 12000 | 历史消息字符上限 |
| `API_PORT` / `WEB_PORT` | 8601 / 8503 | 端口 |

---

## 三、接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 知识库切片数 |
| POST | `/api/sessions` | 建会话 `{customer_id}` |
| GET | `/api/sessions?customer_id=` | 会话列表（标题/消息数/时间） |
| PATCH | `/api/sessions/{sid}` | 改标题 |
| DELETE | `/api/sessions/{sid}` | 删会话（级联删消息） |
| GET | `/api/sessions/{sid}/messages` | 会话历史 |
| POST | `/api/sessions/{sid}/chat` | **SSE 流式问答** |
| GET | `/api/kb/stats` | 知识库统计 |
| POST | `/api/kb/reindex?force=true` | 重建索引 |
| GET | `/api/customers/{cid}` | 客户长期记忆 |
| GET | `/api/tickets?customer_id=` | 工单列表 |

`chat` 的 SSE 事件（`data: {"type": ...}`）：

```text
event: token   → 增量文本
event: tool    → 工具调用（name / input）
event: done    → 完整回答 + 标题 + done=true
event: error   → 出错信息（已生成的部分仍会落库）
```

curl 示例：

```bash
curl -N -X POST http://127.0.0.1:8601/api/sessions/<sid>/chat \
  -H "Content-Type: application/json" \
  -d '{"customer_id":"demo-user","message":"A1001 为什么不能退款？"}'
```

---

## 四、关键设计说明（面试可讲）

### 1. 短期记忆 vs 长期记忆

- **短期**：`cs_messages` 存全量消息，但回答时只带最近 `CS_MAX_PAIRS=8` 轮、且总字符 ≤12000。裁剪由 `@before_model` 中间件完成——只丢最老的整段（user+assistant+tool 成组），不会把 tool_call 和 tool_result 拆开导致 400。
- **长期**：`cs_customers.facts`（jsonb）存“称呼/套餐/关注点”等稳定信息，由 `remember_customer` 工具写入、`get_customer_profile` 读取，**跨会话生效**。
- **为什么不直接用 LangGraph `PostgresSaver` checkpointer**：checkpointer 存的是 graph 状态（不可读、难导出、难按会话查询），而客服场景需要“会话列表 / 历史导出 / 按客户查工单”。所以自己建表；如果以后要做“中断-恢复”的长任务 Agent，再挂 checkpointer 不冲突。

### 2. RAG：Milvus → PostgreSQL 数组

- 远程 PostgreSQL 16 是通用镜像，**没有 pgvector 扩展**（只有 pg_trgm，且未安装），本机也没起 Milvus Docker。于是把 1024 维向量存 `double precision[]`，检索时用 numpy 余弦——知识库只有 21 条切片，全表加载后一次矩阵乘法耗时 <1ms，完全够用。
- **踩坑（重要）**：最初用 `langchain.embeddings.init_embeddings(model="openai:Pro/BAAI/bge-m3")`，返回的向量语义是坏的——同一句话，LangChain 封装与 OpenAI SDK 直连的余弦只有 **0.318**，检索结果排序混乱（“退款问题”top1 竟是“外部协作者”）。改成**直接 OpenAI SDK**：

  ```python
  client.embeddings.create(model="BAAI/bge-m3", input=texts, encoding_format="float")
  ```

  之后同一问题的 top1 得分 **0.99**，检索恢复正常。教训：向量化链路要单独做“同文本自相似 + 已知 query 的 top1 命中”校验，不能只测“接口通”。
- **重排**：向量召回 8 条候选后调 `BAAI/bge-reranker-v2-m3`（SiliconFlow `/rerank`），按 `relevance_score` 排序、阈值 0.05；重排服务挂了自动退回向量分，不影响主流程。
- **拒绝幻觉**：系统提示词要求“先检索、按知识库原文回答、末尾标 `依据：章节`、检索为空就说不知道并建议转人工”。

### 3. 工具（5 个）

| 工具 | 作用 | 为什么需要 |
|---|---|---|
| `search_knowledge_base` | 检索客服知识库 | 政策类问题的唯一事实来源 |
| `lookup_order` | 查订单事实（套餐/金额/状态/支付时间/距今几天/用量百分比） | 退款、额度问题必须结合“订单事实 + 规则”才能判 |
| `create_support_ticket` | 建转人工工单 | 投诉 / 解决不了时的兜底动作，有真实副作用 |
| `remember_customer` | 写长期记忆 | 让“我叫小王”跨会话有效 |
| `get_customer_profile` | 读长期记忆 | 新会话开场就认识老客户 |

### 4. 中间件（LangChain 1.x）

```python
MIDDLEWARE = [
    trim_history,                                               # 自写：@before_model 裁历史
    ToolRetryMiddleware(max_retries=1),                         # 工具/检索失败重试 1 次
    ToolCallLimitMiddleware(run_limit=8, exit_behavior="continue"),  # 单次请求最多 8 次工具
    ModelCallLimitMiddleware(run_limit=6, exit_behavior="end"),      # 防死循环
]
```

---

## 五、数据表（自动建表）

| 表 | 关键列 | 说明 |
|---|---|---|
| `cs_sessions` | id, customer_id, title, created_at, updated_at | 会话；标题由首问自动生成 |
| `cs_messages` | session_id, role, content, meta(jsonb) | `meta.tools` 记录本轮调用的工具 |
| `cs_customers` | customer_id, name, facts(jsonb) | 长期记忆：`{"items": ["称呼：小王；..."]}` |
| `cs_orders` | order_id, plan, amount, status, purchase_at, monthly_quota, ai_used | 演示订单 A1001~A1004 |
| `cs_tickets` | customer_id, session_id, subject, detail, status | 转人工工单 |
| `kb_chunks` | chunk_index, title, content, embedding double precision[], updated_at | 知识库切片 |

演示订单（`init_db()` 自动灌入，按“当前时间”生成，保证“距今几天”永远合理）：

| 订单 | 套餐 | 状态 | 支付时间 | 当月用量 |
|---|---|---|---|---|
| A1001 | 专业版年付 ￥2388 | paid | 20 天前 | 18600/30000（62%） |
| A1002 | 基础版月付 ￥99 | paid | 3 天前 | 400/5000（8%） |
| A1003 | 专业版月付 ￥199 | paid | 6 天前 | 9000/30000（30%） |
| A1004 | 基础版月付 ￥99 | refunded | 60 天前 | 1200/5000 |

---

## 六、试玩话术（覆盖每个设计点）

1. `你好，我的订单 A1001 申请退款被拒了，为什么？` → 工具链：检索 + 查订单；回答引用“六、退款规则第 2 条”
2. `我叫小王，买的是专业版年付，主要关心发票和额度`（会话 A）→ 调 `remember_customer`
3. `你还记得我叫什么、买的什么套餐吗？`（**新会话 B**）→ 调 `get_customer_profile`，答出小王 → 长期记忆生效
4. `我要投诉，你们退款规则太不合理了，转人工` → 生成工单，管理后台可见
5. `你们支持微信支付吗？` → 知识库无依据 → 回答“不知道/建议转人工”，不编造
6. 管理后台页 → 看健康状态、重建知识库索引、工单列表、客户长期记忆

---

## 七、验证记录（2026-12-12）

- `health`: `status=ok, kb_chunks=21`；索引 21 切片。
- 退款链路：SSE 依次 `search_knowledge_base` → `lookup_order`，答案包含 2026-11-22、距今 20 天、18600/30000(62%)、规则出处；落库 user+assistant 两条，标题自动生成。
- 记忆链路：会话 A 写入 → 新会话 B 读回（`facts=['称呼：小王；购买套餐：专业版年付；主要关注：发票、额度问题']`）。
- 工单链路：工单 #1 写入并查询可见；重命名/删除接口均 200。
- 前端：Streamlit AppTest 两个页面 0 异常；无头 Edge 截图见 `web_04.png`。
- 检索自检：同一文本自相似 1.000；“退款问题”top1 0.99（修复前 0.318 的同模型对照）。

---

## 八、已知限制 / 下一步

1. 鉴权只有可选的 `X-API-Token`；公网部署应换 JWT / 网关限流。
2. 向量全表加载，切片 >5000 条时应迁 Milvus 或给 PG 装 pgvector（`CREATE EXTENSION vector` 需镜像支持）。
3. SSE 断线后前端不自动重连（Streamlit 每次重跑会重新拉取消息，影响小）。
4. 知识库更新需手动 `POST /api/kb/reindex?force=true`（或重启服务首次自动建）。
5. 工单只有「创建/查看」，没有状态流转（assign/resolve），可作为下一步扩展。
