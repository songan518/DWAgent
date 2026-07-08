"""Agent 1 工具：SQL 查询 + 表探索"""
import pandas as pd
from langchain_core.tools import tool

from common.hive_connector import query

# ─── 表结构速查 ──────────────────────────────────────────────

_TABLE_INFO = {
    "ads.ads_user_portrait": "用户画像: blog_id, total_trips, total_spots, favorite_city(array), favorite_category(array), favorite_partner(array), user_level(高频/中频/低频), user_status(活跃/流失)",
    "ads.ads_top50_attractions_last_year": "景点Top50: year_quarter, poi_id, name, city, category, visit_total_cnt, top_partner(array), rank, is_hot_rising, visit_cnt_growth_rate",
    "ads.ads_city_top10_last_year": "城市Top10: year_quarter, city, visit_trip_cnt, unique_attraction_cnt, top_partner(array), rank, is_hot_rising",
    "dwd.dwd_poi_info": "景点明细: poi_id, name, city, label(array), category(主题游乐/文化场馆/历史人文古迹/都市地标/都市休闲/乡村生态/自然风光/未分类/其他景点), latitude, longitude",
    "dwd.dwd_user_travel_sequence_info": "用户出行明细: blog_id, trip_id, travel_date, travel_year, travel_month, travel_partners, poi_id",
    "dws.dws_user_travel_month": "用户月度宽表: blog_id, trip_total_cnt, total_spot_cnt, city_visit_map(map), category_visit_map(map), partner_visit_map(map), first_trip_date, last_trip_date",
    "dws.dws_attraction_travel_quarter": "景点季度热度: poi_id, name, city, category, visit_total_cnt, partner_map(map), visit_cnt_growth_rate, is_hot_rising, travel_year, travel_quarter",
    "dws.dws_city_travel_quarter": "城市季度热度: city, visit_trip_cnt, unique_attraction_cnt, partner_map(map), visit_cnt_growth_rate, is_hot_rising, travel_year, travel_quarter",
}


@tool
def run_query(sql: str) -> str:
    """执行 Hive SQL 查询并返回结果。
    返回 CSV 格式的查询结果（最多 200 行）。
    如果结果为空，会返回"查询无数据"，此时应考虑放宽 WHERE 条件。
    如果 SQL 执行报错，会返回错误信息，应分析错误并重写 SQL。
    注意：数据时间范围为 2011-2021 年，ads 表仅 2021 年 Q1-Q4。
    """
    if not sql or not sql.strip():
        return "错误: SQL 为空"
    try:
        df = query(sql)
        if df is None or len(df) == 0:
            return "查询无数据。请检查：1)条件是否正确 2)表名是否存在 3)是否超出数据时间范围"
        if len(df) > 200:
            return (f"查询返回 {len(df)} 行（超过200行，仅显示前200行）:\n" +
                    df.head(200).to_csv(index=False))
        return df.to_csv(index=False)
    except Exception as e:
        return f"SQL 执行错误: {str(e)[:500]}\n请分析错误并重写 SQL。"


@tool
def describe_table(table_name: str) -> str:
    """查看表结构。输入表名（如 'dwd.dwd_poi_info'），返回字段列表和说明。
    也支持模糊匹配：输入 'ads' 列出所有 ads 层表。
    """
    table_name = table_name.strip().lower()
    matches = []
    for full_name, desc in _TABLE_INFO.items():
        if table_name in full_name.lower():
            matches.append(f"  {full_name}: {desc}")
    if matches:
        return "\n".join(matches)
    # 模糊列出层
    layer_tables = {}
    for full_name, desc in _TABLE_INFO.items():
        if table_name in full_name.lower():
            layer_tables[full_name] = desc
    if layer_tables:
        return "\n".join(f"  {k}: {v}" for k, v in layer_tables.items())
    return f"未找到匹配 '{table_name}' 的表。可用表: {', '.join(_TABLE_INFO.keys())}"


@tool
def explore_table(table_name: str) -> str:
    """快速探查表：查看行数、示例数据（前3行）。
    在写正式查询前应先探查，了解数据规模和实际内容。
    输入完整表名如 'ads.ads_city_top10_last_year'。
    """
    table_name = table_name.strip()
    info = _TABLE_INFO.get(table_name)
    if not info:
        return f"未知表 {table_name}。可用: {', '.join(_TABLE_INFO.keys())}"
    try:
        cnt_df = query(f"SELECT COUNT(*) AS cnt FROM {table_name}")
        cnt = int(cnt_df["cnt"].values[0])
        sample_df = query(f"SELECT * FROM {table_name} LIMIT 3")
        sample = sample_df.to_csv(index=False)
        return f"表 {table_name}\n总行数: {cnt}\n字段: {info}\n示例(前3行):\n{sample}"
    except Exception as e:
        return f"探查失败: {str(e)[:300]}"


# ─── 工具列表 ──────────────────────────────────────────────────

SQL_TOOLS = [run_query, describe_table, explore_table]
