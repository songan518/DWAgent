# Step 3: 架构重整 — 2 Agent + 1 Tool

## 核心定位

| 模块 | 定位 | 自主决策 | 用户可见 | 入口 |
|------|------|---------|---------|------|
| **Agent 1** AI查数 | 独立 Agent | ✅ ReAct | ✅ Tab 1 | `get_agent().query(q)` |
| **Agent 2** 路线推荐 | 独立 Agent | ✅ ReAct | ✅ Tab 2 | `get_agent().recommend(...)` |
| **质量监控** | Tool | ❌ | ❌ 内部调用 | `run_quality_check(layer)` |

---

## Agent 1: SQL 数据分析 Agent

### 复杂性判定标准

在 `query()` 入口处加 `_classify(question)` 方法：

| 类型 | 判定标准 | 执行方式 |
|------|---------|---------|
| **简单** | 单表 + 单条件 + 无聚合/排序 | 直接生成一条 SQL 执行 |
| **中等** | 多表 JOIN 或子查询或 GROUP BY | 先 `describe_table` 探查 → 生成 SQL → 执行 |
| **复杂** | 含"对比/排名/哪个更/分别"等关键词，或涉及 ≥2 个独立子问题 | 拆解为 ≥2 个 SQL，分步执行 → 汇总对比 → 输出结论 |

### ReAct 执行流程

```
query(question)
  → _classify(question) → 简单/中等/复杂
  → 简单: 直接 run_query
  → 中等: describe_table → run_query → 观察 → 必要时调整
  → 复杂: 拆解为 N 个子问题 → 逐个 run_query → 汇总对比 → 输出
  → 任何步骤 SQL 报错: 分析错误 → 修正(≤3次)
  → 任何步骤结果为空: 检查条件 → 建议放宽
  → 思考过程折叠展示
```

### 流式输出（提升用户体验）

`chat_handler` 改为 generator，逐步 yield 状态消息，让用户看到 Agent"正在工作"：

```
用户输入问题
  → yield "📋 正在分析问题..."
  → _classify + _infer_layer
  → yield "📋 复杂度: {中等}, 目标层: {ads}"
  → yield "🔍 正在检查 {ads} 层数据质量..."
  → run_quality_check
  → yield "🔍 质量检查: {PASS}"
  → yield "🧠 Agent 正在思考..."
  → self._agent.stream() — 逐块输出工具调用
  → yield "📊 正在生成结论..."
  → yield 最终回答
```

实现方式：
- `SQLReactAgent.query_stream()` — 新增 generator，用 `self._agent.stream(stream_mode="updates")` 获取中间状态
- `chat_handler` — 改为 generator，for 循环消费 `query_stream()`，每步 yield 到前端
- 前端 `gr.ChatInterface` 自动支持 generator，每条消息逐步追加显示

### 前置质量检查

**目标层推断** `_infer_layer(question)`:
```
从问题中提取表名关键词 → 反推所属层:
  "用户画像/user_level" → ads
  "景点/poi/category"    → dwd
  "热度/rising/季度"     → dws
  "城市排名/top10"       → ads
  "原始/ods"             → ods
  无法推断               → "all"
```

```
在 _classify 之后、生成 SQL 之前:
  target_layer = _infer_layer(question)
  result = run_quality_check(target_layer)
  if result == "FAIL":
      return "⚠️ 目标表({target_layer})数据质量异常: {detail}，已中止查询"
  if result == "WARN":
      继续查询，但结果中标注"数据质量存在警告"
  if result == "PASS":
      正常执行
```

### 工具
| 工具 | 功能 |
|------|------|
| `describe_table` | 查表结构 |
| `explore_table` | 探查行数+示例 |
| `run_query` | 执行 SQL |

### 文件
- `ai_modules/agent_1_sql/sql_react_agent.py`
- `ai_modules/agent_1_sql/tools.py`
- `ai_modules/agent_1_sql/sql_agent.py` (旧版保留)

---

## Agent 2: 路线规划 Agent

### 自检修正循环 — 触发条件

| 检查项 | 触发条件 | 修正策略 |
|--------|---------|---------|
| **距离** | 同天任意两景点距离 > 50km | 多天行程: 将远景点移到距离最近的其他天；**仅 1 天行程: 无法移动，标注"当前选择范围内距离跨度较大(>50km)，建议减少景点或延长天数"** |
| **数据引用** | 推荐理由中不包含"历史" **且** 不包含"环比"两个关键词（放宽匹配，不要求精确短语） | 重新生成该景点的推荐理由 |
| **类型匹配** | 用户选了类型偏好但推荐景点不匹配 | 从搜索结果中替换为同类型景点 |

### ReAct 执行流程

```
recommend(params)
  → search_pois → 景点池
  → 生成初版行程
  → verify_itinerary: 3 项检查
  → 全部 PASS → 输出
  → 有 FAIL:
      → 距离问题 → _fix_distance(itinerary) → 重新 verify
      → 数据引用问题 → _fix_reason(itinerary) → 重新 verify
      → 类型匹配问题 → _fix_category(itinerary) → 重新 verify
  → 循环上限 3 次，超限则输出当前最佳版本 + 标注未通过的检查项
```

### 前置质量检查

```
在 search_pois 之前:
  result = run_quality_check("dws")
  if result == "FAIL":
      降级: 不引用热度数据，仅基于分类+坐标推荐
      并告知用户"热度数据暂时不可用，当前推荐基于景点分类和地理位置"
  if result == "PASS" or "WARN":
      正常使用评分排序
```

### 工具
| 工具 | 功能 |
|------|------|
| `search_pois` | 搜索景点池+打分 |
| `calc_distance` | Haversine 距离 |
| `verify_itinerary` | 3 项检查(距离/数据引用/类型匹配) |

### 文件
- `ai_modules/agent_2_itinerary/itinerary_react_agent.py`
- `ai_modules/agent_2_itinerary/tools.py`
- `ai_modules/agent_2_itinerary/itinerary_chain.py` (旧版保留)

---

## 质量监控: Tool

### 调用方与时机

| 调用方 | 时机 | 目标层 | 处理 |
|--------|------|--------|------|
| Agent 1 | 生成 SQL 前 | 问题涉及的表所在层 | FAIL→中止; WARN→标注; PASS→继续 |
| Agent 2 | search_pois 前 | dws | FAIL→降级推荐; PASS→正常 |

### 评级阈值

```
PASS:  所有表空值率 < 10% 且 引用完整性 ≥ 95% 且 值域无异常
WARN:  任一表空值率 10%-30% 或 引用完整性 90%-95% 或 值域有少量异常(<5%)
FAIL:  任一表空值率 > 30% 或 引用完整性 < 90% 或 SQL 执行报错
```

### 对外接口

```python
# 导入路径（注意：不是 quality_react_agent）
from agent_3_quality.tools import run_quality_check

# 返回 "PASS" / "WARN: {detail}" / "FAIL: {detail}"
result = run_quality_check("dws")
```

### 删除 quality_react_agent.py 的操作顺序

```
1. 在 tools.py 中新增 run_quality_check() 函数
2. 更新所有导入路径（Agent 1/2、app.py）
3. 验证导入正常后，删除 quality_react_agent.py
```

### 文件
- `ai_modules/agent_3_quality/tools.py` — 4 个检查函数
- `ai_modules/agent_3_quality/quality_react_agent.py` — 删除
- `ai_modules/agent_3_quality/quality_graph.py` — 旧版保留

---

## 验证测试用例

| 验收标准 | 测试用例 | 期望结果 |
|---------|---------|---------|
| Agent 1 简单问题 | "北京市有哪些文化场馆？" | 1 步: 直接 SQL → 结果 |
| Agent 1 复杂拆解 | "北京和上海哪个城市文化场馆更多？" | ≥2 步: 分别查北京/上海 → 对比 |
| Agent 1 质量检查阻断 | 手动破坏 dwd 表数据后问"北京有哪些景点" | Agent 先调质量检查 → 发现 FAIL → 中止+告知用户 |
| Agent 2 自检距离 | 选北京1天，"不限"类型（长城和故宫会被一起搜到） | Agent 发现距离>50km → 自动调整或将远景点标注 |
| Agent 2 数据降级 | 模拟 dws 表无数据时生成行程 | search_pois 前质量检查 WARN/FAIL → 降级为分类推荐 |
| Agent 2 数据引用 | 选任意城市生成行程 | 推荐理由必须出现"历史总访问"+"环比"两个数字 |
