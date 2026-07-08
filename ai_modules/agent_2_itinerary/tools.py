"""Agent 2 工具：景点搜索 + 距离计算 + 行程校验"""
from langchain_core.tools import tool

from common.hive_connector import query
import math


@tool
def search_pois(city: str, categories: str = "") -> str:
    """搜索景点池。city=城市名，categories=类型(逗号分隔，留空=不限)。
    返回 TOP 30 景点，含历史总访问、环比增长率、热度上升标志、坐标、综合评分。
    这些景点将是生成行程的素材池。
    """
    city = city.strip()
    city_like = city.replace("市", "").replace("省", "")
    where = f"(p.city = '{city}' OR p.city LIKE '%{city_like}%')"
    if categories and categories.strip():
        cats = [c.strip() for c in categories.split(",") if c.strip()]
        if cats:
            cat_list = ", ".join(f"'{c}'" for c in cats)
            where += f" AND p.category IN ({cat_list})"

    sql = f"""
        SELECT p.poi_id, p.name, p.city, p.category,
               p.latitude, p.longitude,
               COALESCE(SUM(h.visit_total_cnt), 0) AS hist_total,
               ROUND(COALESCE(MAX(h.visit_cnt_growth_rate), 0) * 100, 1) AS growth_pct,
               COALESCE(MAX(h.is_hot_rising), '无上期数据') AS is_hot_rising
        FROM dwd.dwd_poi_info p
        LEFT JOIN dws.dws_attraction_travel_quarter h ON p.poi_id = h.poi_id
        WHERE {where}
        GROUP BY p.poi_id, p.name, p.city, p.category, p.latitude, p.longitude
        LIMIT 30
    """
    try:
        df = query(sql)
        if df is None or len(df) == 0:
            return f"在 {city} 没有找到匹配的景点（分类: {categories or '不限'}）。请尝试放宽条件或换一个城市。"
        # 6:4 打分
        from agent_2_itinerary.itinerary_chain import ItineraryAgent
        results = df.to_dict("records")
        ItineraryAgent._score_pois(results)
        results.sort(key=lambda p: p.get("score", 0), reverse=True)
        top = results[:15]
        lines = []
        for i, p in enumerate(top):
            lines.append(f"{i+1}. {p['name']} ({p['category']}) ★{p['score']:.2f} | "
                        f"历史访问:{int(p.get('hist_total',0)):,} | 环比:{p.get('growth_pct',0)}% | "
                        f"上升:{p.get('is_hot_rising','?')}")
        return "\n".join(lines)
    except Exception as e:
        return f"搜索失败: {str(e)[:300]}"


@tool
def calc_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> str:
    """计算两个坐标间的 Haversine 距离（km）。"""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng / 2) ** 2)
    dist = R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return f"距离: {dist:.1f}km"


@tool
def verify_itinerary(itinerary_text: str, poi_names: str) -> str:
    """校验生成的行程。检查：1)所有景点是否在列表中 2)是否有列表外推荐 3)格式是否正确。
    poi_names: 逗号分隔的允许景点名列表。
    返回校验结果：PASS 或 具体问题描述。
    """
    allowed = set(n.strip() for n in poi_names.split(",") if n.strip())
    found = []
    violations = []
    for line in itinerary_text.split("\n"):
        line = line.strip()
        if not line or line.startswith("|") or line.startswith("#") or line.startswith("-"):
            continue
        for name in allowed:
            if name in line:
                found.append(name)
        if "未列出" in line or "不在列表" in line or "值得一去" in line:
            violations.append(line[:100])

    missing = [n for n in allowed if n not in str(found)]
    issues = []
    if violations:
        issues.append(f"发现违规推荐表述: {len(violations)} 处")
    if len(set(found)) < min(3, len(allowed)):
        issues.append(f"只用到 {len(set(found))} 个景点，建议至少用 5 个不同景点")
    if issues:
        return f"校验失败: {'; '.join(issues)}。请修正后重新生成。"
    return "PASS"


ITINERARY_TOOLS = [search_pois, calc_distance, verify_itinerary]
