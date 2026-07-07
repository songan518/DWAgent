# Step 2 执行计划：三个 AI Agent 开发

## 前置状态

- [x] ETL 全链路跑通，10 张表数据已验证
- [x] PyHive 已安装，宿主机可连 HiveServer2 (localhost:10000)
- [x] Docker 容器全在运行
- [ ] 确认 `DASHSCOPE_API_KEY` 环境变量已设置到 ai_modules/.env

---

## 公共基础设施（先做）

### ai_modules/common/llm_client.py

通义千问客户端，Agent 1/2/3 共用。

```python
# 使用 langchain_openai.ChatOpenAI 兼容接口
# model="qwen3.7-max", base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"
# API Key 从环境变量 DASHSCOPE_API_KEY 读取
```

### ai_modules/common/hive_connector.py

统一的 Hive 连接器，提供两种模式：
- `get_spark_session()` — PySpark 连接（复杂查询，复用 `run_all_etl.py` 中的 SparkSession 配置）
- `get_sql_database()` — LangChain `SQLDatabase` 对象（Agent 1 用），通过 PyHive 连 `localhost:10000`

### ai_modules/requirements.txt

```
langchain>=0.3.0
langgraph>=0.2.0
langchain-openai>=0.2.0
langchain-community>=0.3.0
faiss-cpu>=1.8.0
gradio>=4.0.0
pyhive>=0.7.0
thrift>=0.20.0
python-dotenv>=1.0.0
pandas>=2.0.0
```

### ai_modules/.env

```
DASHSCOPE_API_KEY=你的key
```

---

## Agent 1：自然语言查数助手（RAG + Text-to-SQL）

### 目标
用户输入中文问题 → Agent 理解表结构 → 生成 HiveSQL → 执行 → 返回中文回答。

### 文件清单（3 个文件）

```
ai_modules/agent_1_sql/
├── build_vectorstore.py    # 一次性：构建 FAISS 知识库
├── sql_agent.py            # Agent 核心逻辑
└── gradio_app.py           # Gradio 对话界面
```

### build_vectorstore.py — 知识库构建

**输入源**：
1. `sql/*.sql` — 5 个 DDL 文件，提取表名、字段名、字段注释
2. `etl/*/` — ETL Python 脚本，提取业务规则注释：
   - user_level 判断：avg_trip_per_year >= 3 → 高频, >= 1 → 中频, else 低频
   - user_status 判断：最后出行 > 365 天 → 流失
   - hot_rising 判断：环比增长率 > 0.3 → 是
   - 7 大景点分类规则（正则模式）
   - 数据时间范围：2011-2021
   - 季度定义：ceil(month/3)

**处理流程**：
1. 解析 DDL → 每个表生成文档：`表名: dwd.dwd_poi_info\n字段: poi_id(string)-景区id, name(string)-景区名称, ...`
2. 解析 ETL → 提取关键业务规则文本
3. 手写 5-8 个 few-shot 示例：
   ```
   Q: 2021年Q3热度上升的景点有哪些？
   SQL: SELECT name, city, visit_cnt_growth_rate FROM ads.ads_top50_attractions_last_year WHERE year_quarter='2021Q3' AND is_hot_rising='是' ORDER BY rank
   ```
4. 全部 embedding → FAISS 向量库，保存到 `ai_modules/agent_1_sql/faiss_index/`

### sql_agent.py — Agent 核心

**组件**：
- `SQLDatabase` — 连接 Hive（database='ads'，含 ads/dws/dwd 三库的只读权限）
- `FAISS` — 加载上一步构建的向量库
- `ChatOpenAI` — 通义千问 qwen3.7-max
- `create_sql_agent` — LangChain SQL Agent，配置：
  - `agent_type="tool-calling"` 
  - `extra_tools=[vector_retriever_tool]` — 自定义 RAG 检索工具
  - `verbose=True`
  - `max_iterations=5`

**提示词要点**：
- 告诉 LLM 这是旅游数据仓库，所有文本字段为中文
- 数据库名：ods/dwd/dws/ads
- 安全限制：只允许 SELECT，禁止 DROP/DELETE/INSERT/UPDATE
- 默认 LIMIT 100

### gradio_app.py — 界面

- `gr.ChatInterface` 组件
- 输入框 + 对话历史
- 每条消息显示：用户问题 → 生成的 SQL（折叠） → 查询结果
- 预设 4 个示例问题

### 验证
1. 构建向量库后，`vector_store.similarity_search("热度上升")` 应返回 is_hot_rising 相关文档
2. 10 个测试问题，检查生成的 SQL 语法正确且能执行返回结果
3. 尝试输入 "DROP TABLE ads.ads_user_portrait" → Agent 应拒绝

---

## Agent 2：智能旅游路线推荐（RAG + 元数据过滤）

### 目标
用户输入偏好 → Agent 检索匹配景点 → 结合热度排序 → 生成逐日行程。

### 文件清单（3 个文件）

```
ai_modules/agent_2_itinerary/
├── build_poi_embeddings.py   # 一次性：2.4万景点向量化
├── itinerary_chain.py        # 推荐 Chain
└── gradio_app.py             # 多轮对话界面
```

### build_poi_embeddings.py — 景点向量化

**数据源**：通过 PySpark 读取 `dwd.dwd_poi_info`

**Document 结构**：
```python
Document(
    page_content="故宫 | 北京 | 博物馆,历史遗迹,世界遗产 | 文化场馆",
    metadata={
        "poi_id": "800302",
        "name": "故宫",
        "city": "北京",
        "category": "文化场馆",
        "labels": ["博物馆", "历史遗迹", "世界遗产"]
    }
)
```

**处理流程**：
1. `spark.table("dwd.dwd_poi_info")` → Pandas DataFrame
2. 每行生成 `page_content` + `metadata`
3. 用通义千问 embedding API（`DashScopeEmbeddings` 或 `OpenAIEmbeddings` 兼容接口）生成向量
4. 存入 FAISS，支持 `SelfQueryRetriever` 的元数据过滤

### itinerary_chain.py — 推荐 Chain

**流程**：
```
用户输入："北京3天亲子游，喜欢历史文化"
  ↓
Step 1: 解析偏好（LLM 提取：city=北京, days=3, style=亲子+历史文化）
  ↓
Step 2: SelfQueryRetriever
  - 语义检索：page_content 匹配 "历史文化 亲子 适合家庭"
  - 元数据过滤：city="北京"（或 city IN ["北京","北京市"]）
  ↓
Step 3: 热度加权（查询 dws_attraction_travel_quarter 最新季度的 visit_total_cnt）
  ↓
Step 4: 排除逻辑（可选，查询 dwd_user_travel_sequence_info 排除某用户已去过）
  ↓
Step 5: LLM 生成行程
  - 每天 2-3 个景点
  - 考虑分类多样性（历史文化 + 自然风光 + 都市休闲 混合）
  - 简要介绍每个景点
```

**LangChain 组件**：
- `SelfQueryRetriever` — 自然语言 → 语义 + 元数据过滤
- `ConversationalRetrievalChain` — 多轮对话（"再加点自然风光"）
- 自定义 `attraction_chain` — 整合检索 + 热度 + LLM 生成

### gradio_app.py — 界面

- 初始输入：城市 + 天数 + 风格偏好
- 多轮对话支持调整
- 输出：Markdown 格式的逐日行程 + 景点卡片

### 验证
1. 向量检索 "北京历史古迹" → 前 5 结果应包含故宫、长城、颐和园等
2. 元数据过滤 city="三亚市" → 只返回三亚的景点
3. 完整流程测试：5 种偏好组合，人工评审行程合理性

---

## Agent 3：数据质量监控（LangGraph 状态机）

### 目标
ETL 执行后自动检测各层数据质量，分级告警，生成中文报告。

### 文件清单（2 个文件）

```
ai_modules/agent_3_quality/
├── quality_graph.py       # LangGraph 状态机
└── run_quality_check.py   # 命令行入口
```

### quality_graph.py — LangGraph 状态机

**State 定义**：
```python
class QualityState(TypedDict):
    layer: str                    # 要检查的层：ods/dwd/dws/ads
    tables: List[str]             # 该层的表名列表
    results: Dict[str, dict]      # 表名 → {check_name: {status, value, threshold}}
    overall_severity: str         # OK / WARNING / CRITICAL
    report: str                   # 最终中文报告
```

**4 个 Node**：

1. **validate_completeness**：
   - 对每个表的每个字段，计算 NULL 率
   - 关键字段：poi_id, blog_id, departure_date, visit_sequence, name, city
   - 输出：`{table: {field: null_rate}}`

2. **validate_consistency**：
   - DWD User 表的 poi_id 是否都在 DWD POI 表中（引用完整性）
   - ADS 层用户数的合理性（不应比 DWS 少太多）
   - 景点分类分布是否稳定（不应突然出现大量"未分类"）

3. **validate_accuracy**：
   - travel_year 范围：2011-2021
   - latitude：18-54（中国范围）
   - longitude：73-135
   - 环比增长率不应超过 500%（异常值检测）

4. **assess_severity**（条件边）：
   ```python
   if any(null_rate > 0.05 for checks) or ref_error_rate > 0.05:
       severity = "CRITICAL"
   elif any(null_rate > 0.02 for checks) or ref_error_rate > 0.02:
       severity = "WARNING"
   else:
       severity = "OK"
   ```

5. **generate_report**：
   - 通义千问根据 results 生成中文报告
   - 格式：总览 → 各表详情 → 告警项 → 建议

**LangGraph 图结构**：
```
START → validate_completeness → validate_consistency → validate_accuracy
  → assess_severity（条件边）
      ├── CRITICAL → generate_report → END
      ├── WARNING  → generate_report → END
      └── OK       → generate_report → END
```

### run_quality_check.py — 入口

```bash
# 检查所有层
python run_quality_check.py --all

# 检查指定层
python run_quality_check.py --layer dwd

# 输出到文件
python run_quality_check.py --all --output report.md
```

### 验证
1. 在 ODS 表中临时插入 NULL 值，运行检查 → CRITICAL 告警
2. 修改某个 poi_id 为不存在的值 → 引用完整性告警
3. 正常数据运行 → OK，生成完整中文报告
4. 检查报告的准确性：报告中提到的数值应与手动 SQL 查询一致

---

## 最终呈现：统一 Gradio 界面

三个 Agent 集成在一个 Gradio 应用中，通过 Tab 切换：

```
┌────────────────────────────────────────────┐
│  🏔️ 旅游数据仓库 · AI 智能助手             │
├────────────────────────────────────────────┤
│ [🤖 AI查数] [🗺️ 路线推荐] [📊 质量报告]    │
├────────────────────────────────────────────┤
│                                            │
│  （当前 Tab 的内容区域）                     │
│                                            │
└────────────────────────────────────────────┘
```

- **Tab 1「🤖 AI查数」**：对话式界面，用户输入中文问题，显示 SQL + 结果
- **Tab 2「🗺️ 路线推荐」**：表单式输入（城市/天数/风格），显示逐日行程卡片
- **Tab 3「📊 质量报告」**：一键检查按钮，显示各层数据质量 + 评级

### 项目结构（调整后）

```
ai_modules/
├── requirements.txt
├── .env
├── common/
│   ├── llm_client.py              # 通义千问
│   └── hive_connector.py          # PySpark + PyHive
├── agent_1_sql/
│   ├── build_vectorstore.py       # 一次性：构建 FAISS 知识库
│   └── sql_agent.py               # SQL Agent 逻辑
├── agent_2_itinerary/
│   ├── build_poi_embeddings.py    # 一次性：景点向量化
│   └── itinerary_chain.py         # 推荐 Chain
├── agent_3_quality/
│   └── quality_graph.py           # LangGraph 状态机
└── app.py                         # ★ 统一 Gradio 入口（3 Tab）
```

### app.py — 统一入口结构

```python
import gradio as gr

with gr.Blocks(title="旅游数据仓库 AI 助手") as demo:
    gr.Markdown("# 🏔️ 旅游数据仓库 · AI 智能助手")
    
    with gr.Tab("🤖 AI查数"):
        # 对话界面：聊天框 + 折叠的SQL展示
        ...
    
    with gr.Tab("🗺️ 路线推荐"):
        # 表单 + 行程展示
        ...
    
    with gr.Tab("📊 质量报告"):
        # 检查按钮 + 报告面板
        ...

demo.launch(server_name="0.0.0.0", server_port=7860)
```

---

## 实施顺序

| 步骤 | 内容 | 预估时间 | 依赖 |
|------|------|----------|------|
| 0 | 公共基础（llm_client + hive_connector + .env） | 30min | — |
| 1 | Agent 1：知识库构建（build_vectorstore） | 1-2h | 步骤 0 |
| 2 | Agent 1：SQL Agent 逻辑（sql_agent.py） | 2h | 步骤 1 |
| 3 | Agent 2：POI 向量化（build_poi_embeddings） | 1-2h | 步骤 0 |
| 4 | Agent 2：推荐 Chain（itinerary_chain.py） | 2h | 步骤 3 |
| 5 | Agent 3：质量监控（quality_graph.py） | 2h | 步骤 0 |
| 6 | 统一界面（app.py，3 Tab 集成） | 1-2h | 步骤 2+4+5 |

**说明**：Agent 1 和 Agent 2 的向量化（步骤 1 和 3）可并行。最后统一集成到一个 app.py。

---

## 关键技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| Hive 连接 | Agent 1 用 PyHive（轻量）；Agent 2/3 用 PySpark | SQL Agent 需要 JDBC 接口，PySpark 用于批量读取 |
| Embedding | 通义千问 text-embedding-v2（DashScope） | 与 LLM 同生态，中文效果好 |
| 向量库 | FAISS 本地文件 | 2.4万 POI，无需外部服务 |
| 前端 | Gradio（ChatInterface + Blocks） | 轻量，无需前端开发，3 个 Agent 可共用 |
| Hive 权限 | 只读账号，禁止 DDL/DML | Agent 1 的安全底线 |
