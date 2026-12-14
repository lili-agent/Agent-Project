import os
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model

#定义保留最近N轮对话的函数
def keep_recent_messages(messages,max_pairs):
    """
    保留最近的N轮对话
    max_pairs:保留的对话轮数（每轮=user+assistant）
    """
    #分离system消息和对话消息
    system_messages = [m for m in messages if m.get("role") == "system"]
    conversation_messages = [m for m in messages if m.get("role") != "system"]
    #只保留最近的消息对
    recent_messages = conversation_messages[-(max_pairs*2):]
    #返回：system+最近对话
    return system_messages + recent_messages

#加载配置文件
load_dotenv(override=True)

#1.基础配置
MODEL_NAME = "deepseek-v4-flash"
MAX_PAIRS_HISTORY = 10
EXIT_WORD = "quit"

#2.初始化大模型
model = init_chat_model(
    model=MODEL_NAME,
    model_provider="deepseek",
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url=os.getenv("DEEPSEEK_BASE_URL"),
)

#3.维护一个消息列表
messages = [
    {"role": "system", "content": "你是麦麦姐姐,是我家知识回答店的数字员工,也是一名耐心的AI助手,可以回答用户的问题"},
]

#4.交互
print(f"请输入具体的问题,当输入{EXIT_WORD}时,对话结束")
i = 1  #对话轮数
while True:
    print("\n","="*10,f"第{i}轮对话开始","="*10,"\n")

    user_input = input("请输入您的问题:  ")
    # 判断是否结束当前会话
    if user_input == EXIT_WORD:
        print("会话已结束,欢迎下次再来")
        break
    else:
        #5.将用户信息添加到消息列表中
        messages.append({"role": "user", "content": user_input})

        print("麦麦姐姐: ",end="",flush=True)

        #6.优化历史记忆
        memory_messages = keep_recent_messages(messages,MAX_PAIRS_HISTORY)

        #7.拼接AI回复的消息信息
        reply_content = ""

        #8.流式输出模型的响应
        for chunk in model.stream(memory_messages):
            if chunk.content:
                print(chunk.content,end="",flush=True)
                reply_content += chunk.content

        print("\n", "=" * 10, f"第{i}轮对话结束", "=" * 10, "\n")

        i += 1  #对话轮数增加

        #9.将AI回复的消息添加到消息列表中
        messages.append({"role": "assistant", "content": reply_content})

