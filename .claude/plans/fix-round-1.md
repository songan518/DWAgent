# 第一轮修复计划

## 问题诊断

### 数据摸底结果
- **同行类型**：仅 4 种 — `Friend(s)`, `Family member(s)`, `Solo`, `Unrecorded`
- **景点分类**：`未分类` 10350 (43.6%) + `其他景点` 4561 (19.2%) = **63% 分类粗糙**
- **SQL 报错根因**：LLM 生成了不存在的列名 `user_cnt_growth_rate`（正确是 `visit_cnt_growth_rate`），且 docker exec 查询脚本有转义截断问题
- **按钮无效根因**：Gradio 6.x 中 `gr.Examples` 和 `gr.ChatInterface` 共存时有冲突，`gr.Tab` 内嵌套两个对话组件导致第一个失效

---

## 修复项

### 1. 标题对齐 — `app.py`
- 删除 `🏔️` emoji，改为纯文字 `旅游数据仓库 · AI 智能助手`

### 2. AI 查数 Tab — `app.py` + `sql_agent.py` + `hive_connector.py`

**2a. 界面修复**
- 删除 `gr.ChatInterface` 上方的 `gr.Examples` + 独立 `gr.Textbox`，只保留 `ChatInterface`
- 将示例问题移到 `ChatInterface` 的 `examples` 参数里，Gradio 6.x 支持 `gr.ChatInterface(examples=[...])` 参数自动生成可点击示例

**2b. SQL 生成修复**
- 更新 `build_vectorstore.py` 的 few-shot 示例，使用**真实列名**：
  - `visit_cnt_growth_rate`（不是 user_cnt_growth_rate）
  - `visit_trip_cnt`（城市表的访问次数列）
  - 重新构建 FAISS 索引
- 在 `sql_agent.py` 的 prompt 中加入**表字段速查表**，LLM 直接看到所有表的列名

**2c. 查询性能**
- `hive_connector.py` 当前每次查询都新启动 SparkSession（30s+），改为**复用全局 SparkSession**
- `hive_query_runner.py` 也改为复用模式

### 3. 路线推荐 Tab — `app.py` + `itinerary_chain.py`

**3a. 界面改造**
```
第一行: [🏙️ 目的地城市] [📅 天数]
第二行: [👥 出游类型] [🎯 景点类型]
```
- 出游类型下拉：`Friend(s) / Family member(s) / Solo / 不限`
- 景点类型下拉：`自然风光 / 历史人文古迹 / 文化场馆 / 主题游乐 / 都市休闲 / 乡村生态 / 都市地标 / 不限`
- `Unrecorded` 不放入出游类型选项（无实际筛选意义）

**3b. 无标签景点处理**
- 63% 的景点分类为 `未分类` 或 `其他景点`，检索时对这类景点**不做 category 过滤**，但在推荐结果中标注为"综合体验"

**3c. 功能边界**
- 明确告知用户：无地图数据，只能做**景点类型推荐 + 热度排序**，无法做真实路径规划
- 可选后续方案：接入开源地图 API（如 OSRM/Mapbox）获取景点间距离做排序

**3d. 按钮无响应修复**
- 检查 `itinerary_handler` 函数是否有未捕获异常
- 在函数入口加 `gr.Info("正在生成行程...")` 提示

### 4. 质量报告 Tab — `quality_graph.py`

**4a. 按钮无响应修复**
- 可能是 LLM 调用时 encoding 报错被 Gradio 吞了
- `generate_report` 函数中 LLM 调用加 try/except，失败时直接输出数据摘要
- 报告输出前做 encoding 清理（移除 Windows GBK 无法编码的字符）

### 5. 全局性能 — `hive_connector.py`

- 当前每个查询都启动新 SparkSession → 改为单例复用
- docker exec 方式已通过 base64 编码解决转义问题

---

## 涉及修改的文件

| 文件 | 修改内容 |
|------|----------|
| `app.py` | 标题去 emoji、AI查数界面简化为单一 ChatInterface + examples、路线推荐双行选择、质量报告错误处理 |
| `agent_1_sql/build_vectorstore.py` | few-shot 示例用真实列名 |
| `agent_1_sql/sql_agent.py` | prompt 加字段速查表 |
| `agent_2_itinerary/itinerary_chain.py` | 分离出游类型/景点类型、无标签处理、异常处理 |
| `agent_3_quality/quality_graph.py` | generate_report 加 encoding 保护 + try/except |
| `common/hive_connector.py` | SparkSession 复用 |
| `common/hive_query_runner.py` | SparkSession 复用（容器内） |
| `common/llm_client.py` | embedding 模型改为 `text-embedding-v4` |

---

## 验证

1. AI 查数：点击示例问题 → 自动填入 → 返回正确 SQL 和结果
2. AI 查数：输入"2021年Q3热度上升的景点" → `visit_cnt_growth_rate` 列名正确
3. 路线推荐：选北京+Friend(s)+历史人文古迹 → 返回包含故宫等景点的推荐
4. 质量报告：点击"开始检查"→ 5 秒内显示报告
5. 性能：连续问 3 个问题，每个在 10 秒内返回（复用 SparkSession 后）
