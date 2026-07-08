"""
Agent 1: SQL 数据分析 Agent
LangGraph: plan(LLM决策+执行) → reflect(LLM评估) → answer or plan
plan 是唯一决策点，输出结构化指令，act 已消除
"""
from pathlib import Path
import sys, json
sys.path.insert(0, str(Path(__file__).parent.parent))

from typing import TypedDict, Annotated
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import interrupt
from langchain_core.messages import AIMessage, HumanMessage
from common.llm_client import get_llm
from .tools import SQL_TOOLS

MAX_ITERATIONS = 8


# ─── State ───────────────────────────────────────────────────

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    user_question: str
    iteration: int
    called_keys: list      # 已调用的工具去重键
    next_action: str       # "reflect" | "answer" | "plan"


# ─── System Prompt ───────────────────────────────────────────

SYSTEM_PROMPT = """你是旅游数据仓库的 SQL 查询系统，不是聊天机器人。

用户要求查询数据时，你必须使用工具从数据仓库中获取真实数据。不要凭空回答，不要说"我没有数据"。
你的工具连接着真实的 Hive 数据仓库，里面有 2011-2021 年的旅游数据。

每次行动，返回 JSON:

选择工具时:
{"tool": "工具名", "params": {"参数": "值"}, "reason": "为什么选这个工具"}

只在已经执行了查询并获得数据后，才可以返回:
{"done": true, "reason": "已获得足够数据回答"}

需要追问用户时:
{"ask_user": true, "question": "追问内容", "options": ["A) 选项1", "B) 选项2"]}

规则:
- describe_table 只用来了解表结构，了解后必须用 run_query 获取实际数据
- 必须至少执行一次 run_query 才能说 done
- 不要重复完全相同的工具调用（同一表 describe 一次够了）
- SQL 报错 → 分析原因，修正重试
- 结果为空 → 检查条件，尝试放宽

数据知识:
- 时间: 2011-2021, ads 表仅 2021 Q1-Q4
- is_hot_rising: 环比>0.3为"是"
- blog_id 是游记ID非用户ID, 没有 user_level/user_status
- explode() 必须子查询, 中文字段用单引号
"""

TOOL_LIST = """可用表:
  ads.ads_user_portrait(游记画像), ads.ads_top50_attractions_last_year(景点Top50),
  ads.ads_city_top10_last_year(城市Top10), dwd.dwd_poi_info(景点明细),
  dwd.dwd_user_travel_sequence_info(出行明细), dws.dws_user_travel_month(用户月度),
  dws.dws_attraction_travel_quarter(景点季度热度), dws.dws_city_travel_quarter(城市季度热度)

可用工具:
- describe_table(table_name): 查表结构(含字段列表)
- explore_table(table_name): 看行数+前3行示例
- run_query(sql): 执行 Hive SQL, 返回 CSV 结果"""

PARAM_ALIASES = {
    "run_query":       {"sql": "sql", "query": "sql", "q": "sql"},
    "describe_table":  {"table_name": "table_name", "table": "table_name", "name": "table_name"},
    "explore_table":   {"table_name": "table_name", "table": "table_name", "name": "table_name"},
}


def _exec_tool(name: str, params: dict) -> str:
    """执行工具，参数名容错"""
    aliases = PARAM_ALIASES.get(name, {})
    norm = {aliases.get(k, k): v for k, v in params.items()}
    for t in SQL_TOOLS:
        if t.name == name:
            return t.invoke(norm)
    if name == "ask_user":
        q = params.get("question", "")
        opts = params.get("options", ["是", "否"])
        resp = interrupt(f"🤔 {q}\n\n" + "\n".join(opts))
        return f"用户回复: {resp}"
    return f"未知工具: {name}"


def _tool_key(name: str, params: dict) -> str:
    return f"{name}:{json.dumps(params, sort_keys=True, ensure_ascii=False)}"


# ─── Nodes ───────────────────────────────────────────────────

def node_plan(state: AgentState) -> AgentState:
    """plan 节点: LLM 分析上下文 → 输出结构化决策 → 执行工具 → 记录结果"""
    llm = get_llm(temperature=0.1)
    question = state.get("user_question", "")
    i = state.get("iteration", 0)

    # 最近的执行历史
    recent = "\n".join(
        str(m.content)[:500] for m in state.get("messages", [])[-6:]
        if hasattr(m, "content")
    ) or "(无)"

    called = state.get("called_keys", [])
    called_str = "\n".join(f"  #{j+1}: {c}" for j, c in enumerate(called[-8:])) or "  (无)"

    prompt = f"""用户问题: {question}
步骤 {i+1}/{MAX_ITERATIONS}

{TOOL_LIST}

已调用的工具(不要重复):
{called_str}

最近的执行历史:
{recent}

请决定下一步。返回 JSON。"""

    resp = llm.invoke([HumanMessage(content=prompt)])
    raw = resp.content.strip()

    # 解析 JSON
    try:
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        decision = json.loads(raw)
    except json.JSONDecodeError:
        # JSON 解析失败 → 把原始输出当作文本，重试 plan
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"[解析失败] LLM 输出非 JSON: {raw[:300]}")
        ]
        state["iteration"] = i + 1
        state["next_action"] = "plan"
        return state

    # ── ask_user ──
    if decision.get("ask_user"):
        q = decision.get("question", "")
        opts = decision.get("options", ["是", "否"])
        reply = interrupt(f"🤔 {q}\n\n" + "\n".join(opts))
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"[追问] {q}\n[回复] {reply}")
        ]
        state["iteration"] = i + 1
        state["next_action"] = "plan"
        return state

    # ── done ──
    if decision.get("done"):
        # 必须至少执行过 1 次 run_query 才能说 done
        has_query = any("run_query" in c for c in called)
        if not has_query:
            state["messages"] = list(state.get("messages", [])) + [
                HumanMessage(content="[强制] 必须先查询数据仓库才能回答。请选择工具开始查询。")
            ]
            state["iteration"] = i + 1
            state["next_action"] = "plan"
        else:
            state["next_action"] = "answer"
        return state

    # ── tool ──
    # 兼容多种 LLM 输出格式:
    #   {"tool": "xxx", "params": {...}}        ← 期望格式
    #   {"action": "xxx", "table_name": "yyy"}   ← qwen-max 变体
    #   {"action": "describe_table"}              ← qwen3.7-max 变体(无参数!)
    tool = decision.get("tool") or decision.get("action", "")
    params = decision.get("params") or {}
    # 从 decision 顶层提取已知参数名
    KNOWN_PARAMS = {"table_name", "sql", "query", "table", "name", "column"}
    for k in KNOWN_PARAMS:
        if k in decision and decision[k] is not None:
            params[k] = decision[k]
    reason = decision.get("reason", "")

    if not tool:
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"[格式错误] 请返回有效的 JSON 工具调用。你的输出: {json.dumps(decision, ensure_ascii=False)[:200]}")
        ]
        state["iteration"] = i + 1
        state["next_action"] = "plan"
        return state

    # 参数缺失 → 提示补充
    if not params and tool in ("describe_table", "explore_table", "run_query"):
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"[参数缺失] 调用 {tool} 需要参数。describe_table/explore_table 需要 table_name，run_query 需要 sql。请补充参数后重试。")
        ]
        state["iteration"] = i + 1
        state["next_action"] = "plan"
        return state

    # 去重
    key = _tool_key(tool, params)
    if key in called:
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"[去重] 跳过重复: {tool}({json.dumps(params, ensure_ascii=False)})")
        ]
        state["iteration"] = i + 1
        state["next_action"] = "plan"
        return state

    # describe_table 同一表只能调一次，之后必须用 run_query
    if tool in ("describe_table", "explore_table"):
        already_described = any(f"{tool}:" in c for c in called)
        if already_described:
            state["messages"] = list(state.get("messages", [])) + [
                HumanMessage(content=f"[限制] 已查过表结构，请直接用 run_query 写 SQL 查询数据。不要重复调用 {tool}。")
            ]
            state["iteration"] = i + 1
            state["next_action"] = "plan"
            return state

    # 执行
    result = _exec_tool(tool, params)
    called.append(key)
    state["called_keys"] = called
    state["iteration"] = i + 1

    msg = (
        f"🔧 {tool}({json.dumps(params, ensure_ascii=False)})\n"
        f"   原因: {reason}\n"
        f"   结果: {str(result)[:600]}"
    )
    state["messages"] = list(state.get("messages", [])) + [HumanMessage(content=msg)]
    state["next_action"] = "reflect"
    return state


def node_reflect(state: AgentState) -> AgentState:
    """reflect 节点: LLM 评估是否足够回答问题"""
    if state.get("iteration", 0) >= MAX_ITERATIONS:
        state["next_action"] = "answer"
        return state

    llm = get_llm(temperature=0.1)
    question = state.get("user_question", "")

    recent = "\n".join(
        str(m.content)[:400] for m in state.get("messages", [])[-4:]
        if hasattr(m, "content")
    )

    prompt = f"""用户问题: {question}

最近的执行结果:
{recent}

当前数据是否足够完整回答用户问题？返回 JSON:
{{"status": "COMPLETE 或 CONTINUE", "reason": "1句话说明"}}"""

    resp = llm.invoke([HumanMessage(content=prompt)])
    raw = resp.content.strip()

    try:
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        r = json.loads(raw)
    except json.JSONDecodeError:
        r = {"status": "CONTINUE"}  # 解析失败时保守重试，不提前结束

    if r.get("status") == "CONTINUE":
        state["next_action"] = "plan"
    else:
        state["next_action"] = "answer"
    return state


def node_answer(state: AgentState) -> AgentState:
    """answer 节点: LLM 汇总所有结果，输出最终回答"""
    llm = get_llm(temperature=0.1)
    question = state.get("user_question", "")

    data = "\n".join(
        str(m.content)[:600] for m in state.get("messages", [])
        if hasattr(m, "content") and "🔧" in str(m.content)
    )[-3000:]

    prompt = f"""用户问题: {question}

查询结果:
{data}

请用中文给出简洁结论。引用具体数据，不编造。"""

    resp = llm.invoke([HumanMessage(content=prompt)])
    state["messages"] = list(state.get("messages", [])) + [AIMessage(content=resp.content)]
    return state


# ─── Graph ───────────────────────────────────────────────────

def _after_plan(state: AgentState) -> str:
    return state.get("next_action", "reflect")

def _after_reflect(state: AgentState) -> str:
    return state.get("next_action", "answer")


def build_graph():
    wf = StateGraph(AgentState)
    wf.add_node("plan", node_plan)
    wf.add_node("reflect", node_reflect)
    wf.add_node("answer", node_answer)

    wf.set_entry_point("plan")

    wf.add_conditional_edges("plan", _after_plan, {
        "reflect": "reflect",
        "answer": "answer",
        "plan": "plan",
    })

    wf.add_conditional_edges("reflect", _after_reflect, {
        "plan": "plan",
        "answer": "answer",
    })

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

    def _init_state(self, question: str) -> dict:
        return {"user_question": question, "iteration": 0, "called_keys": [],
                "next_action": "plan", "messages": [HumanMessage(content=question)]}

    def query(self, question: str, thread_id: str = "default") -> dict:
        try:
            result = self.graph.invoke(
                self._init_state(question),
                config={"configurable": {"thread_id": thread_id}}
            )
            for msg in reversed(result.get("messages", [])):
                if isinstance(msg, AIMessage) and msg.content:
                    return {"answer": msg.content}
            return {"answer": "(未生成回答)"}
        except Exception as e:
            return {"answer": f"Agent 异常: {str(e)[:500]}"}

    def query_stream(self, question: str, thread_id: str = "default"):
        for chunk in self.graph.stream(
            self._init_state(question),
            config={"configurable": {"thread_id": thread_id}},
            stream_mode="updates"
        ):
            for node_name, output in chunk.items():
                if node_name in ("plan", "reflect"):
                    msgs = output.get("messages", [])
                    for m in msgs:
                        if hasattr(m, "content"):
                            yield str(m.content)[:600]
                elif node_name == "answer":
                    msgs = output.get("messages", [])
                    for m in msgs:
                        if hasattr(m, "content"):
                            yield f"📊 {m.content}"


_agent = None

def get_agent() -> SQLAgent:
    global _agent
    if _agent is None:
        _agent = SQLAgent()
    return _agent
