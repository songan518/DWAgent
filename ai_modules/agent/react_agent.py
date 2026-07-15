from langchain.agents import create_agent
from langgraph.checkpoint.memory import MemorySaver
from langchain_core.messages import AIMessage
from model.factory import chat_model
from utils.prompt_loader import load_system_prompt
from agent.tools.agent_tools import AGENT_TOOLS
from agent.tools.quality_tools import QUALITY_TOOLS
from agent.tools.middleware import monitor_tool, log_before_model, mode_switch

class ReactAgent():
    def __init__(self):
        self.agent = create_agent(
            model=chat_model,
            system_prompt=load_system_prompt(),
            tools=[*AGENT_TOOLS, *QUALITY_TOOLS],
            middleware=[monitor_tool, log_before_model, mode_switch],
            checkpointer=MemorySaver()
        )

    #流式输出
    def execute_stream(self, query, thread_id="default"):
        input_dict = {"messages": [{"role": "user", "content": query}]}

        config = {"configurable": {"thread_id": thread_id}}

        #流式输出，字典里关闭行程规划信号
        for chunk in self.agent.stream(input_dict, stream_mode="values", config=config, context={"itinerary": False}):

            # 跳过工具返回值（ToolMessage），只处理 AI 消息
            last_msg = chunk["messages"][-1]
            if not isinstance(last_msg, AIMessage):
                continue

            # 有工具调用 → 显示调了哪些工具
            if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
                tc = last_msg.tool_calls
                tool_names = [t.get("name", "") for t in tc]
                yield f"\n🔧 调用: {', '.join(tool_names)}\n"

            # 显示 AI 的思考文本
            content = last_msg.content
            if not content:
                continue

            if isinstance(content, str):
                text = content

            elif isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, dict):
                        text_piece = block.get("text", "")
                    else:
                        text_piece = str(block)
                    parts.append(text_piece)
                text = "".join(parts)

            else:
                text = str(content)

            if text:
                yield text.strip() + "\n"

if __name__ == '__main__':
    agent = ReactAgent()
    for chunk in agent.execute_stream("帮我查一下2021年Q3热度上升最快的5个景点", thread_id="test"):
        print(chunk, end="", flush=True)
