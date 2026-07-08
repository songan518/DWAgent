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
from agent_3_quality.tools import run_quality_check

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

    # ─── 复杂度关键词 ──────────────────────────────────────
    COMPLEX_KW = ['对比', '比较', '哪个更', '哪个城市更', '分别', '排名', '同时',
                   '差异', '区别']
    MEDIUM_KW = ['平均', '总', '占比', '最多', '最少', '各', '每', '汇总', '前',
                  'TOP', 'top']

    # ─── 层次推断关键词 ─────────────────────────────────────
    LAYER_KW = {
        'ads': ['用户画像', 'user_level', 'user_status', '高频', '中频', '低频',
                 '活跃', '流失', 'top50', 'top10', '城市排名'],
        'dwd': ['景点', 'poi', 'category', '分类', '文化场馆', '自然风光', 'label',
                 '原始明细', '清洗', '出行明细'],
        'dws': ['热度', 'rising', '季度', '环比', '增长率', '汇总', '宽表', '月度'],
        'ods': ['原始', 'ods', '源数据', '未处理'],
    }

    def __init__(self):
        self.llm = get_llm(temperature=0.1)
        self._agent = create_react_agent(
            model=self.llm,
            tools=SQL_TOOLS,
            prompt=SYSTEM_PROMPT,
        )

    @classmethod
    def _classify(cls, question: str) -> str:
        """判定问题复杂度: simple / medium / complex"""
        if any(w in question for w in cls.COMPLEX_KW):
            return 'complex'
        if any(w in question for w in cls.MEDIUM_KW):
            return 'medium'
        return 'simple'

    @classmethod
    def _infer_layer(cls, question: str) -> str:
        """从问题关键词推断涉及的数据层"""
        scores = {}
        for layer, keywords in cls.LAYER_KW.items():
            scores[layer] = sum(1 for kw in keywords if kw in question)
        best = max(scores, key=scores.get)
        return best if scores[best] > 0 else 'all'

    def query(self, question: str) -> dict:
        """执行用户问题，返回 {'answer': str, 'steps': int, 'trace': str,
                              'classification': str, 'quality': str}"""
        # 1. 分类 + 推断层
        complexity = self._classify(question)
        target_layer = self._infer_layer(question)

        # 2. 前置质量检查
        quality_note = ""
        qr = "N/A"
        try:
            qr = run_quality_check(target_layer)
            if qr.startswith("FAIL"):
                return {
                    "answer": f"⚠️ 目标表({target_layer}层)数据质量异常，已中止查询。\n\n{qr}",
                    "steps": 0, "trace": "", "classification": complexity, "quality": qr
                }
            if qr.startswith("WARN"):
                quality_note = f"\n\n> ⚠️ 数据质量警告: {qr[:200]}"
        except Exception as e:
            quality_note = f"\n\n> ⚠️ 质量检查无法执行: {str(e)[:100]}"

        # 3. 根据复杂度构造用户消息
        if complexity == 'complex':
            prefix = "这是一个复杂问题（涉及对比/多步骤）。请拆解为多个独立 SQL 分别执行，最后汇总对比得出结论。\n\n"
        elif complexity == 'medium':
            prefix = "这是一个中等复杂度问题。建议先探查相关表结构，再生成 SQL。\n\n"
        else:
            prefix = ""

        user_msg = prefix + question

        # 4. 执行 ReAct
        result = self._agent.invoke({
            "messages": [{"role": "user", "content": user_msg}]
        })
        # 提取所有消息：思考过程 + 工具调用 + 最终回答
        messages = result.get("messages", [])
        final_msg = ""
        tool_calls = 0
        trace_parts = [f"**📋 分类:** {complexity} | **目标层:** {target_layer}"]
        for msg in messages:
            if not hasattr(msg, "type"):
                continue
            if msg.type == "ai" and hasattr(msg, "content") and msg.content:
                content = msg.content.strip()
                if content:
                    has_tool_calls = hasattr(msg, "tool_calls") and msg.tool_calls
                    if has_tool_calls:
                        trace_parts.append(f"**思考:** {content[:300]}")
                    else:
                        final_msg = content
            elif msg.type == "tool":
                tool_calls += 1
                tool_name = getattr(msg, "name", "unknown")
                tool_output = str(getattr(msg, "content", ""))[:800]
                trace_parts.append(f"**🔧 {tool_name}:**\n```\n{tool_output}\n```")
        trace = "\n\n".join(trace_parts)

        # 5. 拼装最终答案
        answer = (final_msg or "") + quality_note
        return {"answer": answer, "steps": tool_calls, "trace": trace,
                "classification": complexity, "quality": qr}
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

    def query_stream(self, question: str):
        """流式执行：逐步 yield 状态消息，用于 Gradio generator"""
        # 1. 分类 + 推断层
        complexity = self._classify(question)
        target_layer = self._infer_layer(question)
        yield f"📋 正在分析问题... (复杂度: **{complexity}**, 目标层: **{target_layer}**)"

        # 2. 质量检查
        try:
            qr = run_quality_check(target_layer)
            if qr.startswith("FAIL"):
                yield f"🔍 数据质量检查({target_layer}): **FAIL** — 已中止"
                yield f"⚠️ {qr}"
                return
            elif qr.startswith("WARN"):
                yield f"🔍 数据质量检查({target_layer}): **WARN** — 继续但标注"
            else:
                yield f"🔍 数据质量检查({target_layer}): PASS"
        except Exception as e:
            yield f"🔍 数据质量检查({target_layer}): 跳过 ({str(e)[:80]})"

        # 3. 构造消息
        if complexity == 'complex':
            prefix = "这是一个复杂问题（涉及对比/多步骤）。请拆解为多个独立 SQL 分别执行，最后汇总对比得出结论。\n\n"
        elif complexity == 'medium':
            prefix = "这是一个中等复杂度问题。建议先探查相关表结构，再生成 SQL。\n\n"
        else:
            prefix = ""
        user_msg = prefix + question

        # 4. 流式执行 ReAct
        yield "🧠 Agent 正在思考..."
        final_msg = ""
        tool_count = 0
        try:
            for chunk in self._agent.stream(
                {"messages": [{"role": "user", "content": user_msg}]},
                stream_mode="updates"
            ):
                for node_name, node_output in chunk.items():
                    if "messages" in node_output:
                        for msg in node_output["messages"]:
                            if hasattr(msg, "type") and msg.type == "tool":
                                tool_count += 1
                                tool_name = getattr(msg, "name", "unknown")
                                tool_out = str(getattr(msg, "content", ""))[:500]
                                yield f"🔧 **{tool_name}** ({tool_count}):\n```\n{tool_out}\n```"
                            elif hasattr(msg, "type") and msg.type == "ai":
                                if hasattr(msg, "content") and msg.content:
                                    content = msg.content.strip()
                                    has_tc = hasattr(msg, "tool_calls") and msg.tool_calls
                                    if not has_tc and content:
                                        final_msg = content
        except Exception as e:
            yield f"❌ Agent 执行异常: {str(e)[:300]}"
            return

        # 5. 输出结论
        yield "📊 正在生成结论..."
        if qr.startswith("WARN"):
            final_msg += f"\n\n> ⚠️ 数据质量警告: {qr[:200]}"
        yield final_msg or "(Agent 未返回结论)"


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
