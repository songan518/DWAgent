# Fix Round 4: 路线推荐增强 + UI 修复

## 改动内容

1. **AI查数滚动条**: CSS 增加 `.chatbot > div, .messages, .bubble-wrap` 选择器
2. **经纬度入 DWD**: 修改 DWD DDL 加 latitude/longitude 列，ETL 透传坐标，重跑 DWD POI ETL
3. **首次生成提示**: itinerary_handler 改为 generator，先 yield 等待提示
4. **推荐理由增强**: 原"推荐理由"→"景点简介"，新增数仓数据论证的"推荐理由"列
5. **删除质量报告 Tab**: 移除 Tab 3 UI，代码保留

## 涉及文件
- `ai_modules/app.py`
- `ai_modules/agent_2_itinerary/itinerary_chain.py`
- `sql/03_dwd_tables.sql`
- `etl/02_dwd/01_dwd_poi_info.py`
- `etl/run_all_etl.py`
