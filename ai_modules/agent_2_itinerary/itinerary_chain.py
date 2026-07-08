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

ALL_CITIES = [
    "北京市", "上海市", "广州市", "深圳市", "杭州市", "南京市", "成都市",
    "重庆市", "武汉市", "西安市", "苏州市", "厦门市", "三亚市",
    "大理白族自治州", "丽江市", "桂林市", "昆明市", "长沙市", "青岛市", "天津市",
]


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
                   COALESCE(MAX(h.visit_total_cnt), 0) AS visit_total_cnt,
                   ROUND(COALESCE(MAX(h.visit_cnt_growth_rate), 0) * 100, 1) AS growth_pct,
                   COALESCE(MAX(h.is_hot_rising), '无上期数据') AS is_hot_rising,
                   CAST(COALESCE(MAX(h.partner_map), MAP()) AS STRING) AS partner_map_str
            FROM dwd.dwd_poi_info p
            LEFT JOIN dws.dws_attraction_travel_quarter h
              ON p.poi_id = h.poi_id
            WHERE {where}
            GROUP BY p.poi_id, p.name, p.city, p.category, p.latitude, p.longitude
            ORDER BY visit_total_cnt DESC
            LIMIT {top_k}
        """
        try:
            df = query(sql)
            return df.to_dict("records")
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
            visit_cnt = p.get("visit_total_cnt", 0)
            growth = p.get("growth_pct", 0)
            hot = p.get("is_hot_rising", "无上期数据")
            partner_str = self._parse_partner_map(p.get("partner_map_str", ""))

            loc_str = f"📍 ({lat}, {lng})" if lat is not None and lng is not None else ""
            growth_sign = f"+{growth}%" if growth > 0 else f"{growth}%"
            hot_icon = "✅" if hot == "是" else ("📉" if hot == "否" else "⚪")
            line = (f"{i + 1}. {name} ({cat}) {loc_str}\n"
                    f"   📊 访问人次: {int(visit_cnt):,} | 环比增长: {growth_sign} | "
                    f"热度上升: {hot_icon} | 出游分布: {partner_str}")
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

        # 英文 → 中文映射表
        partner_label_map = "Solo=独自出游, Friend(s)=双人/结伴, Family member(s)=家庭/多人"

        prompt = f"""你是旅游数据仓库的行程助手。你的任务是基于**提供给你的景点列表**生成行程，绝对不能编造景点。

出游类型: {partner_label}
{sub_context}
景点偏好: {cat_text}
天数: {days}天
目的地: {city}

**可选择的景点（仅限此列表，严禁推荐列表外的任何景点）:**
{poi_list}
{cluster_info}

规则:
1. 每天推荐 2-3 个景点，全部从上面的列表中选取
2. **禁止推荐列表外的景点，禁止使用"未列出但推荐"这类表述**
3. {sub_context}，请据此调整推荐的语气和侧重点
4. 出游分布中的英文需转换为中文: {partner_label_map}
5. Markdown 格式输出

输出格式（4列表格）:
## Day 1: 主题
| 景点 | 类型 | 景点简介 | 推荐理由 |
|------|------|----------|----------|
| 故宫 | 历史人文古迹 | 明清两代皇家宫殿群，世界最大的宫殿建筑群之一 | 本季度访问12,345人次，环比增长+35%，热度持续上升；以家庭出游为主 |

各列说明:
- **景点**: 景点名称（必须来自列表）
- **类型**: 景点分类（必须来自列表）
- **景点简介**: 基于景点名、类型写一两句客观描述，让游客了解这个景点是什么
- **推荐理由**: 必须引用提供的数仓数据来论证！格式如"本季度访问X人次，环比增长+35%，热度持续上升"。将英文出游类型转为中文展示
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
