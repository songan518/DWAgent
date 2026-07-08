# Step 5: Agent 2 降级为 Tool，合并到 Agent 1

## 目标

```
改造前:                        改造后:
Tab1: AI查数 (Agent)          Tab1: AI查数 (Agent)
Tab2: 路线推荐 (Workflow)           ├── search_pois (Tool)
                                    ├── generate_itinerary (Tool)
质量监控 (Tool)                     └── 质量检查 (Tool)
```

## 改动

### 实现细节 1: generate_itinerary 不依赖 workflow.py

`generate_itinerary` 直接在 `agent_1_sql/tools.py` 中实现,自包含全部逻辑:

```
generate_itinerary(city, days, partner_label, categories)
  → run_quality_check("dws")     # 质量前置
  → search_pois(city, cats)      # 搜索景点池
  → LLM 生成行程                  # 3列表格
  → verify_itinerary             # 规则校验
  → fix (≤3次, 含变化检测)       # 修正循环
  → 返回 Markdown
```

不依赖 workflow.py。workflow.py 可以安全删除。

### 实现细节 2: 导入关系

```
agent_1_sql/tools.py
  ├── search_pois (新增)  ← 从 agent_2_itinerary/tools 导入
  ├── generate_itinerary (新增) ← 自包含实现
  ├── describe_table (保留)
  ├── explore_table (保留)
  └── run_query (保留)

agent_2_itinerary/tools.py
  ├── search_pois ← 保留(被 agent_1_sql 引用)
  ├── verify_itinerary ← 保留(被 generate_itinerary 引用)
  └── calc_distance ← 保留

agent_2_itinerary/workflow.py → 删除
agent_2_itinerary/itinerary_react_agent.py → 删除
```

### 实现细节 3: 导入清理

CATEGORY_TYPES 和 ALL_CITIES 从 `itinerary_chain.py` 导入。删除 Tab 2 后,app.py 不再需要这两个常量。但 `search_pois` 工具内部使用了 `CATEGORY_TYPES`(可选,不限分类时用不到),检查确认后可以内联到 tools.py 或直接删除引用。

全局搜索确认无误后执行。

### 实现细节 4: 删除 Tab 2 后的 UI

app.py 只保留一个 Tab: "AI 查数"。用户输入"帮我规划北京3日游" → Agent 自动调用 search_pois + generate_itinerary → 输出行程。从表单交互变为自然语言交互,更符合 Agent 定位。

### 实现细节 5: generate_itinerary 的 Tool 描述

```python
@tool
def generate_itinerary(city: str, days: int, partner_label: str, categories: list[str]) -> str:
    """根据用户指定的城市、天数、出游类型和偏好景点类别,生成完整的每日行程规划。

    适用场景:
    - 用户问"帮我规划XX城市N日游"
    - 用户问"推荐XX城市的路线"
    - 用户问"XX城市怎么玩"

    参数:
    - city: 城市名,如"北京"、"上海"
    - days: 游玩天数,1-7
    - partner_label: 出游类型,"Solo"/"Friend(s)"/"Family member(s)"
    - categories: 偏好的景点类别列表,如["主题游乐","都市休闲"]

    返回 Markdown 格式的行程表格,含每天景点、类型和推荐理由。
    """
```

---

### 实现细节 3: 导入清理 (续)

执行前全局搜索,确保无残留:

```bash
grep -r "workflow" --include="*.py" ai_modules/
grep -r "itinerary_react_agent" --include="*.py" ai_modules/
grep -r "agent_2_itinerary" --include="*.py" ai_modules/
grep -r "from agent_2_itinerary import" ai_modules/app.py
```

需要删除/修改的引用:
- `app.py`: `from agent_2_itinerary.workflow import ...` → 删除
- `app.py`: `from agent_2_itinerary.itinerary_chain import CATEGORY_TYPES, ALL_CITIES` → 改为从 tools 导入或内联

---

### 补充说明

**System Prompt 调整** — 两类工具的场景区分：

```
工具分为两组:
【数据查询】describe_table / explore_table / run_query — "统计""分析""查询数据"时使用
【行程规划】search_pois / generate_itinerary — "规划行程""推荐路线""怎么玩""几日游"时使用

如果用户的问题属于行程规划,先调 search_pois 获取景点池,再调 generate_itinerary 生成行程。
如果用户的问题属于数据查询,使用数据查询工具,不要调用行程规划工具。
```

**generate_itinerary 耗时与流式** — 工具内部有 LLM + SQL,耗时 20-40s。Agent 的 `node_act` 同步等待完成,流式输出显示 `⏳ 步骤N: generate_itinerary...`。现有 LLM timeout=60s 已覆盖,无需额外处理。

**自然语言入口** — 删 Tab 2 后,用户在聊天框输入"帮我规划北京3日游,家庭出行,偏好历史人文",Agent 自动识别→调工具→输出行程。比表单更符合 Agent 定位。

---

### 1. 拆分 Workflow 为 2 个 Tool

| Tool | 来源 | 功能 |
|------|------|------|
| `search_pois` | 现有 `tools.py` | SQL 搜索 + 6:4 打分 → 返回景点清单 |
| `generate_itinerary` | 现有 `workflow.py` | 质量检查 → 搜索 → LLM 生成行程 → verify → 修正 → 输出 |

`generate_itinerary` 是一个自包含的函数（不是 LangChain Tool，是普通的 Python 函数），内部有完整的生成+校验修正逻辑。

### 2. 注册到 Agent 1

在 `agent_1_sql/tools.py` 中新增 `search_pois` 和 `generate_itinerary` 两个工具。Agent 1 的工具列表从 3 个变为 5 个：

```
describe_table / explore_table / run_query / search_pois / generate_itinerary
```

用户问"推荐北京 3 日游"时，Agent 自动调用 `search_pois` → `generate_itinerary` → 输出行程。

### 3. 删除路线推荐 Tab

- `app.py` 删除 Tab 2 的所有 UI 代码
- 删除 `workflow.py` 和 `itinerary_chain.py` 的 Tab UI 引用
- `agent_2_itinerary/` 目录改为纯工具，只保留 `tools.py`

### 4. 文件变更

| 操作 | 文件 |
|------|------|
| 新增 | `agent_1_sql/tools.py` 中加 2 个 tool（search_pois + generate_itinerary） |
| 保留 | `agent_2_itinerary/tools.py`（search_pois 原实现保留，被引用） |
| 删除 | `agent_2_itinerary/workflow.py` |
| 删除 | `agent_2_itinerary/itinerary_react_agent.py` |
| 修改 | `app.py` — 删 Tab 2，删相关 import |
| 修改 | `agent_1_sql/agent.py` — 工具列表更新 |

## 最终架构

```
app.py
  └── Tab: AI 查数
        └── Agent 1 (ReAct + bind_tools)
              ├── describe_table
              ├── explore_table
              ├── run_query
              ├── search_pois          ← 新增
              ├── generate_itinerary   ← 新增
              └── (质量工具，内部调用)
```
