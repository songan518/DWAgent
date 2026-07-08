"""
旅游数据仓库 · 智能助手
"""
import sys, uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import gradio as gr

CSS = """
.gradio-container { max-width: 100% !important; width: 100% !important; margin: 0 !important; padding: 10px 30px !important; }
footer { display: none !important; }
.contain { max-width: 100% !important; }
.chatbot, .chatbot > div, .chatbot .messages, .chatbot .bubble-wrap { overflow-y: auto !important; min-height: 600px !important; }
"""

from agent_1_sql.agent import get_agent as get_sql_agent

# 会话级 thread_id，持久化跨轮次记忆
_session_thread_id = str(uuid.uuid4())[:8]
def init_agents():
    status = {}
    try:
        sa = get_sql_agent()
        status["sql_ok"] = True
    except Exception as e:
        status["sql_ok"] = False
        status["sql_error"] = str(e)
    return status


# ─── Tab 1: AI 查数 ────────────────────────────────────────────

SQL_EXAMPLES = [
    "2021年Q3热度上升最快的5个景点是哪些？",
    "2021年哪些景点类型最受欢迎？",
    "2021年各季度排名第一的城市是哪个？",
    "北京市有哪些文化场馆类的景点？",
    "三亚市2021年各季度访问人次是多少？",
    "哪些城市的景点数量最多？",
]


def chat_handler(message, history):
    if not message or not message.strip():
        yield "请输入问题"
        return
    agent = get_sql_agent()
    for output in agent.query_stream(message, thread_id=_session_thread_id):
        yield output


# ─── 构建 UI ────────────────────────────────────────────────────

def create_app():
    with gr.Blocks(title="旅游数据仓库 智能助手") as demo:
        gr.Markdown("# 旅游数据仓库 · 智能助手")

        gr.ChatInterface(
            fn=chat_handler,
            chatbot=gr.Chatbot(height=750),
            textbox=gr.Textbox(
                placeholder="在此输入问题...",
                container=False,
            ),
            examples=SQL_EXAMPLES,
            title="",
        )

    return demo


if __name__ == "__main__":
    print("=" * 60)
    print("Initializing agents...")
    status = init_agents()
    print(f"  SQL Agent: {'OK' if status['sql_ok'] else 'FAIL'}")
    print("=" * 60)
    app = create_app()
    app.launch(server_name="0.0.0.0", server_port=7860, share=False, css=CSS)
