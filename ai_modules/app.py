import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
from agent.react_agent import ReactAgent
from rag.vector_store import VectorStore

# --初始化---------------------------------

# 扫 schema 文档，有变更就更新 ChromaDB
VectorStore().file_to_chroma()

# 初始化 agent
if "agent" not in st.session_state:
    st.session_state["agent"] = ReactAgent()

# 初始化消息记录
if "message" not in st.session_state:
    st.session_state["message"] = []

# --页面---------------------------------

st.title("旅游数据仓库 · 智能助手")
st.divider()

# 渲染历史消息
for msg in st.session_state["message"]:
    st.chat_message(msg["role"]).write(msg["content"])

# 用户输入
prompt = st.chat_input("在此输入问题...")

if prompt:

    #输出用户问题到聊天界面
    st.chat_message("user").write(prompt)
    st.session_state["message"].append({"role": "user", "content": prompt})

    response_messages = []
    with st.spinner("思考中..."):
        #调用agent获得答案
        res_stream = st.session_state["agent"].execute_stream(prompt)

        def capture(generator, cache_list):
            for chunk in generator:
                cache_list.append(chunk)

                for char in chunk:
                    time.sleep(0.01)
                    yield char

        #流式输出
        st.chat_message("assistant").write_stream(capture(res_stream, response_messages))

    # 只存最终答案，思考/工具调用过程不保留
    st.session_state["message"].append({"role": "assistant", "content": response_messages[-1]})
    st.rerun()