# AI Agent 模块文档

## 架构总览

```
用户请求
  → Gradio UI (app.py)
    → ReAct Agent (langgraph create_react_agent)
      → Tools（工具层）
        → hive_connector（Hive 数据访问）
          → Docker Spark 容器
```

三个 Agent 都基于 **LangGraph ReAct 模式**：`观察 → 思考 → 调用工具 → 观察结果 → 反思 → 再行动`。

---

## Agent 1: SQL 数据分析 Agent

### 文件
- `agent_1_sql/sql_react_agent.py` — Agent 主体
- `agent_1_sql/tools.py` — 工具定义
- `agent_1_sql/sql_agent.py` — 旧版 Chain（保留，可降级）

### 工具（3个）
| 工具 | 功能 | Agent 何时调用 |
|------|------|---------------|
| `describe_table` | 查表结构 | 不确定用哪个表时 |
| `explore_table` | 看行数 + 示例数据 | 写正式查询前探查 |
| `run_query` | 执行 Hive SQL | 生成 SQL 后执行 |

### ReAct 行为
1. 收到问题 → 分析需要哪些表
2. 不确定 → `describe_table` / `explore_table` 探查
3. 写 SQL → `run_query` 执行
4. 结果 > 200 行 → 自动加聚合重查
5. SQL 报错 → 分析错误信息 → 修正重试（最多 3 次）
6. 结果为空 → 检查条件是否合理 → 建议放宽
7. 输出中文结论

### 数据知识（内置 prompt）
- 时间 2011-2021，ADS 仅 2021 Q1-Q4
- user_level: 高频/中频/低频
- 景点分类 9 种
- explode() 必须子查询

---

## Agent 2: 路线规划 Agent

### 文件
- `agent_2_itinerary/itinerary_react_agent.py` — Agent 主体
- `agent_2_itinerary/tools.py` — 工具定义
- `agent_2_itinerary/itinerary_chain.py` — 旧版 Chain（保留）

### 工具（3个）
| 工具 | 功能 | Agent 何时调用 |
|------|------|---------------|
| `search_pois` | 搜索景点池（含打分排序） | 第一步 |
| `calc_distance` | 计算两景点距离 | 检查路线合理性 |
| `verify_itinerary` | 校验行程合规性 | 生成行程后自检 |

### ReAct 行为
1. `search_pois` → 获取景点素材池
2. LLM 生成初版行程
3. `verify_itinerary` → 自检：有列表外景点？推荐理由缺数据？
4. 校验失败 → 修正后重新生成
5. `calc_distance` → 检查每天景点距离是否合理
6. 跨区域折返 → 重新分配景点到不同天
7. 通过所有检查 → 输出最终行程

### 评分机制
- SQL: `SUM(visit_total_cnt)` 历史总人次 + `visit_cnt_growth_rate` 环比
- Python: 6:4 加权，min-max 归一化，负增长取 0
- 输出含 ★ 评分

---

## Agent 3: 质量审查 Agent

### 文件
- `agent_3_quality/quality_react_agent.py` — Agent 主体
- `agent_3_quality/tools.py` — 工具定义
- `agent_3_quality/quality_graph.py` — 旧版 Workflow（保留）

### 工具（4个）
| 工具 | 功能 | Agent 何时调用 |
|------|------|---------------|
| `check_null_rate` | 空值率检查 | 基础检查阶段 |
| `check_referential` | 引用完整性 | 基础检查阶段 |
| `check_value_range` | 值域合理性 | 基础检查阶段 |
| `explore_anomaly` | 深入探查异常分布 | 发现异常时追查 |

### ReAct 行为（核心差异）
1. 跑基础检查（空值率 + 引用 + 值域）
2. **全部正常** → 直接输出 OK 报告
3. **发现异常** → 不停！调 `explore_anomaly` 追查根源（集中在哪个城市？哪个时间段？）
4. 根据追查结果**动态判定**严重级别（不是固定阈值）
5. 输出针对性改进建议（不是套话）

### 调用方式
```python
from agent_3_quality.quality_react_agent import run_quality_check
report = run_quality_check("ads")  # 或 "ods"/"dwd"/"dws"/"all"
print(report)
```

---

## Agent vs Chain/Workflow 区别

| | Chain (旧 Agent 1/2) | Workflow (旧 Agent 3) | ReAct Agent (新) |
|---|---|---|---|
| 执行模式 | 固定顺序 | 固定步骤 | LLM 自主决策 |
| 错误处理 | 报错给用户 | 记录后跳过 | 自动重试修正 |
| 异常追查 | 无 | 无 | 深入探查原因 |
| 可见性 | 只输出结果 | 只输出报告 | 展开思考过程 |
