import time, atexit

import streamlit as st
from agent.react_agent import ReactAgent
from rag.knowledge_collector import collect

atexit.register(collect)

# 页面配置
st.set_page_config(page_title="旅游数据仓库 智能助手", layout="wide")

# 标题
st.title("旅游数据仓库 · 智能助手")
st.divider()

# 示例问题
with st.expander("示例问题"):
    st.markdown("""
    - 2021年Q3热度上升最快的5个景点是哪些？
    - 2021年哪些景点类型最受欢迎？
    - 2021年各季度排名第一的城市是哪个？
    - 北京市有哪些文化场馆类的景点？
    - 三亚市2021年各季度访问人次是多少？
    - 帮我规划北京3日游，家庭出行，偏好历史人文
    """)

# 初始化 agent
if "agent" not in st.session_state:
    st.session_state["agent"] = ReactAgent()

# 初始化消息记录
if "message" not in st.session_state:
    st.session_state["message"] = []

# 渲染历史消息
for message in st.session_state["message"]:
    st.chat_message(message["role"]).write(message["content"])

# 用户输入
prompt = st.chat_input(placeholder="在此输入问题...")

if prompt:
    st.chat_message("user").write(prompt)
    st.session_state["message"].append({"role": "user", "content": prompt})

    response_messages = []
    with st.spinner("思考中..."):
        res_stream = st.session_state["agent"].execute_stream(prompt)

        def capture(generator, cache_list):
            for chunk in generator:
                cache_list.append(chunk)

                for char in chunk:
                    time.sleep(0.01)
                    yield char

        st.chat_message("assistant").write_stream(capture(res_stream, response_messages))
        st.session_state["message"].append({"role": "assistant", "content": response_messages[-1]})
        st.rerun()
