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
from .tools import AGENT_TOOLS

MAX_ITERATIONS = 4


# ─── State ───────────────────────────────────────────────────

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    user_question: str
    iteration: int
    has_data: bool       # 是否已获取过数据(含搜索/查询)
    next_action: str


# ─── System Prompt ───────────────────────────────────────────

SYSTEM_PROMPT = """你是旅游数据仓库的智能助手，拥有数据查询和行程规划两类工具。

## 工具分组

【数据查询】describe_table / explore_table / run_query
- 用户问"统计""分析""查询数据""有多少"时使用
- 流程: 探查表结构 → 写 SQL → 执行 → 输出结论

【行程规划】search_pois / generate_itinerary
- search_pois: 搜索景点池,用于比较城市或查看景点。一次只查一个城市。
- generate_itinerary: 生成完整行程表格。**仅在用户指定了具体城市和天数时调用**。
  **禁止**对多个城市分别调用 generate_itinerary(会导致超长等待)。
- 如果用户问"推荐几个城市",只用 search_pois 查各城市景点数/类型,用 run_query 对比热度数据。

## 规则
- 先判断用户意图属于哪一类,再选择对应工具
- 数据查询问题不要调用行程工具,行程问题不要调用数据工具
- **关键**: generate_itinerary 是一个重型工具(30-60秒),只在用户明确要某个城市的完整行程时才调用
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
    llm_with_tools = llm.bind_tools(AGENT_TOOLS)

    messages = [SystemMessage(content=SYSTEM_PROMPT)] + list(state.get("messages", []))
    resp = llm_with_tools.invoke(messages)

    state["messages"] = [resp]

    state["iteration"] = state.get("iteration", 0) + 1
    # 检查是否有 tool_calls
    if hasattr(resp, "tool_calls") and resp.tool_calls:
        state["next_action"] = "act"
    elif state.get("has_data"):
        # 已有数据但没有新工具调用 → 该回答了
        state["next_action"] = "answer"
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
        for tool in AGENT_TOOLS:
            if tool.name == tool_name:
                try:
                    result = tool.invoke(tool_args)
                except Exception as e:
                    result = f"工具执行错误: {str(e)[:300]}"
                results.append(ToolMessage(content=str(result), tool_call_id=tool_id, name=tool_name))
                if tool_name in ("run_query", "search_pois", "generate_itinerary", "explore_table"):
                    state["has_data"] = True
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

    # 如果还没获取过数据，强制继续
    if not state.get("has_data") and i < MAX_ITERATIONS - 1:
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
        state = {"user_question": question, "iteration": 0, "has_data": False,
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
        state = {"user_question": question, "iteration": 0, "has_data": False,
                 "next_action": "agent", "messages": [HumanMessage(content=question)]}

        yield "⏳ 正在分析问题（约需 2 分钟）..."

        final_answer = ""
        for chunk in self.graph.stream(state, config={"configurable": {"thread_id": thread_id}},
                                        stream_mode="updates"):
            for node_name, output in chunk.items():
                if node_name == "answer":
                    msgs = output.get("messages", [])
                    for m in msgs:
                        if hasattr(m, "content") and m.content:
                            final_answer = str(m.content)

        yield final_answer or "(Agent 未生成最终回答)"


_agent = None
def get_agent() -> SQLAgent:
    global _agent
    if _agent is None:
        _agent = SQLAgent()
    return _agent
