from langchain.agents import create_agent
from model.factory import chat_model
from utils.prompt_loader import load_query_prompt
from agent.tools.agent_tools import AGENT_TOOLS
from agent.tools.quality_tools import run_quality_check
from agent.tools.middleware import monitor_tool, log_before_model, mode_switch

class ReactAgent():
    def __init__(self):
        self.agent = create_agent(
            model=chat_model,
            system_prompt=load_query_prompt(),
            tools=[*AGENT_TOOLS, run_quality_check],
            middleware=[monitor_tool, log_before_model, mode_switch]
        )

    #流式输出
    def execute_stream(self, query):
        input_dict = {
            "messages":[
                {"role":"user", "content":query}
            ]
        }

        for chunk in self.agent.stream(input_dict, stream_mode="messages", context={"itinerary": False}):
            content = chunk.content
            if isinstance(content, str):
                text = content

            elif isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, dict):
                        chunk = block.get("text", "")
                    else:
                        chunk = str(block)
                    parts.append(chunk)
                text = "".join(parts)

            else:
                text = str(content)

            if text:
                yield text.strip() + "\n"

if __name__ == '__main__':
    agent = ReactAgent()
    for chunk in agent.execute_stream("帮我查一下2021年Q3热度上升最快的5个景点"):
        print(chunk, end="", flush=True)
