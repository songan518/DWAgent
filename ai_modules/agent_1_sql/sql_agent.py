"""
SQL Agent — 自然语言查数（RAG + LLM SQL 生成）
"""
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from langchain_community.vectorstores import FAISS
from common.llm_client import get_llm, get_embeddings
from common.hive_connector import query

INDEX_DIR = Path(__file__).parent / "faiss_index"

# 字段速查表（LLM 直接引用，避免生成不存在的列名）
TABLE_SCHEMAS = """
=== ads.ads_user_portrait (用户画像) ===
  blog_id, total_trips, total_spots, favorite_city(array), favorite_category(array),
  favorite_partner(array), user_level(高频/中频/低频), user_status(活跃/流失)

=== ads.ads_top50_attractions_last_year (景点Top50) ===
  year_quarter, poi_id, name, city, category, visit_total_cnt,
  top_partner(array), rank, is_hot_rising(是/否/无上期数据), visit_cnt_growth_rate

=== ads.ads_city_top10_last_year (城市Top10) ===
  year_quarter, city, visit_trip_cnt, unique_attraction_cnt,
  top_partner(array), rank, is_hot_rising(是/否/无上期数据)

=== dwd.dwd_poi_info (景点明细) ===
  poi_id, name, city, label(array), category(主题游乐/文化场馆/历史人文古迹/都市地标/都市休闲/乡村生态/自然风光/未分类/其他景点)

=== dwd.dwd_user_travel_sequence_info (用户出行明细) ===
  blog_id, trip_id, travel_date, travel_year, travel_month, travel_partners, poi_id

=== dws.dws_user_travel_month (用户月度宽表) ===
  blog_id, trip_total_cnt, total_spot_cnt, city_visit_map(map), category_visit_map(map),
  partner_visit_map(map), first_trip_date, last_trip_date, travel_year, travel_month

=== dws.dws_attraction_travel_quarter (景点季度热度) ===
  poi_id, name, city, category, visit_total_cnt, partner_map(map),
  visit_cnt_growth_rate, is_hot_rising(是/否/无上期数据), travel_year, travel_quarter

=== dws.dws_city_travel_quarter (城市季度热度) ===
  city, visit_trip_cnt, unique_attraction_cnt, partner_map(map),
  visit_cnt_growth_rate, is_hot_rising(是/否/无上期数据), travel_year, travel_quarter

=== ods.ods_poi_dim (原始景点) ===
  poi_id, name_zh, name_en, city_zh, city_en, latitude, longitude, label_zh, label_en

=== ods.ods_user_travel_sequence (原始出行) ===
  blog_id, retrieval_date, departure_date, travel_partners, visit_sequence
"""

FORBIDDEN_KEYWORDS = [
    r"\bDROP\b", r"\bDELETE\b", r"\bINSERT\b", r"\bUPDATE\b",
    r"\bTRUNCATE\b", r"\bALTER\b", r"\bCREATE\b", r"\bGRANT\b",
    r"\bREVOKE\b", r"\bLOAD\b", r"\bIMPORT\b", r"\bEXPORT\b",
]


class SQLAgent:

    def __init__(self):
        self.llm = get_llm(temperature=0.1)
        self.embeddings = get_embeddings()
        if INDEX_DIR.exists():
            self.vectorstore = FAISS.load_local(
                str(INDEX_DIR), self.embeddings, allow_dangerous_deserialization=True
            )
        else:
            self.vectorstore = None

    def _retrieve_context(self, question: str) -> str:
        if not self.vectorstore:
            return ""
        try:
            docs = self.vectorstore.similarity_search(question, k=5)
            lines = []
            for d in docs:
                lines.append(d.page_content)
            return "\n\n".join(lines)
        except Exception:
            return ""  # embedding API 不可用时跳过 RAG

    def _build_prompt(self, question: str, context: str) -> str:
        return f"""你是旅游数据仓库 SQL 专家。数据分四层：ods(原始)、dwd(清洗明细)、dws(汇总)、ads(报表)。

关键业务规则：
- user_level: 高频(年均>=3次) / 中频(年均>=1) / 低频(<1)
- user_status: 活跃(当前-最后出行<=365天) / 流失(>365天), 当前时间2022-01-01
- is_hot_rising: 环比增长率>0.3为"是", <=0.3为"否", 无上期为"无上期数据"
- *** 数据时间范围仅限 2011-2021年！！！不存在2022年及之后的数据 ***
- ads_city_top10_last_year 和 ads_top50_attractions_last_year 仅有2021年Q1-Q4的数据
- 季度列名year_quarter格式如2021Q1，不要查询2021Q1之前或之后的数据
- travel_partners: Friend(s)/Family member(s)/Solo/Couple/Unrecorded
- 景点分类: 主题游乐/文化场馆/历史人文古迹/都市地标/都市休闲/乡村生态/自然风光/未分类/其他景点

Spark SQL 语法注意：
- array/map 列用 explode() 时必须先子查询，不能直接在 GROUP BY 上 explode
  正确: SELECT category, COUNT(*) FROM (SELECT explode(favorite_category) AS category FROM ads.ads_user_portrait WHERE user_level='高频') t GROUP BY category
  或: SELECT category, COUNT(*) FROM ads.ads_user_portrait LATERAL VIEW explode(favorite_category) t AS category WHERE user_level='高频' GROUP BY category
  错误: SELECT explode(favorite_category) AS category, COUNT(*) ... GROUP BY category

{context}

{chr(10).join(TABLE_SCHEMAS.split(chr(10))[:20])}

用户问题: {question}

请返回一条 SELECT 语句。要求:
1. 只使用上面列出的列名，不要编造列名
2. 中文字段值用单引号: WHERE user_level='高频'
3. 默认 LIMIT 100
4. 只输出 SELECT 语句，不要解释
"""

    def query(self, question: str) -> dict:
        context = self._retrieve_context(question)
        prompt = self._build_prompt(question, context)
        resp = self.llm.invoke(prompt)
        sql = self._extract_sql(resp.content)
        sql = self._fix_sql(sql)  # 自动修复常见 SQL 错误

        # 安全检查
        upper = sql.upper()
        for kw in FORBIDDEN_KEYWORDS:
            if re.search(kw, upper):
                return {"sql": sql, "data": None, "error": f"SQL 包含禁止操作: {kw}"}

        if "LIMIT" not in upper:
            sql = sql.rstrip(";") + " LIMIT 100"

        try:
            df = query(sql)
            return {"sql": sql, "data": df, "error": None}
        except Exception as e:
            return {"sql": sql, "data": None, "error": str(e)[:500]}

    def _fix_sql(self, sql: str) -> str:
        """自动修复 LLM 常见 SQL 错误"""
        import re
        # 修复 explode() 不能在 GROUP BY 同级使用的问题
        # 错误: SELECT explode(x) AS y, COUNT(*) ... GROUP BY y
        # 正确: SELECT y, COUNT(*) FROM (SELECT explode(x) AS y FROM t WHERE ...) sub GROUP BY y
        explode_match = re.search(
            r'SELECT\s+explode\((\w+)\)\s+AS\s+(\w+)\s*,\s*(.+?)\s+FROM\s+(.+?)(\s+WHERE\s+(.+?))?\s+GROUP\s+BY\s+\2',
            sql, re.IGNORECASE | re.DOTALL
        )
        if explode_match:
            col = explode_match.group(1)
            alias = explode_match.group(2)
            agg = explode_match.group(3)
            table = explode_match.group(4)
            where_clause = explode_match.group(5) or ""
            order_limit = ""
            ol_match = re.search(r'(ORDER\s+BY.+?(LIMIT\s+\d+)?)\s*$', sql, re.IGNORECASE)
            if ol_match:
                order_limit = " " + ol_match.group(1)
            sql = (
                f"SELECT {alias}, {agg} FROM ("
                f"SELECT explode({col}) AS {alias} FROM {table}{where_clause}"
                f") t GROUP BY {alias}{order_limit}"
            )
        return sql

    def _extract_sql(self, text: str) -> str:
        if not text:
            return ""
        m = re.search(r"```(?:sql)?\s*\n?(SELECT[^`]+)```", text, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()
        m = re.search(r"(SELECT[^;]+;?)", text, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()
        return text.strip()


_agent = None


def get_agent() -> SQLAgent:
    global _agent
    if _agent is None:
        _agent = SQLAgent()
    return _agent
