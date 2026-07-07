"""
旅游数据仓库 · AI 智能助手
统一 Gradio 界面：AI查数 | 路线推荐 | 质量报告
"""
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import gradio as gr

CSS = """
.gradio-container { max-width: 1400px !important; margin: auto !important; }
footer { display: none !important; }
.chatbot { overflow-y: auto !important; }
"""

from agent_1_sql.sql_agent import get_agent as get_sql_agent
from agent_2_itinerary.itinerary_chain import (
    get_agent as get_itinerary_agent,
    PARTNER_LABELS,
    PARTNER_SUB,
    CATEGORY_TYPES,
    ALL_CITIES,
)
from agent_3_quality.quality_graph import run_quality_check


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
    status["quality_ok"] = True
    return status


# ─── Tab 1: AI 查数 ────────────────────────────────────────────

SQL_EXAMPLES = [
    "2021年Q3热度上升最快的5个景点是哪些？",
    "中频用户最偏爱哪些景点类型？",
    "2021年各季度排名第一的城市是哪个？",
    "北京市有哪些文化场馆类的景点？",
    "有多少用户处于流失状态？",
    "三亚市2021年各季度访问人次是多少？",
]


def chat_handler(message, history):
    if not message or not message.strip():
        return "请输入问题"
    agent = get_sql_agent()
    result = agent.query(message)
    if result["error"]:
        return f"**SQL:**\n```sql\n{result['sql']}\n```\n\n**错误:** {result['error']}"
    df = result["data"]
    if df is None or len(df) == 0:
        return f"**SQL:**\n```sql\n{result['sql']}\n```\n\n**结果:** 查询无数据"
    md = f"**SQL:**\n```sql\n{result['sql']}\n```\n\n**结果:** ({len(df)} 行)\n\n"
    md += df.head(50).to_markdown(index=False)
    if len(df) > 50:
        md += f"\n\n*(仅显示前 50 行)*"
    return md


# ─── Tab 2: 路线推荐 ────────────────────────────────────────────

def itinerary_handler(city, days, partner_label, partner_sub, categories):
    time.sleep(0.15)  # 让 Gradio 先渲染按钮 loading
    if not city:
        return "请选择一个城市"
    agent = get_itinerary_agent()
    try:
        result = agent.recommend(city, int(days), partner_label, partner_sub, categories)
        return result
    except Exception as e:
        return f"生成行程时出错: {str(e)[:500]}"


def update_sub_labels(partner_label):
    """根据一级标签更新二级标签选项"""
    subs = PARTNER_SUB.get(partner_label, [])
    return gr.update(choices=["（无）"] + subs, value="（无）",
                     visible=len(subs) > 0)


# ─── Tab 3: 质量报告 ────────────────────────────────────────────

def quality_handler(layer):
    time.sleep(0.15)
    try:
        result = run_quality_check(layer)
        return result.get("report", "报告生成失败")
    except Exception as e:
        return f"质量检查出错: {str(e)[:500]}"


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
                chatbot=gr.Chatbot(height=650),
                textbox=gr.Textbox(
                    placeholder="例如：2021年Q3热度上升最快的5个景点是哪些？",
                    container=False,
                ),
                examples=SQL_EXAMPLES,
                title="",
            )

        # ========================
        # Tab 2: 路线推荐
        # ========================
        with gr.Tab("路线推荐"):
            gr.Markdown("选择偏好，AI 为你推荐景点。基于景点分类和热度排序，未考虑实际距离。")

            with gr.Row():
                city_dd = gr.Dropdown(choices=ALL_CITIES, label="目的地城市", value="北京市")
                days_sl = gr.Slider(1, 7, value=3, step=1, label="天数")

            with gr.Row():
                partner_dd = gr.Dropdown(choices=PARTNER_LABELS, label="出游类型", value="不限")
                partner_sub_dd = gr.Dropdown(choices=["（无）"], label="细分类型", value="（无）",
                                             visible=False, interactive=True)

            partner_dd.change(update_sub_labels, inputs=[partner_dd], outputs=[partner_sub_dd])

            with gr.Row():
                category_dd = gr.Dropdown(
                    choices=CATEGORY_TYPES, label="景点类型", value=["不限"], multiselect=True
                )

            gen_btn = gr.Button("生成行程", variant="primary", size="lg")
            itin_out = gr.Markdown()

            gen_btn.click(
                itinerary_handler,
                inputs=[city_dd, days_sl, partner_dd, partner_sub_dd, category_dd],
                outputs=itin_out,
            )

        # ========================
        # Tab 3: 质量报告
        # ========================
        with gr.Tab("质量报告"):
            gr.Markdown("一键检查数仓各层数据质量：空值率、引用完整性、数值范围。")
            with gr.Row():
                layer_radio = gr.Radio(["all", "ods", "dwd", "dws", "ads"], value="all", label="检查层级")
                quality_btn = gr.Button("开始检查", variant="primary", size="lg")
            quality_out = gr.Markdown()
            quality_btn.click(quality_handler, inputs=[layer_radio], outputs=quality_out)

    return demo


if __name__ == "__main__":
    print("=" * 60)
    print("Initializing agents...")
    status = init_agents()
    print(f"  SQL Agent: {'OK' if status['sql_ok'] else 'FAIL'}")
    print(f"  Itinerary Agent: {'OK' if status['itin_ok'] else 'FAIL'}")
    print(f"  Quality Agent: {'OK' if status['quality_ok'] else 'FAIL'}")
    print("=" * 60)
    app = create_app()
    app.launch(server_name="0.0.0.0", server_port=7860, share=False, css=CSS)
