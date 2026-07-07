"""
Agent 2: 智能旅游路线推荐（SQL 关键词搜索 + LLM 生成）
"""
import sys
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
                   COALESCE(MAX(h.visit_total_cnt), 0) AS heat
            FROM dwd.dwd_poi_info p
            LEFT JOIN dws.dws_attraction_travel_quarter h
              ON p.poi_id = h.poi_id
            WHERE {where}
            GROUP BY p.poi_id, p.name, p.city, p.category
            ORDER BY heat DESC
            LIMIT {top_k}
        """
        try:
            df = query(sql)
            return df.to_dict("records")
        except Exception as e:
            print(f"[Itinerary] Search error: {e}")
            return []

    def _generate_itinerary(self, city, days, partner_label, sub_context, categories, pois):
        selected = pois[:15]
        # 把景点名做成明确列表
        poi_names = [f"{i+1}. {p['name']} ({p['category']})" for i, p in enumerate(selected)]
        poi_list = "\n".join(poi_names)

        cat_text = ", ".join(categories) if categories else "不限"

        prompt = f"""你是旅游数据仓库的行程助手。你的任务是基于**提供给你的景点列表**生成行程，绝对不能编造景点。

出游类型: {partner_label}
{sub_context}
景点偏好: {cat_text}
天数: {days}天
目的地: {city}

**可选择的景点（仅限此列表，严禁推荐列表外的任何景点）:**
{poi_list}

规则:
1. 每天推荐 2-3 个景点，全部从上面的列表中选取
2. 每个景点用一两句话简介
3. **禁止推荐列表外的景点，禁止使用"未列出但推荐"、"强烈建议去"这类表述**
4. 如果列表中景点不够，如实说明即可，不要编造
5. {sub_context}，请据此调整推荐的语气和侧重点
6. Markdown 格式输出

格式:
## Day 1: 主题
| 景点 | 类型 | 推荐理由 |
|------|------|----------|
| ... | ... | ... |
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
