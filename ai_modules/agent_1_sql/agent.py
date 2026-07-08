"""
Agent 1: SQL 数据分析 Agent（真正的 Agent）
手动 StateGraph: plan → act → reflect → answer
具备自主规划、主动追问、结果验证、跨轮次记忆
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from typing import TypedDict, Annotated, Literal
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import interrupt, Command
from langchain_core.messages import AIMessage, HumanMessage
from common.llm_client import get_llm
from .tools import SQL_TOOLS, _TABLE_INFO


# ─── State ───────────────────────────────────────────────────

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    user_question: str
    plan: str
    next_step: str  # "plan" | "act" | "reflect" | "answer" | "ask_user" | "done"


# ─── System Prompt ───────────────────────────────────────────

SYSTEM_PROMPT = """你是旅游数据仓库的数据分析师。你拥有 SQL 查询工具，可以探查数据仓库。

## 工作方式

你不是 SQL 生成器——你是分析师。对待每个问题：

### 1. 理解意图
用户真正想知道什么？有没有模糊的地方？
- "热门景点"是指访问量大、增长快、还是综合？
- "哪个好"需要定义"好"的标准
- 如果不确定，就追问。

### 2. 制定计划
需要查哪些表？分几步？先探查还是直接查询？
- 不确定表结构 → 先用 describe_table
- 不确定数据量 → 先用 explore_table
- 复杂问题 → 拆成多个简单查询

### 3. 执行与验证
- 执行查询后，反思：结果是否完整回答了用户问题？
- 结果为空 → 检查条件是否合理 → 尝试放宽
- SQL 报错 → 读错误信息 → 修正重试
- 数据异常 → 探查原因

### 4. 输出结论
- 用中文给出简洁结论
- 不要编造数据
- 如果某数据不存在，如实告知原因

## 数据知识

- 时间范围: 2011-2021年
- ads 表仅 2021 Q1-Q4
- is_hot_rising: 环比增长率>0.3为"是"
- blog_id 是游记ID，不是用户ID（不存在用户维度）
- 景点分类: 主题游乐/文化场馆/历史人文古迹/都市地标/都市休闲/乡村生态/自然风光/未分类/其他景点
- travel_partners: Solo/Friend(s)/Family member(s)/Couple/Unrecorded

## Spark SQL 注意事项
- array/map 列用 explode() 时必须子查询
- 中文字段值用单引号: WHERE city='北京市'
"""


# ─── Tools ───────────────────────────────────────────────────

def _format_tools_for_llm():
    """将工具列表格式化为 LLM 可理解的描述"""
    desc = []
    for tool in SQL_TOOLS:
        desc.append(f"- **{tool.name}**: {tool.description}")
    desc.append("- **ask_user**: 当问题模糊无法自行判断时，向用户追问。必须提供选项列表。输入格式: {{\"question\": \"...\", \"options\": [\"A) ...\", \"B) ...\"]}}")
    return "\n".join(desc)


def _execute_tool(tool_name: str, tool_input: dict) -> str:
    """执行工具调用，返回结果字符串"""
    # 参数名容错映射 (LLM 可能用不同名字)
    param_aliases = {
        "run_query": {"sql": "sql", "query": "sql", "q": "sql"},
        "describe_table": {"table_name": "table_name", "table": "table_name", "name": "table_name"},
        "explore_table": {"table_name": "table_name", "table": "table_name", "name": "table_name"},
    }
    if tool_name in param_aliases:
        normalized = {}
        for key, val in tool_input.items():
            mapped = param_aliases[tool_name].get(key, key)
            normalized[mapped] = val
        tool_input = normalized

    for tool in SQL_TOOLS:
        if tool.name == tool_name:
            return tool.invoke(tool_input)
    if tool_name == "ask_user":
        question = tool_input.get("question", "")
        options = tool_input.get("options", [])
        opts_text = "\n".join(options)
        response = interrupt(f"{question}\n\n{opts_text}")
        return f"用户回复: {response}"
    return f"未知工具: {tool_name}"


# ─── Nodes ───────────────────────────────────────────────────

def node_plan(state: AgentState) -> AgentState:
    """规划节点：LLM 分析问题，制定查询计划"""
    llm = get_llm(temperature=0.1)
    messages = list(state.get("messages", []))
    question = state.get("user_question", "")

    plan_prompt = f"""用户问题: {question}

请根据问题制定分析计划。你的工具:
{_format_tools_for_llm()}

请以 JSON 格式返回:
{{"analysis": "对问题的理解(1-2句)",
  "plan": "执行计划(分几步,每步做什么)",
  "next_step": "act(直接执行) | ask_user(需要追问) | answer(可直接回答无需查询)",
  "ask_reason": "追问原因(仅next_step=ask_user时填写)",
  "ask_options": ["选项1", "选项2"] (仅next_step=ask_user时填写)
}}"""

    resp = llm.invoke(messages + [HumanMessage(content=plan_prompt)])
    content = resp.content.strip()

    # 解析 JSON
    import json
    try:
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        plan_data = json.loads(content)
    except json.JSONDecodeError:
        plan_data = {"plan": content[:200], "next_step": "act"}

    state["plan"] = plan_data.get("plan", "")
    state["next_step"] = plan_data.get("next_step", "act")

    if state["next_step"] == "ask_user":
        reason = plan_data.get("ask_reason", "")
        options = plan_data.get("ask_options", ["A) 是", "B) 否"])
        question_text = f"🤔 {reason}"
        user_response = interrupt(question_text + "\n\n" + "\n".join(options))
        state["next_step"] = "act"
        state["user_question"] = f"{question}\n(用户补充: {user_response})"

    return state


def node_act(state: AgentState) -> AgentState:
    """执行节点：LLM 选择工具并执行"""
    llm = get_llm(temperature=0.1)
    messages = list(state.get("messages", []))
    question = state.get("user_question", "")
    plan = state.get("plan", "")

    act_prompt = f"""用户问题: {question}
当前计划: {plan}

请选择下一步行动。你的工具:
{_format_tools_for_llm()}

请以 JSON 格式返回:
{{"reasoning": "为什么选择这个工具(1句)",
  "tool": "工具名",
  "tool_input": {{"参数": "值"}},
  "done": false
}}

如果你认为已经收集了足够的数据来回答问题，返回:
{{"reasoning": "已完成",
  "done": true
}}"""

    resp = llm.invoke(messages + [HumanMessage(content=act_prompt)])
    content = resp.content.strip()

    import json
    try:
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        action = json.loads(content)
    except json.JSONDecodeError:
        state["next_step"] = "reflect"
        return state

    if action.get("done"):
        state["next_step"] = "reflect"
        return state

    tool_name = action.get("tool", "describe_table")
    tool_input = action.get("tool_input", {})
    result = _execute_tool(tool_name, tool_input)

    # 将工具调用和结果加入消息（用 HumanMessage 避免 DashScope tool_call 约束）
    state["messages"] = list(state.get("messages", [])) + [
        HumanMessage(content=f"[工具调用] {tool_name}({json.dumps(tool_input, ensure_ascii=False)})\n[返回结果] {result}")
    ]
    state["next_step"] = "reflect"
    return state


def node_reflect(state: AgentState) -> AgentState:
    """反思节点：LLM 评估当前结果是否足够回答用户问题"""
    llm = get_llm(temperature=0.1)
    messages = list(state.get("messages", []))
    question = state.get("user_question", "")

    reflect_prompt = f"""用户原问题: {question}

请评估当前的查询结果是否完整回答了用户问题。返回 JSON:
{{"status": "COMPLETE(已完整回答) | PARTIAL(还需补充) | SUSPICIOUS(数据异常需探查)",
  "reason": "评估理由(1句)",
  "next_action": "answer(输出结论) | plan(回到规划补充查询) | act(继续执行探查)"
}}"""

    resp = llm.invoke(messages + [HumanMessage(content=reflect_prompt)])
    content = resp.content.strip()

    import json
    try:
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        reflection = json.loads(content)
    except json.JSONDecodeError:
        reflection = {"status": "COMPLETE", "next_action": "answer"}

    status = reflection.get("status", "COMPLETE")
    next_action = reflection.get("next_action", "answer")

    if status == "COMPLETE" or next_action == "answer":
        state["next_step"] = "answer"
    elif status == "SUSPICIOUS":
        # 数据异常 → 重新 act 探查
        state["next_step"] = "act"
        state["messages"] = list(state.get("messages", [])) + [
            HumanMessage(content=f"数据异常: {reflection.get('reason', '')}。请探查原因。")
        ]
    else:
        # PARTIAL → 回到 plan 补充计划
        state["next_step"] = "plan"
        state["user_question"] = f"{question}\n(补充: {reflection.get('reason', '')})"

    return state


def node_answer(state: AgentState) -> AgentState:
    """回答节点：LLM 基于查询结果生成最终回答"""
    llm = get_llm(temperature=0.1)
    messages = list(state.get("messages", []))
    question = state.get("user_question", "")

    answer_prompt = f"""用户问题: {question}

请基于以上查询结果，用中文给出简洁结论。要求:
1. 直接回答问题
2. 引用具体数据
3. 如果数据不完整，说明原因
4. 不要编造数据"""

    resp = llm.invoke(messages + [HumanMessage(content=answer_prompt)])
    state["messages"] = list(state.get("messages", [])) + [AIMessage(content=resp.content)]
    state["next_step"] = "done"
    return state


# ─── Build Graph ─────────────────────────────────────────────

def _route_after_plan(state: AgentState) -> str:
    nxt = state.get("next_step", "act")
    return nxt if nxt in ("act", "answer") else "act"

def _route_after_reflect(state: AgentState) -> str:
    nxt = state.get("next_step", "answer")
    return nxt if nxt in ("answer", "plan", "act") else "answer"


def build_graph():
    workflow = StateGraph(AgentState)

    workflow.add_node("plan", node_plan)
    workflow.add_node("act", node_act)
    workflow.add_node("reflect", node_reflect)
    workflow.add_node("answer", node_answer)

    workflow.set_entry_point("plan")

    workflow.add_conditional_edges("plan", _route_after_plan, {
        "act": "act",
        "answer": "answer",
        "ask_user": "plan",  # ask_user handled internally → return to plan
    })

    workflow.add_edge("act", "reflect")

    workflow.add_conditional_edges("reflect", _route_after_reflect, {
        "answer": "answer",
        "plan": "plan",
        "act": "act",
    })

    workflow.add_edge("answer", END)

    return workflow.compile(checkpointer=MemorySaver())


# ─── Public API ──────────────────────────────────────────────

_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


class SQLAgent:
    """真正的 SQL 数据分析 Agent"""

    def __init__(self):
        self.graph = get_graph()

    def query(self, question: str, thread_id: str = "default") -> dict:
        """执行用户问题，返回 {'answer': str, 'messages': list}"""
        state = {"user_question": question, "plan": "", "next_step": "plan",
                 "messages": [HumanMessage(content=question)]}
        try:
            result = self.graph.invoke(
                state,
                config={"configurable": {"thread_id": thread_id}}
            )
            messages = result.get("messages", [])
            final_answer = ""
            for msg in reversed(messages):
                if isinstance(msg, AIMessage) and msg.content:
                    final_answer = msg.content
                    break
            return {"answer": final_answer or "(未生成回答)", "messages": messages}
        except Exception as e:
            return {"answer": f"Agent 执行异常: {str(e)[:500]}", "messages": []}

    def query_stream(self, question: str, thread_id: str = "default"):
        """流式执行：逐步 yield 状态消息"""
        state = {"user_question": question, "plan": "", "next_step": "plan",
                 "messages": [HumanMessage(content=question)]}

        for chunk in self.graph.stream(
            state,
            config={"configurable": {"thread_id": thread_id}},
            stream_mode="updates"
        ):
            for node_name, node_output in chunk.items():
                if node_name == "plan":
                    yield f"📋 规划: {node_output.get('plan', '')[:200]}"
                elif node_name == "act":
                    msgs = node_output.get("messages", [])
                    for m in msgs:
                        if hasattr(m, "content"):
                            yield f"🔧 执行: {str(m.content)[:500]}"
                elif node_name == "reflect":
                    nxt = node_output.get("next_step", "")
                    yield f"🔍 反思: → {nxt}"
                elif node_name == "answer":
                    msgs = node_output.get("messages", [])
                    for m in msgs:
                        if hasattr(m, "content"):
                            yield f"📊 {m.content}"


_agent = None


def get_agent() -> SQLAgent:
    global _agent
    if _agent is None:
        _agent = SQLAgent()
    return _agent
