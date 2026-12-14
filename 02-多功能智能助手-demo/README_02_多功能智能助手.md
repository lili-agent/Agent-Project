# 02 · 多功能智能助手（LangChain 1.x 工具调用 Demo）

一个最小可运行的 **Tool Calling Agent**：用 LangChain 1.x 的 `create_agent` 把 5 个工具交给 DeepSeek 自主选择，验证“模型决定调哪个工具、按什么顺序调、如何把工具结果讲成人话”。

## 功能

| 工具 | 能力 | 说明 |
| --- | --- | --- |
| `get_weather` | 查询城市天气 | 内置 6 个城市的演示数据，后续可替换为和风天气 API / MCP |
| `calculator` | 数学计算 | 白名单函数 + `eval` 受限命名空间，支持 `sqrt`、`pow`、`sin`、`cos`、`log` 等 |
| `get_time_info` | 时间/日期 | 当前时间、今天、明天、昨天、星期几 |
| `convert_currency` | 货币转换 | CNY/USD/EUR/GBP/JPY/HKD，内置演示汇率 |
| `search_info` | 信息搜索 | 本地产品/新闻演示数据，可按分类过滤 |

> 这是一个**教学 Demo**：天气、汇率、搜索均为本地模拟数据，不依赖外部 API；重点是 Agent 的工具编排与多轮上下文。

## 架构

```
用户输入
  │
  ▼
create_agent(model=deepseek-v4-flash, tools=[5 个工具])
  │  ← SystemMessage 约束：先判断需要哪些工具，再按顺序调用
  ▼
工具结果回填 → 模型生成最终回答
  │
  ▼
self.messages 保留完整轨迹（含 tool_calls），支持多轮
```

- `SmartAssistant` 类封装模型、工具、系统提示词和对话历史；
- `chat()` 调用 `agent.invoke({"messages": ...})`，从返回消息里取最后一条无 `tool_calls` 的 AI 消息；
- 输入 `reset` 清空上下文，输入 `quit` / `exit` 退出。

## 运行

```powershell
cd E:\PythonProject\Agent-Project\02-多功能智能助手-demo

# 1) 在项目根目录准备 .env（不要提交）
#    DEEPSEEK_API_KEY=...
#    DEEPSEEK_BASE_URL=https://api.deepseek.com

# 2) 安装依赖
pip install langchain langchain-deepseek python-dotenv

# 3) 启动
python "02-多功能智能助手.py"
```

启动后会先自动跑 4 个示例（天气、计算、时间、汇率），然后进入交互模式。

## 示例问题

- `北京今天天气怎么样？`
- `帮我算一下 (25 + 17) * 3`
- `现在几点了？`
- `100 美元等于多少人民币？`
- `帮我查一下手机和 AI 新闻`

## 可扩展点

1. 把 `get_weather` 换成真实天气 API，或封装成 MCP Server；
2. 把 `search_info` 换成 Tavily / 博查等搜索工具；
3. 给 Agent 加 `ToolCallLimitMiddleware`、重试和超时；
4. 把对话历史落到 PostgreSQL，做成带记忆的版本（参考 `01-AI智能伴侣-聊天机器人`）。

## 安全

- API Key 只从根目录 `.env` 读取，代码中不写死；
- `.env` 已被 `.gitignore` 忽略，仓库只保留 `.env.example` 占位符。
