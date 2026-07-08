"""
Agent 2: 智能旅游路线推荐（SQL 关键词搜索 + 数仓数据增强 + LLM 生成）
"""
import sys
import math
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from common.llm_client import get_llm
from common.hive_connector import query

# 出游类型一级标签（UI 显示顺序）
PARTNER_LABELS = ["不限", "独自出游", "双人/结伴", "家庭/多人"]

# 二级标签：一级 → [二级选项]
PARTNER_SUB = {
    "双人/结伴": ["朋友结伴", "情侣出游", "其他"],
    "家庭/多人": ["亲子家庭", "项目团建", "其他"],
}

# 一级标签 → 数据值
PARTNER_MAP = {
    "独自出游": "Solo",
    "双人/结伴": "Friend(s)",
    "家庭/多人": "Family member(s)",
}

CATEGORY_TYPES = [
    "不限", "自然风光", "历史人文古迹", "文化场馆",
    "主题游乐", "都市休闲", "乡村生态", "都市地标",
]

# 启动时从数仓动态加载城市列表（失败时回退到硬编码）
def _load_cities():
    try:
        df = query("SELECT DISTINCT city FROM dwd.dwd_poi_info ORDER BY city")
        cities = df["city"].dropna().tolist()
        if cities:
            return cities
    except Exception:
        pass
    return ["北京市", "上海市", "广州市", "深圳市", "杭州市", "南京市", "成都市",
            "重庆市", "武汉市", "西安市", "苏州市", "厦门市", "三亚市",
            "大理白族自治州", "丽江市", "桂林市", "昆明市", "长沙市", "青岛市", "天津市"]

ALL_CITIES = _load_cities()


class ItineraryAgent:

    def __init__(self):
        self.llm = get_llm(temperature=0.7)

    def recommend(self, city: str, days: int, partner_label: str,
                  partner_sub: str, categories: list[str]) -> str:
        # 一级标签 → 数据值（SQL 过滤用，Friend(s)/Family/Solo 或 None）
        partner_type = PARTNER_MAP.get(partner_label, None)

        # 二级标签 → 仅用于 LLM 上下文
        sub_context = ""
        if partner_sub and partner_sub not in ("其他", "（无）"):
            sub_context = f"具体场景: {partner_sub}"

        # 景点类型多选
        if not categories or "不限" in categories:
            category_type = None
        elif len(categories) == 1:
            category_type = categories[0]
        else:
            category_type = categories

        pois = self._search_pois(city, category_type)
        if not pois:
            return f"在 {city} 没有找到匹配的景点"

        return self._generate_itinerary(city, days, partner_label, sub_context, categories, pois)

    def _search_pois(self, city: str, category_type, top_k: int = 20) -> list:
        city_like = city.replace("市", "").replace("省", "")
        where = f"(p.city = '{city}' OR p.city LIKE '%{city_like}%')"
        if category_type:
            if isinstance(category_type, list):
                cats = ", ".join(f"'{c}'" for c in category_type)
                where += f" AND p.category IN ({cats})"
            else:
                where += f" AND p.category = '{category_type}'"

        sql = f"""
            SELECT p.poi_id, p.name, p.city, p.category,
                   p.latitude, p.longitude,
                   COALESCE(SUM(h.visit_total_cnt), 0) AS hist_total,
                   ROUND(COALESCE(MAX(h.visit_cnt_growth_rate), 0) * 100, 1) AS growth_pct,
                   COALESCE(MAX(h.is_hot_rising), '无上期数据') AS is_hot_rising
            FROM dwd.dwd_poi_info p
            LEFT JOIN dws.dws_attraction_travel_quarter h
              ON p.poi_id = h.poi_id AND h.travel_year = 2021
            WHERE {where}
            GROUP BY p.poi_id, p.name, p.city, p.category, p.latitude, p.longitude
            LIMIT {top_k * 3}
        """
        try:
            df = query(sql)
            results = df.to_dict("records")
            self._score_pois(results)
            results.sort(key=lambda p: p.get("score", 0), reverse=True)
            return results[:top_k]
        except Exception as e:
            print(f"[Itinerary] Search error: {e}")
            return []

    @staticmethod
    def _haversine(lat1, lng1, lat2, lng2):
        """计算两点间的 Haversine 距离（km）"""
        R = 6371.0
        dlat = math.radians(lat2 - lat1)
        dlng = math.radians(lng2 - lng1)
        a = (math.sin(dlat / 2) ** 2 +
             math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
             math.sin(dlng / 2) ** 2)
        return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    @staticmethod
    def _parse_partner_map(map_str):
        """将 Hive MAP 的字符串表示转为可读中文，如 '{Solo:15, Friend(s):40}' → '独自出游(15), 双人/结伴(40)'"""
        if not map_str or map_str in ("{}", "MAP()", ""):
            return "暂无数据"
        label_map = {"Solo": "独自出游", "Friend(s)": "双人/结伴",
                     "Family member(s)": "家庭/多人", "Unrecorded": "未记录"}
        try:
            inner = map_str.strip("{}")
            pairs = [p.strip() for p in inner.split(",") if ":" in p]
            parts = []
            for p in pairs:
                k, v = p.split(":", 1)
                k = k.strip().strip('"').strip("'")
                v = v.strip().strip('"').strip("'")
                cn = label_map.get(k, k)
                parts.append(f"{cn}({v})")
            return ", ".join(parts) if parts else "暂无数据"
        except Exception:
            return str(map_str)

    @staticmethod
    def _score_pois(pois):
        """6:4 打分：历史总人次(60%) + 环比增长率(40%)，负增长不扣分"""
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

    def _cluster_pois(self, pois, days):
        """贪心聚类：将景点按距离分组，优先把相邻景点放在同一天"""
        if not pois or days <= 0:
            return {}
        valid = [p for p in pois
                 if p.get("latitude") is not None and p.get("longitude") is not None
                 and not (isinstance(p.get("latitude"), float) and math.isnan(p.get("latitude")))
                 and not (isinstance(p.get("longitude"), float) and math.isnan(p.get("longitude")))]
        if len(valid) < 2:
            return {0: [p["name"] for p in pois]}

        # 计算距离矩阵
        n = len(valid)
        clusters = {i: [valid[i]] for i in range(min(days, n))}
        centroids = {i: (valid[i]["latitude"], valid[i]["longitude"]) for i in range(min(days, n))}

        for i in range(min(days, n), n):
            p = valid[i]
            best_cluster = 0
            best_dist = float("inf")
            for c in range(days):
                d = self._haversine(p["latitude"], p["longitude"],
                                   centroids[c][0], centroids[c][1])
                if d < best_dist:
                    best_dist = d
                    best_cluster = c
            clusters[best_cluster].append(p)
            # 更新质心
            lats = [x["latitude"] for x in clusters[best_cluster]]
            lngs = [x["longitude"] for x in clusters[best_cluster]]
            centroids[best_cluster] = (sum(lats) / len(lats), sum(lngs) / len(lngs))

        return {k: [p["name"] for p in v] for k, v in clusters.items()}

    def _generate_itinerary(self, city, days, partner_label, sub_context, categories, pois):
        selected = pois[:15]
        cat_text = ", ".join(categories) if categories else "不限"

        # 构建带数仓数据的景点列表
        poi_lines = []
        for i, p in enumerate(selected):
            name = p.get("name", "未知")
            cat = p.get("category", "未知")
            lat = p.get("latitude")
            lng = p.get("longitude")
            hist = p.get("hist_total", 0)
            growth = p.get("growth_pct", 0)
            score = p.get("score", 0)
            hot = p.get("is_hot_rising", "无上期数据")

            loc_str = f"📍 ({lat}, {lng})" if lat is not None and lng is not None else ""
            growth_sign = f"+{growth}%" if growth > 0 else f"{growth}%"
            hot_icon = "✅" if hot == "是" else ("📉" if hot == "否" else "⚪")
            try:
                ht = int(hist)
            except (ValueError, TypeError):
                ht = 0
            line = (f"{i + 1}. {name} ({cat}) {loc_str} ★{score:.2f}\n"
                    f"   📊 2021年总访问: {ht:,}人次 | 最新环比: {growth_sign} | "
                    f"热度上升: {hot_icon}")
            poi_lines.append(line)
        poi_list = "\n\n".join(poi_lines)

        # 距离聚类建议
        cluster_info = ""
        if any(p.get("latitude") is not None for p in selected):
            clusters = self._cluster_pois(selected, days)
            cluster_info = "\n\n**基于距离的聚类建议（供参考，可调整）:**\n"
            for day_idx in sorted(clusters.keys()):
                names = " → ".join(clusters[day_idx])
                cluster_info += f"  Day {day_idx + 1} 建议: {names}\n"

        prompt = f"""你是旅游数据仓库的行程助手。请基于下方的景点列表为游客生成{days}日行程。

⚠️ 关键约束（违反视为无效）:
1. 只能从下方"景点列表"中选景点。如果某著名景点不在列表中，说明数仓中暂无该景点数据，跳过即可
2. 禁止使用"未列出"、"不在列表中但"、"值得一去"、"建议去"等变相推荐列表外景点
3. 输出必须严格使用以下 4 列表格格式，不允许其他格式

数据来源说明（推荐理由中引用数据时使用这些表名）:
- 📊 2021年总访问人次 → 来自 dws.dws_attraction_travel_quarter 表全年 SUM(visit_total_cnt)，过滤 travel_year=2021
- 📈 最新季度环比 → 来自 dws.dws_attraction_travel_quarter 表 visit_cnt_growth_rate 字段
- 🔥 热度上升 → 来自 dws.dws_attraction_travel_quarter 表 is_hot_rising 字段
- ★ 综合评分 → 6:4加权：2021年总人次(60%) + 环比增长率(40%，负增长取0)，min-max归一化后加权求和
- 🏷 景点分类 → 来自 dwd.dwd_poi_info 表 category 字段

景点按综合评分降序排列，评分越高的景点越值得优先推荐。

输出格式（唯一格式，不得添加额外文字）:
## Day N: 主题
| 景点 | 类型 | 景点简介 | 推荐理由 |
|------|------|----------|----------|
| 【景点名】| 【类型】| 【客观简介】| 【引用📊数据，如: 本季度访问X人次(dws表)，环比+Y%，被评为热度上升景点】|

每天 2-3 个景点。景点和类型必须与列表完全一致。推荐理由要用上面的📊数据来论证。

出游类型: {partner_label} | {sub_context}
目的地: {city} | 天数: {days}天

景点列表（每个景点附数仓数据）:
{poi_list}
{cluster_info}
"""

        resp = self.llm.invoke(prompt)
        header = f"## {city} {days}日游\n\n"
        header += f"出游类型: {partner_label}"
        if sub_context and sub_context.strip():
            header += f" ({sub_context})"
        header += f" | 景点偏好: {cat_text}\n\n---\n\n"
        return header + resp.content


_agent = None


def get_agent() -> ItineraryAgent:
    global _agent
    if _agent is None:
        _agent = ItineraryAgent()
    return _agent
