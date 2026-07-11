from langchain.agents import create_agent
from model.factory import chat_model
from utils.prompt_loader import load_query_prompt
from agent.tools.agent_tools import (
    run_query, describe_table, search_pois, generate_itinerary
)
from agent.tools.quality_tools import run_quality_check
from agent.tools.schema_lookup import schema_lookup
from agent.tools.middleware import monitor_tool, log_before_model, mode_switch

class ReactAgent():
    def __init__(self):
        self.agent = create_agent(
            model=chat_model,
            system_prompt=load_query_prompt(),
            tools=[schema_lookup, run_query, describe_table, run_quality_check,
                   search_pois, generate_itinerary],
            middleware=[monitor_tool, log_before_model, mode_switch]
        )

    @staticmethod
    def _extract_content(message) -> str:
        """兼容 AIMessage.content 的两种格式：字符串 和 content blocks 列表"""
        content = message.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            # 新版 LangChain 返回 [{'text': '...'}, ...] 格式
            return "".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in content
            )
        return str(content)

    def execute_stream(self, query: str):
        input_dict = {
            "messages":[
                {"role":"user", "content":query}
            ]
        }

        for chunk in self.agent.stream(input_dict, stream_mode="values", context={"itinerary":False}):
            latest_message = chunk["messages"][-1]
            text = self._extract_content(latest_message)
            if text:
                yield text.strip() + "\n"

if __name__ == '__main__':
    agent = ReactAgent()
    for chunk in agent.execute_stream("帮我查一下2021年Q3热度上升最快的5个景点"):
        print(chunk, end="", flush=True)
