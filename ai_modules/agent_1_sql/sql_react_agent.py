"""
Agent 1: SQL 数据分析 ReAct Agent
真正的 Agent — 自主探查、执行、出错修正、结果聚合
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from langgraph.prebuilt import create_react_agent
from common.llm_client import get_llm
from .tools import SQL_TOOLS

SYSTEM_PROMPT = """你是旅游数据仓库的 SQL 分析专家。你有三个工具可用：

1. **describe_table** — 查表结构。不知道查哪个表时先用这个。
2. **explore_table** — 快速看表有多少行、长什么样。写正式查询前建议先探查。
3. **run_query** — 执行 Hive SQL。

## 工作方式（重要！）

你不是一次性写完 SQL 就结束。你应该：

### 探查阶段
- 不确定用哪个表 → 先调 describe_table
- 不确定数据长什么样 → 先调 explore_table 看示例
- 复杂问题 → 拆分多个小查询，逐个执行

### 执行阶段
- 写 SQL 并调 run_query 执行
- 结果太大(>200行) → 自动加 GROUP BY 或 LIMIT 重查
- 结果为空 → 分析原因，放宽条件重试
- SQL 报错 → 读错误信息，修正语法后重试（最多3次）

### 回答阶段
- 基于查询结果用中文给出简洁结论
- 不要编造数据，没查到就说没查到
- 如果某著名景点/城市不在数据中，说明这是数据仓库的限制

## 数据知识

- 时间范围: 2011-2021年，ads 表仅2021年Q1-Q4
- user_level: 高频(年均>=3次) / 中频(年均>=1) / 低频(<1)
- user_status: 活跃(最后出行<=365天) / 流失(>365天)，基准时间 2022-01-01
- is_hot_rising: 环比增长率>0.3为"是"
- 景点分类: 主题游乐/文化场馆/历史人文古迹/都市地标/都市休闲/乡村生态/自然风光/未分类/其他景点
- travel_partners: Solo / Friend(s) / Family member(s) / Couple / Unrecorded

## Spark SQL 注意事项
- array/map 列用 explode 时必须子查询，不能直接在 GROUP BY 上 explode
  正确: SELECT category, COUNT(*) FROM (SELECT explode(favorite_category) AS category FROM ads.ads_user_portrait WHERE user_level='高频') t GROUP BY category
- 中文字段值用单引号: WHERE city='北京市'
"""


class SQLReactAgent:
    """ReAct-based SQL 数据分析 Agent"""

    def __init__(self):
        self.llm = get_llm(temperature=0.1)
        self._agent = create_react_agent(
            model=self.llm,
            tools=SQL_TOOLS,
            prompt=SYSTEM_PROMPT,
        )

    def query(self, question: str) -> dict:
        """执行用户问题，返回 {'answer': str, 'steps': int, 'trace': str}"""
        result = self._agent.invoke({
            "messages": [{"role": "user", "content": question}]
        })
        # 提取所有消息：思考过程 + 工具调用 + 最终回答
        messages = result.get("messages", [])
        final_msg = ""
        tool_calls = 0
        trace_parts = []
        for msg in messages:
            if not hasattr(msg, "type"):
                continue
            if msg.type == "ai" and hasattr(msg, "content") and msg.content:
                content = msg.content.strip()
                if content:
                    # 如果 AI 消息包含 tool_calls，那是思考+调用决策；纯文本是最终回答
                    has_tool_calls = hasattr(msg, "tool_calls") and msg.tool_calls
                    if has_tool_calls:
                        trace_parts.append(f"**思考:** {content[:300]}")
                    else:
                        # 可能是中间推理或最终回答，取最后一个作为最终回答
                        final_msg = content
            elif msg.type == "tool":
                tool_calls += 1
                tool_name = getattr(msg, "name", "unknown")
                tool_input = str(getattr(msg, "content", ""))[:500]
                trace_parts.append(f"**🔧 {tool_name}:**\n```\n{tool_input}\n```")
        trace = "\n\n".join(trace_parts)
        return {"answer": final_msg, "steps": tool_calls, "trace": trace}


_agent = None


def get_agent() -> SQLReactAgent:
    global _agent
    if _agent is None:
        _agent = SQLReactAgent()
    return _agent


# ─── 测试入口 ──────────────────────────────────────────────────

if __name__ == "__main__":
    agent = get_agent()
    for q in [
        "2021年Q3热度上升最快的5个景点是哪些？",
        "高频用户最偏爱哪些景点类型？",
    ]:
        print(f"\n{'='*60}")
        print(f"Q: {q}")
        r = agent.query(q)
        print(f"Steps: {r['steps']}")
        print(f"A: {r['answer'][:500]}")
