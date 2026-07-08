"""
Agent 1: SQL 数据分析 Agent
使用 LangChain 原生 bind_tools — 不再手写 JSON 解析
plan → act(执行tool) → reflect → answer or plan
"""
from pathlib import Path
import sys, json, re
sys.path.insert(0, str(Path(__file__).parent.parent))

from typing import TypedDict, Annotated
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, SystemMessage
from common.llm_client import get_llm
from .tools import SQL_TOOLS

MAX_ITERATIONS = 4


# ─── State ───────────────────────────────────────────────────

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    user_question: str
    iteration: int
    has_query: bool
    next_action: str


# ─── System Prompt ───────────────────────────────────────────

SYSTEM_PROMPT = """你是旅游数据仓库的 SQL 查询系统，不是聊天机器人。

你必须使用工具查询数据仓库中的真实数据。不要凭空回答，不要建议 SQL 而不执行。

## 工作流程
1. 如果不确定用哪个表 → describe_table(table_name)
2. 了解表结构后 → run_query(sql) 查询数据
3. 如果结果不符合预期 → 调整 SQL 重试
4. 获得足够数据后 → 给出结论

## 数据知识
- 时间: 2011-2021, ads 表仅 2021 Q1-Q4
- is_hot_rising: 环比>0.3为"是"
- blog_id 是游记ID非用户ID
- explode() 必须子查询, 中文字段用单引号

## 可用表
ads.ads_user_portrait, ads.ads_top50_attractions_last_year, ads.ads_city_top10_last_year,
dwd.dwd_poi_info, dwd.dwd_user_travel_sequence_info,
dws.dws_user_travel_month, dws.dws_attraction_travel_quarter, dws.dws_city_travel_quarter
"""


# ─── Graph ───────────────────────────────────────────────────

def node_agent(state: AgentState) -> AgentState:
    """Agent 节点: LLM with bound tools, 一步推理+决策"""
    llm = get_llm(temperature=0.1)
    llm_with_tools = llm.bind_tools(SQL_TOOLS)

    messages = [SystemMessage(content=SYSTEM_PROMPT)] + list(state.get("messages", []))
    resp = llm_with_tools.invoke(messages)

    state["messages"] = [resp]

    state["iteration"] = state.get("iteration", 0) + 1
    # 检查是否有 tool_calls
    if hasattr(resp, "tool_calls") and resp.tool_calls:
        state["next_action"] = "act"
    else:
        state["next_action"] = "reflect"
    return state


def node_act(state: AgentState) -> AgentState:
    """执行节点: 只执行 LLM 指定的工具，不做任何决策"""
    messages = list(state.get("messages", []))
    last_msg = messages[-1] if messages else None

    if not last_msg or not hasattr(last_msg, "tool_calls") or not last_msg.tool_calls:
        state["next_action"] = "reflect"
        return state

    results = []
    for tc in last_msg.tool_calls:
        tool_name = tc.get("name", "")
        tool_args = tc.get("args", {})
        tool_id = tc.get("id", "")

        # 查找并执行工具
        for tool in SQL_TOOLS:
            if tool.name == tool_name:
                try:
                    result = tool.invoke(tool_args)
                except Exception as e:
                    result = f"工具执行错误: {str(e)[:300]}"
                results.append(ToolMessage(content=str(result), tool_call_id=tool_id, name=tool_name))
                if tool_name == "run_query":
                    state["has_query"] = True
                break
        else:
            results.append(ToolMessage(content=f"未知工具: {tool_name}", tool_call_id=tool_id, name=tool_name))

    state["messages"] = results
    state["iteration"] = state.get("iteration", 0) + 1
    state["next_action"] = "reflect"
    return state


def node_reflect(state: AgentState) -> AgentState:
    """反思节点: 判断是否继续"""
    i = state.get("iteration", 0)
    has_q = state.get("has_query", False)

    if i >= MAX_ITERATIONS:
        state["next_action"] = "answer"
        return state

    # 如果还没跑过 run_query，强制继续
    if not has_q and i < MAX_ITERATIONS - 1:
        state["next_action"] = "agent"
        return state

    # 用 LLM 判断是否足够
    llm = get_llm(temperature=0.1)
    messages = list(state.get("messages", []))
    reflect_prompt = HumanMessage(content="以上数据是否足够回答用户问题？只需回复 YES 或 NO。")
    resp = llm.invoke(messages[-8:] + [reflect_prompt])

    if "NO" in resp.content.upper() and i < MAX_ITERATIONS - 1:
        state["next_action"] = "agent"
    else:
        state["next_action"] = "answer"
    return state


def node_answer(state: AgentState) -> AgentState:
    """回答节点: LLM 基于工具调用结果生成最终回答"""
    llm = get_llm(temperature=0.1)
    question = state.get("user_question", "")
    messages = list(state.get("messages", []))

    answer_prompt = HumanMessage(content=f"用户问题: {question}\n\n请基于以上查询结果用中文给出简洁结论。引用具体数据，不编造。")
    resp = llm.invoke(messages[-10:] + [answer_prompt])

    state["messages"] = [AIMessage(content=resp.content)]
    return state


# ─── Build ───────────────────────────────────────────────────

def _route_agent(state: AgentState) -> str:
    return state.get("next_action", "reflect")

def _route_act(state: AgentState) -> str:
    return state.get("next_action", "reflect")

def _route_reflect(state: AgentState) -> str:
    return state.get("next_action", "answer")


def build_graph():
    wf = StateGraph(AgentState)
    wf.add_node("agent", node_agent)
    wf.add_node("act", node_act)
    wf.add_node("reflect", node_reflect)
    wf.add_node("answer", node_answer)

    wf.set_entry_point("agent")
    wf.add_conditional_edges("agent", _route_agent, {"act": "act", "reflect": "reflect"})
    wf.add_edge("act", "reflect")
    wf.add_conditional_edges("reflect", _route_reflect, {"agent": "agent", "answer": "answer"})
    wf.add_edge("answer", END)

    return wf.compile(checkpointer=MemorySaver())


# ─── Public API ──────────────────────────────────────────────

_graph = None
def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


class SQLAgent:
    def __init__(self):
        self.graph = get_graph()

    def query(self, question: str, thread_id: str = "default") -> dict:
        state = {"user_question": question, "iteration": 0, "has_query": False,
                 "next_action": "agent", "messages": [HumanMessage(content=question)]}
        try:
            result = self.graph.invoke(state, config={"configurable": {"thread_id": thread_id}})
            for msg in reversed(result.get("messages", [])):
                if isinstance(msg, AIMessage) and msg.content and not msg.tool_calls:
                    return {"answer": msg.content}
            # fallback: take last message content
            for msg in reversed(result.get("messages", [])):
                if hasattr(msg, "content") and msg.content:
                    return {"answer": str(msg.content)[:2000]}
            return {"answer": "(未生成回答)"}
        except Exception as e:
            return {"answer": f"Agent 异常: {str(e)[:500]}"}

    def query_stream(self, question: str, thread_id: str = "default"):
        state = {"user_question": question, "iteration": 0, "has_query": False,
                 "next_action": "agent", "messages": [HumanMessage(content=question)]}

        thinking = []  # 收集思考过程, 最后放入折叠框
        step = 0
        for chunk in self.graph.stream(state, config={"configurable": {"thread_id": thread_id}},
                                        stream_mode="updates"):
            for node_name, output in chunk.items():
                msgs = output.get("messages", [])
                for m in msgs:
                    if not hasattr(m, "content") or not m.content:
                        continue
                    c = str(m.content)
                    if node_name == "agent":
                        if hasattr(m, "tool_calls") and m.tool_calls:
                            for tc in m.tool_calls:
                                args_str = json.dumps(tc.get("args", {}), ensure_ascii=False)
                                thinking.append(f"🔧 **{tc.get('name', '?')}** `{args_str}`")
                                step += 1
                                yield f"⏳ 步骤{step}: 调用 {tc.get('name', '?')}..."
                    elif node_name == "act":
                        # 工具结果 — 放入思考过程, 不截断
                        short = c[:200] + ("..." if len(c) > 200 else "")
                        thinking.append(f"   ↳ {short}")
                    elif node_name == "answer":
                        # 最终答案
                        thinking_html = "<details open><summary>🔍 思考过程</summary>\n\n" + "\n\n".join(thinking) + "\n\n</details>\n\n"
                        yield thinking_html + c
                        return

        # 如果循环结束但没有 answer 节点输出
        if thinking:
            thinking_html = "<details open><summary>🔍 思考过程</summary>\n\n" + "\n\n".join(thinking) + "\n\n</details>"
            yield thinking_html
        yield "(Agent 未生成最终回答)"


_agent = None
def get_agent() -> SQLAgent:
    global _agent
    if _agent is None:
        _agent = SQLAgent()
    return _agent
