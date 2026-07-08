# Step 4: 架构定稿 — True Agent + Workflow + Tool

## 最终定位

| 模块 | 定位 | 谁决定下一步？ | LLM 角色 | 循环方式 |
|------|------|-------------|---------|---------|
| **Agent 1** AI查数 | **Agent** | LLM 自主决定 | 全流程主导 | ReAct 自由循环 |
| **Agent 2** 路线推荐 | **Workflow** | 代码固定流程 | 仅在生成节点内写作 | 固定 DAG + 规则校验 |
| **质量监控** | **Tool** | 调用方决定 | 不参与 | 无循环 |

---

## Agent 1: 真正的 SQL 数据分析 Agent

### 从 Tool-augmented LLM 到 Agent 的转变

**删除的东西**（代码替 LLM 做的决定,全部去掉）:
- `_classify()` — 关键词匹配复杂度
- `_infer_layer()` — 关键词匹配目标层
- `"这是一个复杂问题,请拆解"` — 前缀提示
- 固定流程: classify → quality check → invoke

**新增的能力**:

1. **自主任务规划**
   - LLM 收到问题后自己判断: 需要几步?每步做什么?
   - 不再靠前缀提示指导,而是靠 system prompt 塑造思维方式

2. **主动追问 (ask_user 工具)**
   - 当问题模糊("热门景点""值得关注")→ 追问澄清
   - 追问必须给选项,不能开放式("你是指 A/B/C?")
   - 最多追问 2 次,之后自行决策

3. **结果自验证 (verify_result 工具)**
   - 拿到查询结果后自己反问:"这回答了用户问题吗?需要进一步细化吗?"
   - 如果结果不符合预期 → 调整 SQL 重查
   - 如果发现数据异常 → 调用质量工具探查

4. **异常溯源**
   - 发现空结果/异常值 → 不是放弃,是探查
   - 调用 explore_table / describe_table 了解数据分布
   - 基于探查结果决定下一步: 放宽条件/换维度/告知用户

5. **跨轮次记忆**
   - 使用 LangGraph MemorySaver,每轮对话带历史
   - 用户追问时可以引用上一轮结果("你刚才查到的 TOP5 里...")

### System Prompt 核心变化

从:
```
你是 SQL 专家。规则: 1. 探查 2. 执行 3. 回答。
```

变为:
```
你是旅游数据仓库的数据分析师。你拥有工具可以查询数据仓库。

对待每个问题,你应该像一位分析师一样思考:
1. 先理解问题 — 用户真正想知道什么?有没有模糊的地方?
2. 制定计划 — 需要查哪些表?分几步?
3. 验证结果 — 查到的东西是否符合预期?是否完整回答了问题?
4. 如果不确定,追问用户。如果数据有异常,追查原因。

你不是 SQL 生成器,你是分析师。
```

### 工具

| 工具 | 功能 | 变化 |
|------|------|------|
| `describe_table` | 查表结构 | 保留 |
| `explore_table` | 探查行数+示例 | 保留 |
| `run_query` | 执行 SQL | 保留 |
| **`ask_user`** | 追问用户 | **新增** — 提供选项式追问 |
| **`verify_result`** | 结果自验证 | **新增** — LLM 自我审查 |
| `check_null_rate` 等 | 质量检查 | 从 agent_3_quality.tools 引入 |

### 执行流程（LLM 自主决定,不是代码固定）

```
用户问题
  → LLM 理解意图
  → 模糊? → ask_user → 等待回复
  → 清晰? → 制定查询计划
  → 是否需要先探查数据?
  → 执行 SQL
  → verify_result: 回答完整吗?
  → 不完整 → 调整重查
  → 数据异常 → explore_table 探查
  → 最终输出 + 解释分析过程
```

### 验收标准

1. 问"热门景点" → Agent 追问"你是指访问量大还是增长快?"
2. 问"北京和上海哪个文化场馆更多" → Agent 分两步查,自己对比,输出结论
3. 查询返回空 → Agent 探查原因,告知用户"该条件下无数据,建议..."
4. 同一轮对话中追问 → Agent 记住上一轮结果,基于上下文回答
5. SQL 报错 → Agent 读错误信息,自行修正重试

### ask_user 实现细节

`ask_user` 是一个特殊工具——它不执行计算,而是向用户发送消息并等待回复。

```
ask_user(question: str, options: list[str]) → str
  question: 追问内容("你关心的'热门'是指?")
  options: 选项列表(["A) 访问量最大", "B) 增长率最快", "C) 综合"])
  → 返回用户选择的答案
```

**实现方式**: 使用 LangGraph `interrupt` 机制。当 Agent 调用 ask_user 时,graph 在工具调用前挂起(hit interrupt),`chat_handler` 捕获中断信号,向用户展示追问内容并等待回复。用户回复后,`graph.invoke(Command(resume=user_answer))` 恢复执行。这要求 `chat_handler` 改为 generator,在 interrupt 时 yield 追问,等待下一轮用户输入。

**关键**: 这需要 Gradio 的 `gr.State` 保存 graph 状态(`thread_id`),因为用户回复时 graph 还在内存中等待恢复。不能在每轮对话之间重新创建 agent——agent 实例需要会话级生命周期。

### verify_result 实现细节

`verify_result` 不是给 LLM 调用的工具,而是 Agent 内部的一个**反思节点**——每次 `run_query` 返回后,Agent 自动进入反思：

```
verify_result(query_result, user_question, plan)
  → 评估: 当前结果是否完整回答了用户问题?
  → 返回: "COMPLETE" | "PARTIAL: {缺失什么}" | "SUSPICIOUS: {数据异常描述}"
```

**实现方式**: 不使用 LangGraph 的 `create_react_agent` 预制件,改为手动构建 StateGraph：

```
nodes:
  plan    → LLM 制定查询计划
  act     → 执行工具(run_query/explore_table/ask_user)
  reflect → LLM 反思: 结果够吗?需要补充吗?
  answer  → 生成最终回答

edges:
  plan → act → reflect
  reflect → COMPLETE → answer → END
  reflect → PARTIAL → plan (回到规划,补充查询)
  reflect → SUSPICIOUS → act (调用 explore_table 探查)
```

这个手动 Graph 是 Agent 1 重构的核心工作量。`create_react_agent` 预制件不够灵活,无法嵌入"反思后决定是否回到上一步"这种条件路由。

---

## Agent 2: 路线推荐 Workflow

### 定位

**Workflow + 嵌入式 LLM**。流程由代码固定,LLM 只在行程生成节点内工作。

### 架构

```
用户参数
  → search_pois (SQL,固定逻辑)
  → 质量前置检查 (dws 层,FAIL→降级)
  → LLM 生成行程 (4 列表格)
  → verify_itinerary (规则校验,非 LLM)
      ├── PASS → 输出
      └── FAIL → 返回 LLM 修正 (≤3 次)
```

### 不做 Agent 的原因

- 输入参数固定(城市/天数/类型/同伴),不存在模糊需要追问
- 决策点只有"校验是否通过",规则可精确表达
- LLM 的角色是写作行程文案,不是决策流程
- Workflow 更可控、更快、更适合生产环境

### 保留的现有实现

- `itinerary_react_agent.py` — 重命名为 `itinerary_workflow.py`
- `tools.py` — search_pois / calc_distance / verify_itinerary
- `itinerary_chain.py` — 旧版保留

### 验收标准

1. 距离校验触发 → 修正或提示(1 天边界)
2. 数据引用校验触发 → LLM 重写推荐理由
3. 质量检查 FAIL → 降级推荐,标注提示

---

## 质量监控: Tool

### 定位

纯工具,被 Agent 1 和 Workflow 2 调用。无自主决策,无 UI 入口。

### 对外接口

```python
from agent_3_quality.tools import run_quality_check

result = run_quality_check("ads")  # → "PASS" / "WARN: ..." / "FAIL: ..."
```

### 调用方

| 调用方 | 时机 | 处理 |
|--------|------|------|
| Agent 1 | SQL 执行前 | FAIL→告知用户; WARN→标注 |
| Workflow 2 | search_pois 前 | FAIL→降级推荐 |

### 不做 Agent 的原因

- 检查项固定,没有需要 LLM 决策的分支
- 输入明确(层级),输出明确(三态结果)
- 是"被使用的工具",不是"做决策的实体"

---

## 文件结构最终态

```
ai_modules/
├── agent_1_sql/
│   ├── agent.py          ← 真正的 ReAct Agent (重命名 + 重构)
│   ├── tools.py          ← 6 个工具 (含 ask_user, verify_result)
│   ├── sql_agent.py      ← 旧版 Chain (保留兼容)
│   └── sql_react_agent.py ← 删除/合并到 agent.py
│
├── agent_2_itinerary/
│   ├── workflow.py       ← Workflow (重命名自 react_agent)
│   ├── tools.py          ← search_pois + verify + calc_distance
│   └── itinerary_chain.py ← 旧版保留
│
├── agent_3_quality/
│   ├── tools.py          ← 质量函数 + run_quality_check
│   └── quality_graph.py  ← 旧版保留
│
└── app.py                ← Agent Tab + Workflow Tab
```

---

### MemorySaver 跨轮次记忆

使用 LangGraph 内置 `MemorySaver`（基于 `InMemoryStore`），不需要外部存储。

**session_id 传递**: 通过 `gr.State` 管理。`chat_handler` 首次调用时创建 `session_id` 并存入 `gr.State`，后续调用复用同一个 id。LangGraph 的 `graph.invoke(..., config={"configurable": {"thread_id": session_id}})` 自动在同一个 thread 下累积消息历史。

**注意**: 因为 `gr.ChatInterface` 管理历史的方式与 LangGraph MemorySaver 可能冲突（两套历史系统），需要在 `chat_handler` 中做取舍：要么用 Gradio 的历史（每次传 `history`），要么用 LangGraph 的 MemorySaver。推荐用 MemorySaver——因为 Agent 需要记住的不只是对话文本，还有工具调用结果和中间状态。

---

## 导入路径迁移

文件重命名/合并后需要全局更新导入路径。执行前先搜索确认所有引用点：

```bash
# 搜索需要更新的旧导入
grep -r "sql_react_agent" --include="*.py" .
grep -r "itinerary_react_agent" --include="*.py" .
grep -r "quality_react_agent" --include="*.py" .
```

预期的路径变更：

| 旧路径 | 新路径 |
|--------|--------|
| `agent_1_sql.sql_react_agent` | `agent_1_sql.agent` |
| `agent_2_itinerary.itinerary_react_agent` | `agent_2_itinerary.workflow` |
| `agent_3_quality.quality_react_agent` | `agent_3_quality.tools` |

涉及的文件: `app.py`、`agent_1_sql/` 内部引用、测试入口 `if __name__ == "__main__"`。

---

## Agent 2 修正循环细节

校验失败后的修正不是让 LLM 从头重来,而是**把反馈交给 LLM 做针对性修改**:

```python
def fix_itinerary(original_text, verify_result):
    """将校验结果和原行程一起发给 LLM,要求针对性修改"""
    prompt = f"""你的上版行程校验未通过。请根据以下反馈修改:

校验问题: {verify_result}

原行程:
{original_text}

请只修改有问题的部分,其他部分保持不变。重新输出完整行程。"""
    return llm.invoke(prompt)
```

伪代码:
```
itinerary = llm.generate(params, pois)
for attempt in range(3):
    result = verify_itinerary(itinerary, poi_names, days)
    if result == "PASS":
        break
    itinerary = fix_itinerary(itinerary, result)
```

这样比"完全重新生成"更可控——LLM 只改错误部分,不会引入新问题。

---

## 实施顺序

| 步骤 | 内容 | 优先级 |
|------|------|--------|
| 4.1 | 新增 `ask_user` + `verify_result` 工具 | P0 |
| 4.2 | 删除 `_classify` `_infer_layer`,重写 system prompt | P0 |
| 4.3 | 重构 Agent 1 为 `agent.py`,加入 MemorySaver | P0 |
| 4.4 | 重命名 Agent 2 为 `workflow.py` | P1 |
| 4.5 | 清理旧文件,统一导入路径 | P1 |
