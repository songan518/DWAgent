"""Agent 2 工具：景点搜索 + 距离计算 + 行程校验"""
import math
from langchain_core.tools import tool
from common.hive_connector import query


# ─── 6:4 打分 ────────────────────────────────────────────────

def _score_pois(pois: list) -> None:
    """原地修改，给每个 POI 加 score 字段。6:4 加权，负增长不扣分"""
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


# ─── Haversine ───────────────────────────────────────────────

def _haversine(lat1, lng1, lat2, lng2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ─── 距离聚类 ─────────────────────────────────────────────────

def cluster_pois(pois: list, days: int) -> dict:
    """贪心聚类：按 Haversine 距离分组"""
    if not pois or days <= 0:
        return {}
    valid = [p for p in pois
             if p.get("latitude") is not None and p.get("longitude") is not None
             and not (isinstance(p.get("latitude"), float) and math.isnan(p.get("latitude")))]
    if len(valid) < 2:
        return {0: [p["name"] for p in pois]}

    n = len(valid)
    clusters = {i: [valid[i]] for i in range(min(days, n))}
    centroids = {i: (valid[i]["latitude"], valid[i]["longitude"]) for i in range(min(days, n))}

    for i in range(min(days, n), n):
        p = valid[i]
        best_c, best_d = 0, float("inf")
        for c in range(days):
            d = _haversine(p["latitude"], p["longitude"],
                           centroids[c][0], centroids[c][1])
            if d < best_d:
                best_d, best_c = d, c
        clusters[best_c].append(p)
        lats = [x["latitude"] for x in clusters[best_c]]
        lngs = [x["longitude"] for x in clusters[best_c]]
        centroids[best_c] = (sum(lats) / len(lats), sum(lngs) / len(lngs))

    return {k: [p["name"] for p in v] for k, v in clusters.items()}


# ─── Tools ───────────────────────────────────────────────────

@tool
def search_pois(city: str, categories: str = "") -> str:
    """搜索景点池。返回 TOP 15 景点，含评分和统计。"""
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
        LIMIT 20
    """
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
        return "\n".join(lines)
    except Exception as e:
        return f"搜索失败: {str(e)[:300]}"


@tool
def calc_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> str:
    """计算两个坐标间的 Haversine 距离（km）。"""
    return f"距离: {_haversine(lat1, lng1, lat2, lng2):.1f}km"


@tool
def verify_itinerary(itinerary_text: str, poi_names: str,
                     total_days: int = 1) -> str:
    """校验行程。检查: 1)违规推荐 2)数据引用(历史+环比)。
    poi_names: 逗号分隔的允许景点名列表。"""
    allowed = set(n.strip() for n in poi_names.split(",") if n.strip())
    found = []
    violations = []
    table_lines = []

    for line in itinerary_text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            table_lines.append(line)
        for name in allowed:
            if name in line:
                found.append(name)
        if "未列出" in line or "不在列表" in line or "值得一去" in line:
            violations.append(line[:100])

    issues = []

    # 检查1: 违规推荐
    if violations:
        issues.append(f"违规推荐: {len(violations)}处列表外推荐")

    # 检查2: 数据引用 (3列表格: 景点|类型|推荐理由)
    reason_parts = []
    for line in table_lines:
        parts = line.split("|")
        if len(parts) >= 4:
            reason_parts.append(parts[3])  # 推荐理由是第4个字段
    all_reasons = " ".join(reason_parts)
    if "历史" not in all_reasons and "环比" not in all_reasons:
        issues.append("数据引用缺失: 需包含历史总访问和环比增长率")

    # 检查3: 1天距离仅在确实有问题时提示
    if total_days == 1:
        pass  # 不误报，由 LLM 自行判断

    if issues:
        return f"校验失败 ({len(issues)}项): {'; '.join(issues)}。请修正后重新生成。"
    return "PASS"


ITINERARY_TOOLS = [search_pois, calc_distance, verify_itinerary]


def parse_pois_for_cluster(pois_text: str) -> list:
    """从 search_pois 文本中提取含坐标的结构化数据, 用于距离聚类"""
    results = []
    for line in pois_text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        # "1. 故宫博物院 (39.9,116.4) (历史人文古迹) ★0.85 | ..."
        idx = line.find(". ")
        if idx < 0:
            continue
        rest = line[idx + 2:]
        # 提取坐标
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
        # 提取名称
        name = rest[:coord_match].strip() if coord_match > 0 else rest.split(" (")[0].strip()
        results.append({"name": name, "latitude": lat, "longitude": lng})
    return results
