"""Agent 工具：数据查询 + 行程规划"""
import math as _math
from langchain_core.tools import tool

from common.hive_connector import query
from common.llm_client import get_llm as _get_llm
from utils.logger_handler import logger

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


# ─── 数据查询 ────────────────────────────────────────────────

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
    logger.info(f"[run_query] 执行SQL: {sql[:200]}")
    try:
        df = query(sql)
        if df is None or len(df) == 0:
            return "查询无数据。请检查：1)条件是否正确 2)表名是否存在 3)是否超出数据时间范围"
        if len(df) > 200:
            logger.info(f"[run_query] 返回 {len(df)} 行（截断为前200行）")
            return (f"查询返回 {len(df)} 行（超过200行，仅显示前200行）:\n" +
                    df.head(200).to_csv(index=False))
        logger.info(f"[run_query] 返回 {len(df)} 行")
        return df.to_csv(index=False)
    except Exception as e:
        logger.error(f"[run_query] SQL执行错误: {str(e)[:200]}")
        return f"SQL 执行错误: {str(e)[:500]}\n请分析错误并重写 SQL。"


@tool
def describe_table(table_name: str) -> str:
    """查看表结构。输入表名（如 'dwd.dwd_poi_info'），返回字段列表和说明，同时返回前3行样本数据。
    也支持模糊匹配：输入 'ads' 列出所有 ads 层表（模糊匹配时不返回样本数据）。
    """
    table_name = table_name.strip().lower()
    logger.info(f"[describe_table] 查询表: {table_name}")

    # 收集匹配的表
    exact_matches = []
    fuzzy_matches = []
    for full_name, desc in _TABLE_INFO.items():
        if table_name == full_name.lower():
            exact_matches.append((full_name, desc))
        elif table_name in full_name.lower():
            fuzzy_matches.append((full_name, desc))

    matches = exact_matches + fuzzy_matches

    if not matches:
        return f"未找到匹配 '{table_name}' 的表。可用表: {', '.join(_TABLE_INFO.keys())}"

    lines = []
    for full_name, desc in matches:
        lines.append(f"  {full_name}: {desc}")

        # 精确匹配或唯一匹配时，返回样本数据
        if len(matches) == 1:
            try:
                cnt_df = query(f"SELECT COUNT(*) AS cnt FROM {full_name}")
                cnt = int(cnt_df["cnt"].values[0])
                sample_df = query(f"SELECT * FROM {full_name} LIMIT 3")
                sample = sample_df.to_csv(index=False)
                lines.append(f"  总行数: {cnt}")
                lines.append(f"  示例(前3行):\n{sample}")
            except Exception as e:
                lines.append(f"  (样本数据获取失败: {str(e)[:100]})")

    return "\n".join(lines)


# ─── 行程规划辅助函数 ────────────────────────────────────────

def _score_pois(pois: list) -> None:
    """6:4 加权打分：历史总人次(60%) + 环比增长率(40%)，负增长不扣分"""
    if not pois:
        return
    hist_max = max((p.get("hist_total", 0) or 0) for p in pois)
    growth_vals = [max((p.get("growth_pct", 0) or 0), 0) for p in pois]
    growth_max = max(growth_vals) if growth_vals else 1
    for p in pois:
        hist = (p.get("hist_total") or 0)
        growth = max((p.get("growth_pct") or 0), 0)
        hist_norm = hist / hist_max if hist_max > 0 else 0
        growth_norm = growth / growth_max if growth_max > 0 else 0
        p["score"] = round(0.6 * hist_norm + 0.4 * growth_norm, 3)
        p["hist_total"] = int(hist)
        p["growth_pct"] = float(growth)


def _haversine(lat1, lng1, lat2, lng2):
    """Haversine 距离 (km)"""
    R = 6371.0
    dlat = _math.radians(lat2 - lat1)
    dlng = _math.radians(lng2 - lng1)
    a = (_math.sin(dlat / 2) ** 2 +
         _math.cos(_math.radians(lat1)) * _math.cos(_math.radians(lat2)) *
         _math.sin(dlng / 2) ** 2)
    return R * 2 * _math.atan2(_math.sqrt(a), _math.sqrt(1 - a))


def _cluster_pois(pois: list, days: int) -> dict:
    """贪心聚类：按 Haversine 距离分组，返回 {day_index: [name, ...]}"""
    if not pois or days <= 0:
        return {}
    valid = [p for p in pois
             if p.get("latitude") is not None and p.get("longitude") is not None
             and not (isinstance(p.get("latitude"), float) and _math.isnan(p.get("latitude")))]
    if len(valid) < 2:
        return {0: [p["name"] for p in pois]}
    n = len(valid)
    clusters = {i: [valid[i]] for i in range(min(days, n))}
    centroids = {i: (valid[i]["latitude"], valid[i]["longitude"]) for i in range(min(days, n))}
    for i in range(min(days, n), n):
        p = valid[i]
        best_c, best_d = 0, float("inf")
        for c in range(days):
            d = _haversine(p["latitude"], p["longitude"], centroids[c][0], centroids[c][1])
            if d < best_d:
                best_d, best_c = d, c
        clusters[best_c].append(p)
        lats = [x["latitude"] for x in clusters[best_c]]
        lngs = [x["longitude"] for x in clusters[best_c]]
        centroids[best_c] = (sum(lats) / len(lats), sum(lngs) / len(lngs))
    return {k: [p["name"] for p in v] for k, v in clusters.items()}


def _parse_pois_for_cluster(pois_text: str) -> list:
    """从 search_pois 文本提取含坐标的结构化数据，用于距离聚类"""
    results = []
    for line in pois_text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        idx = line.find(". ")
        if idx < 0:
            continue
        rest = line[idx + 2:]
        coord_match = rest.find("(")
        coord_end = rest.find(") ")
        if coord_match >= 0 and coord_end > coord_match:
            coord_str = rest[coord_match + 1:coord_end]
            try:
                parts = coord_str.split(",")
                lat = float(parts[0])
                lng = float(parts[1])
            except (ValueError, IndexError):
                lat, lng = None, None
        else:
            lat, lng = None, None
        name = rest[:coord_match].strip() if coord_match > 0 else rest.split(" (")[0].strip()
        results.append({"name": name, "latitude": lat, "longitude": lng})
    return results


# ─── 行程规划内部函数 ────────────────────────────────────────

@tool
def _search_pois_raw(city: str, categories: str = "") -> str:
    """搜索景点池。返回 TOP 15 景点，含坐标、评分和统计数据。"""
    city = city.strip()
    city_like = city.replace("市", "").replace("省", "")
    where = f"(p.city = '{city}' OR p.city LIKE '%{city_like}%')"
    if categories and categories.strip():
        cats = [c.strip() for c in categories.split(",") if c.strip()]
        if cats:
            cat_list = ", ".join(f"'{c}'" for c in cats)
            where += f" AND p.category IN ({cat_list})"
    sql = f"""
        SELECT p.poi_id, p.name, p.city, p.category, p.latitude, p.longitude,
               COALESCE(SUM(h.visit_total_cnt), 0) AS hist_total,
               ROUND(COALESCE(MAX(h.visit_cnt_growth_rate), 0) * 100, 1) AS growth_pct,
               COALESCE(MAX(h.is_hot_rising), '无上期数据') AS is_hot_rising
        FROM dwd.dwd_poi_info p
        LEFT JOIN dws.dws_attraction_travel_quarter h ON p.poi_id = h.poi_id
        WHERE {where}
        GROUP BY p.poi_id, p.name, p.city, p.category, p.latitude, p.longitude
        LIMIT 20
    """
    logger.info(f"[search_pois] 搜索: city={city}, categories={categories or '不限'}")
    try:
        df = query(sql)
        if df is None or len(df) == 0:
            return f"在 {city} 没有找到匹配的景点（分类: {categories or '不限'}）。"
        results = df.to_dict("records")
        _score_pois(results)
        results.sort(key=lambda p: p.get("score", 0), reverse=True)
        top = results[:15]
        lines = []
        for i, p in enumerate(top):
            lat = p.get("latitude")
            lng = p.get("longitude")
            coord = f"({lat},{lng})" if lat is not None and lng is not None else "(无坐标)"
            lines.append(f"{i+1}. {p['name']} {coord} ({p['category']}) ★{p['score']:.2f} | "
                        f"历史访问:{int(p.get('hist_total',0)):,} | 环比:{p.get('growth_pct',0)}% | "
                        f"上升:{p.get('is_hot_rising','?')}")
        logger.info(f"[search_pois] 找到 {len(top)} 个景点")
        return "\n".join(lines)
    except Exception as e:
        logger.error(f"[search_pois] 搜索失败: {str(e)[:200]}")
        return f"搜索失败: {str(e)[:300]}"


# ─── 行程规划 ────────────────────────────────────────────────

@tool
def search_pois(city: str, categories: str = "") -> str:
    """搜索指定城市的景点池。返回 TOP 15 景点,含坐标、历史总访问、环比增长率、综合评分。
    当用户询问"推荐路线"或"规划行程"时,先用此工具获取景点列表,再用 generate_itinerary 生成行程。
    参数: city=城市名(如"北京"), categories=偏好类型(逗号分隔,如"文化场馆,自然风光",留空=不限)"""
    return _search_pois_raw.invoke({"city": city, "categories": categories})


@tool
def generate_itinerary(city: str, days: int, partner_label: str,
                        categories: str = "") -> str:
    """根据城市、天数、出游类型和偏好景点类别,生成完整的每日行程规划。

    适用场景:
    - 用户问"帮我规划XX城市N日游"
    - 用户问"推荐XX城市的路线"
    - 用户问"XX城市怎么玩"

    参数:
    - city: 城市名,如"北京"、"上海"
    - days: 游玩天数,1-7
    - partner_label: 出游类型,"不限"/"独自出游"/"双人/结伴"/"家庭/多人"
    - categories: 偏好的景点类别,逗号分隔如"主题游乐,都市休闲",留空=不限

    返回 Markdown 格式的行程表格。先调用 search_pois 获取景点池,再调用此工具生成行程。
    """
    logger.info(f"[generate_itinerary] city={city}, days={days}, partner={partner_label}, categories={categories or '不限'}")

    # 搜索景点池
    pois_text = _search_pois_raw.invoke({"city": city,
                                          "categories": categories if categories else ""})
    if not pois_text or "没有找到" in pois_text:
        return f"在 {city} 没有找到匹配的景点（偏好: {categories or '不限'}）。"

    # 距离聚类 (多天行程时启用)
    cluster_info = ""
    if days > 1:
        structured = _parse_pois_for_cluster(pois_text)
        if structured:
            clusters = _cluster_pois(structured, days)
            lines = []
            for day_idx in sorted(clusters.keys()):
                names = " → ".join(clusters[day_idx])
                lines.append(f"  Day {day_idx + 1} 建议: {names}")
            if lines:
                cluster_info = "\n**距离聚类建议(基于景点坐标,优先采纳):**\n" + "\n".join(lines)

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
- 推荐理由只能引用景点池中的数据,禁止编造地理位置或感受性文字
- 出游类型英文转中文: Solo=独自出游, Friend(s)=双人/结伴, Family member(s)=家庭/多人
- 优先参考距离聚类建议,把相邻景点放在同一天"""

    prompt = f"""{system_prompt}

出游类型: {partner_label}
目的地: {city} | 天数: {days}天 | 偏好: {categories or '不限'}

景点池:
{pois_text}
{cluster_info}"""

    llm = _get_llm(temperature=0.7)
    itinerary = llm.invoke(prompt).content

    header = f"## {city} {days}日游\n\n出游类型: {partner_label} | 偏好: {categories or '不限'}\n\n---\n\n"
    logger.info(f"[generate_itinerary] 行程生成完成")
    return header + itinerary


# ─── 工具列表 ──────────────────────────────────────────────────

AGENT_TOOLS = [run_query, describe_table, search_pois, generate_itinerary]
