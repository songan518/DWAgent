# Fix Round 5: Prompt 重构 — 防幻觉 + 格式强制执行

## 问题

LLM（qwen-max）忽略了防幻觉规则和 4 列表格格式要求，仍然推荐列表外景点。

## 根因

1. prompt 中防幻觉约束埋在中间位置
2. 故宫示例误导 LLM（故宫可能不在查询结果中）
3. 格式要求在长 prompt 底部，LLM 容易忽略

## 修复

1. 硬约束前置（⚠️ 关键约束放 prompt 第一段）
2. 移除"故宫"示例，改为 `【景点名】` 占位符
3. 格式要求和列说明合并精简
4. int(visit_cnt) 加 NaN 安全处理

## 涉及文件
- `ai_modules/agent_2_itinerary/itinerary_chain.py` — `_generate_itinerary` 方法
