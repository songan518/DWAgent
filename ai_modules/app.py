"""
旅游数据仓库 · 智能助手
统一 Gradio 界面：AI查数 | 路线推荐
"""
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import gradio as gr

CSS = """
.gradio-container { max-width: 100% !important; width: 100% !important; margin: 0 !important; padding: 10px 30px !important; }
footer { display: none !important; }
.contain { max-width: 100% !important; }
/* 标题放大 */
h1 { font-size: 2.2em !important; text-align: center !important; margin-bottom: 0.3em !important; }
/* Tab 标签放大 */
.tab-nav button { font-size: 1.3em !important; flex: 1 !important; text-align: center !important; }
/* 聊天框 */
.chatbot, .chatbot > div, .chatbot .messages, .chatbot .bubble-wrap { overflow-y: auto !important; min-height: 600px !important; }
/* 示例按钮 */
.example { font-size: 1.05em !important; padding: 10px 14px !important; }
/* 输入框 placeholder 始终可见 */
input::placeholder { opacity: 0.7 !important; }
"""

from agent_1_sql.agent import get_agent as get_sql_agent
from agent_2_itinerary.workflow import (
    get_agent as get_itinerary_agent,
    PARTNER_LABELS,
    PARTNER_SUB,
)
from agent_2_itinerary.itinerary_chain import CATEGORY_TYPES, ALL_CITIES


def init_agents():
    status = {}
    try:
        sa = get_sql_agent()
        status["sql_ok"] = sa.vectorstore is not None
    except Exception as e:
        status["sql_ok"] = False
        status["sql_error"] = str(e)
    try:
        ia = get_itinerary_agent()
        status["itin_ok"] = ia.llm is not None
    except Exception as e:
        status["itin_ok"] = False
        status["itin_error"] = str(e)
    return status


# ─── Tab 1: AI 查数 ────────────────────────────────────────────

SQL_EXAMPLES = [
    ["2021年Q3热度上升最快的5个景点是哪些？", "2021年哪些景点类型最受欢迎？"],
    ["2021年各季度排名第一的城市是哪个？",     "北京市有哪些文化场馆类的景点？"],
    ["三亚市2021年各季度访问人次是多少？",      "哪些城市的景点数量最多？"],
]


def chat_handler(message, history):
    if not message or not message.strip():
        yield "请输入问题"
        return
    agent = get_sql_agent()
    for output in agent.query_stream(message):
        yield output


# ─── Tab 2: 路线推荐 ────────────────────────────────────────────

_itin_first_run = True

def itinerary_handler(city, days, partner_label, partner_sub, categories):
    global _itin_first_run
    if _itin_first_run:
        yield "⏳ 首次生成行程较慢，正在查询景点数据（约需 10-30 秒）..."
        time.sleep(0.1)
        _itin_first_run = False
    if not city:
        yield "请选择一个城市"
        return
    agent = get_itinerary_agent()
    try:
        result = agent.recommend(city, int(days), partner_label, partner_sub, categories)
        yield result
    except Exception as e:
        yield f"生成行程时出错: {str(e)[:500]}"


def update_sub_labels(partner_label):
    """根据一级标签更新二级标签选项"""
    subs = PARTNER_SUB.get(partner_label, [])
    return gr.update(choices=["（无）"] + subs, value="（无）",
                     visible=len(subs) > 0)


# ─── 构建 UI ────────────────────────────────────────────────────

def create_app():
    with gr.Blocks(title="旅游数据仓库 智能助手") as demo:
        gr.Markdown("# 旅游数据仓库 · 智能助手")

        # ========================
        # Tab 1: AI 查数
        # ========================
        with gr.Tab("AI 查数"):
            gr.Markdown("用中文问数仓，Agent 自动生成 SQL 并返回结果。点击示例快速体验")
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

        # ========================
        # Tab 2: 路线推荐
        # ========================
        with gr.Tab("路线推荐"):
            gr.Markdown("选择偏好，AI 为你推荐景点。基于综合评分（历史热度 + 环比增长）排序，结合景点间距离聚类规划每日路线。")

            with gr.Row():
                city_dd = gr.Dropdown(choices=ALL_CITIES, label="目的地城市（可输入搜索）", value="北京市",
                                      filterable=True, allow_custom_value=True)
                days_sl = gr.Slider(1, 7, value=3, step=1, label="天数")

            with gr.Row():
                partner_dd = gr.Dropdown(choices=PARTNER_LABELS, label="出游类型", value="不限")
                partner_sub_dd = gr.Dropdown(choices=["（无）"], label="细分类型", value="（无）",
                                             visible=False, interactive=True)

            partner_dd.change(update_sub_labels, inputs=[partner_dd], outputs=[partner_sub_dd])

            with gr.Row():
                category_dd = gr.Dropdown(
                    choices=CATEGORY_TYPES, label="景点类型", value=[], multiselect=True
                )

            gen_btn = gr.Button("生成行程", variant="primary", size="lg")
            itin_out = gr.Markdown()

            gen_btn.click(
                itinerary_handler,
                inputs=[city_dd, days_sl, partner_dd, partner_sub_dd, category_dd],
                outputs=itin_out,
            )

    return demo


if __name__ == "__main__":
    print("=" * 60)
    print("Initializing agents...")
    status = init_agents()
    print(f"  SQL Agent: {'OK' if status['sql_ok'] else 'FAIL'}")
    print(f"  Itinerary Agent: {'OK' if status['itin_ok'] else 'FAIL'}")
    print("=" * 60)
    app = create_app()
    app.launch(server_name="0.0.0.0", server_port=7860, share=False, css=CSS)
