# AI 集成方案：旅游用户行为数仓 × RAG/LLM/LangChain/LangGraph

## 总览

基于现有旅游用户行为四层离线数仓（ODS→DWD→DWS→ADS），利用 RAG + 通义千问 + LangChain + LangGraph 构建 3 个 AI Agent，让数据从"手工查"变成"对话问、智能推荐、自动监控"。

---

## 基础设施现状

- **Docker 容器已在运行**：dw-namenode(HDFS)、dw-hive-server2(Hive端口10000)、dw-spark-master(Spark端口7077)
- **原始数据**：`data/POIs_V2.csv`（2.4万景点）、`data/Visit_Sequences_V2.csv`（6.9万条出行记录）
- **LLM**：通义千问 DashScope `qwen3.7-max`，API Key: `DASHSCOPE_API_KEY`
- **约束**：所有代码和数据在 `travel_warehouse_project/` 内，不复用 DataWarehouse 项目的目录

---

## 三个 AI Agent

### Agent 1：自然语言查数助手（RAG + Text-to-SQL）

用户用中文提问，Agent 自动生成 HiveSQL 并返回结果。

```
用户："2021年Q3北京热度上升的景点有哪些？"
  → FAISS 检索 DDL + 业务规则
  → 通义千问生成 HiveSQL
  → PyHive 执行 → 格式化回复
```

**LangChain**：`SQLDatabase` + `create_sql_agent` + `FAISS` + `QuerySQLDataBaseTool`
**界面**：Gradio 对话

### Agent 2：智能旅游路线推荐（RAG + SelfQueryRetriever）

用户描述偏好，Agent 从 2.4 万景点中检索并生成个性化行程。

```
用户："北京3天亲子游"
  → 用户画像偏好 → FAISS 景点检索 + city/category 元数据过滤
  → 热度加权 → 通义千问生成逐日行程
```

**LangChain**：`FAISS` + `SelfQueryRetriever` + `ConversationalRetrievalChain`
**界面**：Gradio 多轮对话

### Agent 3：数据质量监控（LangGraph 状态机）

ETL 完成后自动检测空值率、引用完整性、数值范围，分级告警。

```
ETL 触发
  → validate_completeness / consistency / accuracy
  → assess_severity（条件边）：
      CRITICAL（>5%）→ 阻断
      WARNING（2-5%）→ 通知
      OK → 通过
  → 通义千问生成中文质量报告
```

**LangGraph**：`StateGraph` + 条件边 + `MemorySaver`

---

## 项目结构

```
travel_warehouse_project/
├── data/                          # CSV 数据文件
├── sql/                           # Hive DDL（现有，不改）
├── etl/                           # PySpark ETL（现有，不改）
├── ai_modules/                    # 新增 AI 模块（后续）
│   ├── common/llm_client.py       # 通义千问
│   ├── agent_1_sql/               # 查数 Agent
│   ├── agent_2_itinerary/         # 推荐 Agent
│   └── agent_3_quality/           # 质量 Agent
└── .claude/plans/
    ├── ai-integration-plan.md     # 本文件：总体方案
    └── step-1-etl-run.md          # 子计划：Step 1 执行细节
```

---

## 实施路线

| 阶段 | 内容 | 状态 |
|------|------|------|
| **Step 1** | 加载 CSV → HDFS → Hive DDL → 跑通 ETL → 验证 | ✅ 完成 |
| **Step 2** | 三个 AI Agent 开发 | ← 当前（详见 step-2-agents-build.md） |
| Step 3+ | 后续扩展（Agent 4/5 等） | 待 |

---

## 关键技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 基础设施 | 复用现有 Docker 容器 | HDFS/Hive/Spark 已运行 |
| LLM | 通义千问 qwen3.7-max | 用户已有 Key，中文原生 |
| 向量库 | FAISS 本地 | 2.4万 POI，规模小 |
| 编排 | LangGraph（Agent 3） | 质量门禁需要条件分支 |
| Hive 连接 | PySpark + PyHive | 与现有 ETL 一致 |
