# Step 3: 将三个模块改造为真正的 ReAct Agent

## 什么是真正的 Agent

**不是 Agent**: 固定流程 `输入→LLM→输出`，LLM 只做一次推理。
**是 Agent**: `观察→思考→行动→观察→思考→行动→...→输出`，LLM 自主决策每一步做什么。

核心差异：Agent 有**工具(Tools)**、**循环(Loop)**、**自我修正(Self-correction)**。

---

## Agent 1: SQL 数据分析 Agent（改造 `agent_1_sql`）

### 现状
`question → LLM生成SQL → 执行 → 展示结果`。一次性推理，没有循环。

### 改造目标
```
用户问题
  → LLM 分析问题，决定是否需要先探查数据（如先查表结构、行数）
  → 执行探查SQL → 观察结果
  → 判断是否需要调整查询策略
  → 如果是复杂问题，拆成多个子查询
  → 执行正式查询 → 观察结果
  → 结果太大？自动加聚合。结果为空？调整条件重试。
  → SQL报错？分析错误信息，修正后重试（最多3次）
  → 格式化输出
```

### 工具（Tools）
1. **query_table(sql)** — 执行 Hive SQL，返回 DataFrame
2. **describe_table(name)** — 查看表结构
3. **get_row_count(table, condition)** — 快速计数，评估数据量

### 关键 ReAct 行为
- 查询失败 → 分析错误 → 自动修正 SQL → 重试
- 空结果 → 检查 WHERE 条件是否合理 → 建议放宽
- 结果集 > 200 行 → 自动 GROUP BY 聚合 TopN
- 涉及多表 JOIN → 先查各表数据量再决定 JOIN 策略

### 文件
- 新文件: `ai_modules/agent_1_sql/sql_react_agent.py`
- 工具: `ai_modules/agent_1_sql/tools.py`
- 保留: `ai_modules/agent_1_sql/sql_agent.py`（可降级使用）

---

## Agent 2: 智能路线规划 Agent（改造 `agent_2_itinerary`）

### 现状
`参数 → SQL搜索 → LLM生成行程 → 输出`。一次生成，不检查。

### 改造目标
```
用户偏好
  → 搜索景点池
  → 生成初版行程
  → 自检: 所有景点是否在列表中？
  → 自检: 每天景点距离是否合理（<50km）？
  → 自检: 每天景点数是否均衡（2-3个）？
  → 自检: 推荐理由是否都引用了数仓数据？
  → 发现问题 → 修正 → 再检查 → 通过后输出
```

### 工具（Tools）
1. **search_pois(city, categories)** — 搜索景点（复用现有 SQL + 打分）
2. **calc_distance(lat1, lng1, lat2, lng2)** — 计算景点间距
3. **verify_itinerary(itinerary_text, poi_list)** — LLM 自检：是否违规？
4. **generate_day(poi_pool, day_theme)** — 生成单天行程

### 关键 ReAct 行为
- 生成后自动校验，不合规就重写
- 如果景点不够，主动告知用户并建议放宽条件
- 距离不合理时重新分配景点到不同天

### 文件
- 新文件: `ai_modules/agent_2_itinerary/itinerary_react_agent.py`
- 工具: `ai_modules/agent_2_itinerary/tools.py`
- 保留: `ai_modules/agent_2_itinerary/itinerary_chain.py`

---

## Agent 3: 数据质量审查 Agent（改造 `agent_3_quality`）

### 现状
`固定流程 A→B→C→D→E`。没有分支、没有动态决策。

### 改造目标
```
LLM 收到检查请求
  → 决定检查哪些层、哪些指标
  → 执行空值检查 → 观察结果
  → 发现某表空值率高 → 深入检查该字段的分布
  → 发现异常指标（如增长率3300%）→ 深入追查具体是哪些POI
  → 交叉验证：引用完整性问题是否集中在某些城市？
  → 综合所有发现 → 判定严重级别
  → 生成针对性改进建议（而不是套话）
```

### 工具（Tools）
1. **check_null_rate(table, column)** — 空值率检查
2. **check_referential(parent_table, child_table, key)** — 引用完整性
3. **check_value_range(table, column, min_val, max_val)** — 值域检查
4. **explore_anomaly(table, column, condition)** — 深入探查异常数据分布
5. **cross_check(table1, table2, join_key)** — 跨表交叉验证

### 关键 ReAct 行为
- 正常指标快速通过，异常指标深入追查
- 根据异常模式动态选择下一步检查
- LLM 评估上下文后自主判定严重级别（而不是固定阈值）

### 文件
- 新文件: `ai_modules/agent_3_quality/quality_react_agent.py`
- 工具: `ai_modules/agent_3_quality/tools.py`
- 保留: `ai_modules/agent_3_quality/quality_graph.py`

---

## 实施顺序

| 阶段 | 内容 | 依赖 |
|------|------|------|
| Step 3.1 | Agent 1 改造（SQL ReAct Agent）| 无 |
| Step 3.2 | Agent 2 改造（路线 ReAct Agent）| 无 |
| Step 3.3 | Agent 3 改造（质量 ReAct Agent）| 无 |

三个阶段可以并行开发，互不依赖。

## 技术选型

使用 **LangGraph `create_react_agent`** 快速搭建，而不是从零手写循环：
```python
from langgraph.prebuilt import create_react_agent

agent = create_react_agent(
    model=llm,
    tools=[query_table, describe_table, get_row_count],
    prompt="你是数据仓库分析专家..."
)
```
这样每个 Agent 天然具备 `思考→调工具→观察→思考→...` 的 ReAct 循环。

## 验收标准（每个 Agent）

1. 至少一次"执行→观察→反思→再执行"的循环
2. 遇到异常能自主恢复（不直接报错给用户）
3. 复杂任务能自动拆解为多步（不依赖用户提示）
4. 每一步的思考过程对用户可见（可折叠）
