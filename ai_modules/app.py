import time
import streamlit as st
from agent.react_agent import ReactAgent
from rag.knowledge_collector import collect
from rag.vector_store import VectorStore

# 启动时扫昨天日志，有新知识就入库
collect()

# 扫 schema 文档，有变更就更新 ChromaDB
VectorStore().file_to_chroma()

# 页面配置
st.set_page_config(page_title="旅游数据仓库 智能助手", layout="wide")

# 标题
st.title("旅游数据仓库 · 智能助手")
st.divider()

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