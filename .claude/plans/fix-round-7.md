# Fix Round 7: Agent 2 (Workflow) 问题盘点与修复

## 代码现状

```
recommend(params)
  → run_quality_check("dws")        ← 质量前置
  → search_pois                     ← SQL搜索 + 6:4打分
  → LLM 生成行程
  → verify_itinerary                ← 3项规则检查
      ├── PASS → 输出
      └── FAIL → fix_itinerary → 重试(≤3次)
```

---

## 问题清单

### P0 — 影响结果正确性

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| 1 | **距离聚类从未生效** | `workflow.py:97` | `cluster_info` 参数硬编码为空字符串 `""`，景点按热度排序但不按距离分组，同日可能出现长城+故宫的跨城路线 |
| 2 | **calc_distance 工具被导入但从未调用** | `workflow.py:10` | 距离优化功能存在但完全没接入 |
| 3 | **verify 的"类型匹配检查"是空壳** | `tools.py:109-110` | 注释写"暂由 LLM 自行检查"，实际上没有任何校验逻辑 |

### P1 — 影响稳定性

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| 4 | **poi_names_list 解析脆弱** | `workflow.py:101-103` | 依赖 `"1. name (cat)"` 格式做字符串切割提取景点名，如果 search_pois 输出格式变化就会失败 |
| 5 | **fix_itinerary 无循环保护** | `workflow.py:105` | 虽然有 `for attempt in range(3)`，但如果 LLM 每次返回相同结果或 verify 每次都 FAIL，会白白浪费 3 轮 LLM 调用 |
| 6 | **6:4 打分逻辑跨文件耦合** | `tools.py:40-42` | `search_pois` 通过运行时 `import` 调用 `itinerary_chain.ItineraryAgent._score_pois`，文件重命名就会挂 |

### P2 — 影响用户体验

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| 7 | **无流式输出** | `workflow.py:70` | 用户等 30-60s 看一个空白页面，没有任何中间反馈 |
| 8 | **1 天行程总是弹提示** | `tools.py:112-113` | 即使景点都在市区（距离 <5km），也提示"距离跨度大"，属于误报 |
| 9 | **SQL 搜索浪费** | `tools.py:33` | LIMIT 30 但只取 TOP 15 进 LLM，多查了 50%的数据 |

### P3 — 代码质量

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| 10 | **`_last_pois` 定义从未使用** | `workflow.py:68` | 死代码 |
| 11 | **质量检查每次重复执行** | `workflow.py:77-82` | 同一会话内多次生成行程时重复检查，浪费 5-10s |

---

## 建议修复顺序

1. **先修 P0**（距离聚类 + 类型匹配）→ 保证输出质量
2. **再修 P1**（解析稳定性 + 打分解耦）→ 保证代码健壮
3. **最后修 P2**（流式输出 + 1天误报）→ 改善体验
4. P3 顺手修

---

## 涉及文件
- `ai_modules/agent_2_itinerary/workflow.py` — 主流程
- `ai_modules/agent_2_itinerary/tools.py` — 工具函数
