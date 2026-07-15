# 旅游数据仓库 · AI 智能助手

基于 **Docker + PySpark + Hive** 的四层离线数仓，结合 **LangChain ReAct Agent** 实现自然语言查询与智能行程推荐。

---

## 项目架构

```
Streamlit Web UI
  │
  ▼
ReactAgent (LangChain create_agent + MemorySaver)
  ├── schema_lookup     ← RAG 检索表结构/字段
  ├── run_query         ← 自然语言 → Hive SQL
  ├── generate_itinerary ← 景点搜索 + 距离聚类
  └── start_itinerary   ← 行程规划模式切换
  │
  ▼
docker exec → spark-master 容器 → Spark SQL → Hive (HDFS)
```

---

## 目录结构

```
travel_warehouse_project/
├── ai_modules/                  # AI Agent
│   ├── agent/                   # ReAct Agent + 工具 + 中间件
│   │   ├── react_agent.py       # create_agent + MemorySaver 对话记忆
│   │   └── tools/               # agent_tools (4) + quality_tools (7) + middleware
│   ├── model/factory.py         # ChatOpenAI 工厂 (MaaS 兼容模式)
│   ├── rag/                     # ChromaDB 向量库 + RAG 检索服务
│   ├── prompts/                 # system/itinerary/query 提示词
│   ├── data/schema_docs/        # 4层数仓知识文档
│   ├── config/                  # agent/chroma/prompts 配置
│   ├── utils/                   # 日志/配置加载/文件处理/路径工具
│   ├── app.py                   # Streamlit 入口
│   └── requirements.txt
│
├── dataware/                    # 数据仓库
│   ├── common/                  # hive_connector (docker exec) + query_runner
│   ├── sql/                     # Hive DDL (5层建表)
│   └── etl/                     # PySpark ETL (ODS→DWD→DWS→ADS)
│
└── README.md
```

---

## 快速启动

```bash
# 1. 启动 Docker 集群 (HDFS + Spark + Hive)
docker-compose up -d

# 2. 初始化数仓 (建表 + ETL)
docker exec dw-spark-master spark-submit /path/etl/...

# 3. 启动 AI Agent
cd ai_modules
pip install -r requirements.txt
streamlit run app.py
```

环境变量: `DASHSCOPE_API_KEY` (阿里云百炼 API Key)

---

## Agent 工具

### 数据查询
| 工具 | 功能 |
|------|------|
| `schema_lookup` | RAG 检索表结构、字段含义、SQL 陷阱 |
| `run_query` | 自然语言 → Hive SELECT，含关键字安全检查 |

### 行程规划
| 工具 | 功能 |
|------|------|
| `generate_itinerary` | 景点搜索 + 评分排序 + 经纬度距离聚类 |
| `start_itinerary` | 触发行程规划模式，动态切换 prompt |

### 数据质量 (qa_ 前缀)
| 工具 | 功能 |
|------|------|
| `qa_null_rate` | 字段空值率检查 |
| `qa_referential` | 外键引用完整性 |
| `qa_value_range` | 数值值域范围 |
| `qa_uniqueness` | 主键唯一性 |
| `qa_row_count` | ETL 层间行数对账 |
| `qa_distribution` | 分类分布统计 |
| `qa_explore` | 异常钻取定位根因 |

---

## RAG 知识库

`schema_lookup` 工具背后是一套完整的检索增强生成（RAG）系统，让 Agent 按需获取表结构、字段含义、SQL 陷阱，而不是把所有知识塞进 prompt。

### 架构

```
schema_docs/ (4层数仓文档: ODS/DWD/DWS/ADS)
  │
  ▼ TextLoader + RecursiveCharacterTextSplitter (chunk=500, overlap=50)
  │
  ▼ DashScopeEmbeddings → ChromaDB (持久化)
  │
  ▼ VectorStore.get_retriever() (retrieval_k=5)
  │
  ▼ RagSummarizeService (LLM 基于检索结果生成回答)
  │
  ▼ schema_lookup 工具 → 返回给 Agent
```

### 特性
- **MD5 增量更新**: 文件内容未变则跳过，避免重复嵌入
- **死文件清理**: 自动对比 ChromaDB 元数据与磁盘文件，清理已删除文档
- **按源删除**: `delete_by_source()` 支持精确删除指定文件的嵌入向量
- **结构化文档**: 每个知识条目标注 ⚠️ SQL陷阱、🔗 关联关系、📝 示例查询

---

## 数仓分层

| 层 | 表数 | 说明 |
|----|------|------|
| ODS | 2 | 原始 CSV 映射 (poi_dim / user_travel_sequence) |
| DWD | 2 | 清洗: 去空、日期标准化、标签拆分分类、经纬度保留 |
| DWS | 3 | 聚合: 用户月度 / 景点季度 / 城市季度 |
| ADS | 3 | 应用: 游记画像 / Top50景点 / Top10城市 |

---

## 技术栈

| 类别 | 技术 |
|------|------|
| LLM | 通义千问 qwen3.7-max (阿里 MaaS, OpenAI 兼容协议) |
| Agent | LangChain create_agent + MemorySaver 对话记忆 |
| RAG | ChromaDB + LangChain Embeddings |
| 数仓 | PySpark on Hive, 4层分层架构 |
| 存储 | HDFS (Docker) + Hive Metastore |
| UI | Streamlit 流式输出 |
| 基础设施 | Docker (spark-master / namenode / hive-metastore) |
