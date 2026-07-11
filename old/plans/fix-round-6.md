# Fix Round 6: MAP() 语法修复 + ALL_CITIES 动态加载 + NoneType 防护

## 问题 1: 路线推荐"找不到匹配的景点"

**根因**: `CAST(COALESCE(MAX(h.partner_map), MAP()) AS STRING)` 中 `MAP()` 零参数在 Spark SQL 中非法。Spark 要求偶数个 key-value 参数推断类型。

**错误传播链**: Spark 报错 → hive_connector 抛 RuntimeError → _search_pois 吞异常返回 [] → recommend 显示"找不到"

**修复**: 去掉 MAP()，SQL 只取 visit_total_cnt + growth_pct + is_hot_rising。prompt 中加入数据来源说明（表名+字段），LLM 自行组织推荐理由。

## 问题 2: ALL_CITIES 只有 20 个城市

**根因**: 硬编码列表，实际 DWD 表中有 300+ 城市。

**修复**: 模块加载时 `SELECT DISTINCT city FROM dwd.dwd_poi_info` 动态获取，失败回退硬编码。

## 问题 3: SQL Agent NoneType strip 错误

**根因**: `hive_connector._query_via_docker` 中 `result.stdout.strip()` — subprocess stdout 可能为 None。

**修复**: `(result.stdout or "").strip()` / `(result.stderr or "").split()`，`_extract_sql` 加 `if not text: return ""`。

## 涉及文件
- `ai_modules/agent_2_itinerary/itinerary_chain.py` — SQL 去 MAP + ALL_CITIES 动态 + prompt 表来源说明
- `ai_modules/common/hive_connector.py` — stdout/stderr None 防护
- `ai_modules/agent_1_sql/sql_agent.py` — _extract_sql None 防护
