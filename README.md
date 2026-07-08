# 旅游用户行为数仓 × AI 智能助手

基于 Docker Hadoop + PySpark + Hive 的四层离线数仓，结合 LangGraph ReAct Agent 实现自然语言查数和智能路线推荐。

---

## 项目架构

```
用户 (Gradio Web UI)
  → Agent (LangGraph StateGraph + qwen3.7-max)
      ├── run_query / describe_table / explore_table  ← 数据查询
      ├── search_pois / generate_itinerary              ← 行程规划
      └── run_quality_check (内部)                      ← 质量监控

数据层: Docker (HDFS + YARN + Spark + Hive) / ODS → DWD → DWS → ADS
```

## 目录结构

```
travel_warehouse_project/
├── ai_modules/
│   ├── agent/               ← ReAct Agent + 5 工具
│   │   ├── agent.py         ← 手动 StateGraph: plan→act→reflect→answer
│   │   └── tools.py         ← 数据查询(3) + 行程规划(2)
│   ├── quality/             ← 质量检查工具
│   │   └── tools.py         ← 空值率/引用完整性/异常值检查
│   ├── common/              ← 基础设施
│   │   ├── llm_client.py    ← 通义千问 (DashScope)
│   │   ├── hive_connector.py← Hive 查询 (Docker exec 模式)
│   │   └── hive_query_runner.py ← 容器内 PySpark 执行器
│   ├── app.py               ← Gradio Web UI
│   └── requirements.txt
├── sql/                     ← Hive DDL (5层)
├── etl/                     ← PySpark ETL 脚本 (9个)
└── data/                    ← 原始 CSV
```

## 快速启动

```bash
cd ai_modules
pip install -r requirements.txt
# 配置 .env: DASHSCOPE_API_KEY=your_key
python app.py
# 浏览器访问 http://localhost:7860
```

## Agent 工具

| 工具 | 功能 |
|------|------|
| `describe_table` | 查看表结构 |
| `explore_table` | 快速探查表 (行数+示例) |
| `run_query` | 执行 Hive SQL |
| `search_pois` | 搜索景点池 (6:4 评分排序) |
| `generate_itinerary` | 生成完整行程 (含距离聚类) |

## 技术栈

- **LLM**: 通义千问 qwen3.7-max (DashScope API)
- **Agent**: LangGraph 手动 StateGraph + bind_tools
- **数仓**: PySpark on Hive (Docker 单机), 4层架构
- **UI**: Gradio 6.x ChatInterface
- **向量库**: FAISS (构建一次, Agent 1 旧版使用)

## 数仓分层

| 层 | 表数 | 说明 |
|----|------|------|
| ODS | 2 | 原始 CSV 直接映射 |
| DWD | 2 | 清洗: 去空/标签拆分/景点分类/经纬度保留 |
| DWS | 3 | 聚合: 用户月度/景点季度/城市季度 |
| ADS | 3 | 应用: 游记画像/Top50景点/Top10城市 |

## 开发历程

项目经过 5 个 step 和 7 个 fix round 迭代:

1. **ETL 搭建** — CSV→HDFS→Hive DDL→PySpark 四层加工
2. **3 Agent 原型** — FAISS RAG查数 + SQL路线推荐 + LangGraph质量监控
3. **架构重整** — 定位为 2 Agent + 1 Tool, 引入 ReAct 循环
4. **真正 Agent** — 手动 StateGraph 替代 create_react_agent, 加入反思和追问
5. **Tool 合并** — 路线推荐降级为 Tool 归入 Agent, 单 Tab 界面

详见 `.claude/plans/` 下的设计文档。
