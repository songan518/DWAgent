# 第二轮修复计划

## 诊断结果

| 问题 | 根因 |
|------|------|
| AI 查数慢+报错 | text-embedding-v4 免费额度耗尽(403)，RAG 检索失败。docker exec 每次启动 SparkSession |
| 聊天框太小 | Chatbot height=500 对全屏来说太矮 |
| 路线推荐/质量报告点击无反应 | 底层 embedding 调用失败，Gradio 吞了异常，用户看不到任何反馈 |

text-embedding-v2 仍有额度，需回退。

---

## 修复项

### 1. Embedding 模型回退 — `llm_client.py`
- `text-embedding-v4` → `text-embedding-v2`（1536维，有额度）
- 重建两个 FAISS 索引

### 2. AI 查数速度优化 — `hive_connector.py` + `hive_query_runner.py`
- 容器内 SparkSession 通过**文件锁 + 后台驻留**保持存活，避免每次 docker exec 冷启动
- 方案：在 spark-master 容器内启动一个轻量 HTTP 服务（Flask），接收 SQL → 返回 JSON
- 宿主机通过 `requests.post('http://localhost:8765/query', json={'sql': '...'})` 调用
- 这样 SparkSession 只需初始化一次

### 3. 聊天框扩大 — `app.py`
- Chatbot height: 500 → 650
- 整体 max-width: 1100px → 1400px

### 4. 按钮无响应修复 — `app.py` + `quality_graph.py` + `itinerary_chain.py`
- 所有 handler 函数添加 loading 指示器
- Gradio 6.x 中 `gr.Button.click()` 返回后自动显示结果，异常时需显式处理
- 方案：用 `gr.Progress()` 或函数内 `yield`/`gr.Info` 提示进度
- 关键修复：handler 函数增加 try/except，将所有异常转为可读字符串返回
- 质量报告的 LangGraph 调用加上 `gr.Progress` 回调

### 5. 路线推荐功能降级 — `itinerary_chain.py`
- 由于无地图数据，无法做真实路径规划
- 降级为：基于语义搜索 + 热度排序 + LLM 推荐生成
- 在界面上标注"基于景点分类和热度排序，未考虑实际距离"

---

## 涉及文件

| 文件 | 修改 |
|------|------|
| `llm_client.py` | embedding model → text-embedding-v2 |
| `hive_connector.py` | 新增 HTTP 查询模式（调用容器内 Flask 服务） |
| `common/query_server.py` | **新增**：容器内 Flask HTTP 服务，复用 SparkSession |
| `app.py` | 聊天框加大、按钮加 loading、异常处理 |
| `quality_graph.py` | LLM 调用加异常保护（已部分完成） |
| `itinerary_chain.py` | `_retrieve_pois` 加 embedding 失败的 fallback 到关键词匹配 |

---

## 验证

1. AI 查数：点击示例问题 → 10 秒内返回正确结果
2. 聊天框：浏览器全屏时占足够高度
3. 路线推荐：选"北京+3天+不限+历史人文古迹" → 点击后出现加载动画 → 返回推荐列表
4. 质量报告：点击开始检查 → 加载动画 → 报告显示
