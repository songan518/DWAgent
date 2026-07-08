"""Agent 1 工具：SQL 查询 + 表探索"""
import pandas as pd
from langchain_core.tools import tool

from common.hive_connector import query

# ─── 表结构速查 ──────────────────────────────────────────────

_TABLE_INFO = {
    "ads.ads_user_portrait": "游记画像: blog_id, total_trips, total_spots, favorite_city(array), favorite_category(array), favorite_partner(array)",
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


# ─── 行程规划 Tool ──────────────────────────────────────────

from agent_2_itinerary.tools import search_pois as _search_pois_func
from agent_2_itinerary.tools import verify_itinerary as _verify_func
from agent_3_quality.tools import run_quality_check
from common.llm_client import get_llm as _get_llm
import re as _re


@tool
def search_pois(city: str, categories: str = "") -> str:
    """搜索指定城市的景点池。返回 TOP 15 景点,含历史总访问、环比增长率、综合评分。
    当用户询问"推荐路线"或"规划行程"时,先用此工具获取景点列表,再用 generate_itinerary 生成行程。
    参数: city=城市名(如"北京"), categories=偏好类型(逗号分隔,如"文化场馆,自然风光",留空=不限)"""
    return _search_pois_func.invoke({"city": city, "categories": categories})


@tool
def generate_itinerary(city: str, days: int, partner_label: str,
                        categories: list[str]) -> str:
    """根据城市、天数、出游类型和偏好景点类别,生成完整的每日行程规划。

    适用场景:
    - 用户问"帮我规划XX城市N日游"
    - 用户问"推荐XX城市的路线"
    - 用户问"XX城市怎么玩"

    参数:
    - city: 城市名,如"北京"、"上海"
    - days: 游玩天数,1-7
    - partner_label: 出游类型,"不限"/"独自出游"/"双人/结伴"/"家庭/多人"
    - categories: 偏好的景点类别列表,如["主题游乐","都市休闲"],留空=不限

    返回 Markdown 格式的行程表格。先调用 search_pois 获取景点池,再调用此工具生成行程。
    """
    cat_text = ", ".join(categories) if categories else "不限"

    # 质量检查
    degrade = ""
    try:
        qr = run_quality_check("dws")
        if qr.startswith("FAIL"):
            degrade = "\n⚠️ 热度数据暂时不可用,已降级为仅基于分类和地理位置推荐。"
    except Exception:
        pass

    # 搜索景点
    pois_text = _search_pois_func.invoke({"city": city,
                                           "categories": cat_text if cat_text != "不限" else ""})
    if not pois_text or "没有找到" in pois_text:
        return f"在 {city} 没有找到匹配的景点(偏好: {cat_text})。"

    # 提取景点名用于校验
    poi_names = []
    for line in pois_text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        idx = line.find(". ")
        if idx < 0:
            continue
        rest = line[idx + 2:]
        paren = rest.find(" (")
        if paren > 0:
            poi_names.append(rest[:paren].strip())
    poi_names_str = ", ".join(poi_names)

    # LLM 生成行程
    system_prompt = """你是旅游数据仓库的行程规划助手。基于景点池为游客生成行程。

输出格式(3列表格):
## Day N: 主题
| 景点 | 类型 | 推荐理由 |
|------|------|----------|
| 【景点名】| 【类型】| 【历史总访问X人次，环比Y%——来自dws.dws_attraction_travel_quarter表】|

规则:
- 每天2-3个景点,全部来自景点池
- 禁止推荐列表外景点
- 推荐理由只能引用景点池中提供的数据(历史访问人次、环比增长率),禁止编造地理位置或感受性文字
- 出游类型英文转中文: Solo=独自出游, Friend(s)=双人/结伴, Family member(s)=家庭/多人"""

    prompt = f"""{system_prompt}

出游类型: {partner_label}
目的地: {city} | 天数: {days}天 | 偏好: {cat_text}
{degrade}

景点池:
{pois_text}"""

    llm = _get_llm(temperature=0.7)
    itinerary = llm.invoke(prompt).content

    # 校验修正循环
    prev = itinerary
    for _ in range(3):
        v = _verify_func.invoke({"itinerary_text": itinerary,
                                  "poi_names": poi_names_str,
                                  "total_days": days})
        if v == "PASS":
            break
        fix_prompt = f"""你的上版行程校验未通过。请根据反馈修改:

**校验问题**: {v}

**原行程**:
{itinerary}

请只修改有问题的部分,其他部分保持不变。重新输出完整行程。"""
        itinerary = llm.invoke(fix_prompt).content
        if itinerary.strip() == prev.strip():
            break
        prev = itinerary

    header = f"## {city} {days}日游\n\n出游类型: {partner_label} | 偏好: {cat_text}{degrade}\n\n---\n\n"
    return header + itinerary


# ─── 工具列表 ──────────────────────────────────────────────────

SQL_TOOLS = [run_query, describe_table, explore_table, search_pois, generate_itinerary]
