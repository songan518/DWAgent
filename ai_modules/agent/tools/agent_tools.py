# Agent 工具：数据查询 + 行程规划 + 知识检索 + 信号工具
from langchain_core.tools import tool
from common.hive_connector import query
from utils.logger_handler import logger
from agent.tools.itinerary_helpers import score_pois, cluster_pois
from rag.rag_service import RagSummarizeService


# ============================================================
# 知识检索工具
# ============================================================

schema_rag = RagSummarizeService()


@tool(description="从数据仓库 schema 知识库中检索表结构、字段含义、SQL 陷阱和常见查询示例。"
      "当你需要了解某张表的结构、不确定 SQL 写法（如 MAP/ARRAY 类型怎么处理）、"
      "或需要知道业务规则（如 is_hot_rising 的判断标准）时使用此工具。")
def schema_lookup(query):
    logger.info(f"[schema_lookup] 查询: {query[:150]}")

    try:
        result = schema_rag.rag_summarize(query)
        logger.info(f"[schema_lookup] 返回结果 ({len(result)} 字符)")
        return result

    except Exception as e:
        logger.error(f"[schema_lookup] 检索失败: {str(e)}")
        return f"schema 检索失败: {str(e)[:200]}"


# ============================================================
# 数据查询工具
# ============================================================

@tool(description="执行 Hive SQL 查询，返回 CSV 格式结果（最多 200 行）。"
      "结果为空或 SQL 报错时返回提示信息，请分析错误并重写。")
def run_query(sql):

    if not sql or not sql.strip():
        logger.warning("[run_query] 收到空 SQL，拒绝执行")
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
        return f"SQL执行错误: {str(e)[:500]}\n请分析错误并重写 SQL。"


# ============================================================
# 行程规划工具
# ============================================================

@tool(description="搜索指定城市的景点池，返回 TOP 15 景点（含坐标、访问人次、增长率、综合评分）。"
      "参数: city=城市搜索关键词(模糊匹配), "
      "categories=SQL 值列表(如 '自然风光','历史古迹')，留空=不限。"
      "category 可选值: 主题游乐、文化场馆、历史人文古迹、都市地标、都市休闲、乡村生态、自然风光、未分类、其他景点")
def search_pois(city, categories = ""):

    #获取city构造where条件
    city = city.strip()
    where = f"p.city LIKE '%{city}%'"
    if categories and categories.strip():
        where += f" AND p.category IN ({categories})"

    #编写sql语句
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
        #sql结果
        df = query(sql)

        if df is None or len(df) == 0:
            return []

        #将结果转为字典进行打分、排序、取前15
        results = df.to_dict("records")
        score_pois(results)

        results.sort(key=lambda p: p.get("score", 0), reverse=True)
        top = results[:15]

        logger.info(f"[search_pois] 找到 {len(top)} 个景点")
        return top

    except Exception as e:
        logger.error(f"[search_pois] 搜索失败: {str(e)[:200]}")
        return []


@tool(description="搜索景点池并进行距离聚类，返回景点数据和聚类建议供 agent 生成行程报告。"
      "参数: city=城市搜索关键词, days=游玩天数, partner_label=出游类型, "
      "categories=SQL 值列表(如 '自然风光','历史古迹')，留空=不限")
def generate_itinerary(city, days, partner_label, categories = ""):

    logger.info(f"[generate_itinerary] city={city}, days={days}, "
                f"partner={partner_label}, categories={categories or '不限'}")

    # 1. 搜索景点池
    top = search_pois(city, categories)
    if not top:
        return f"在 {city} 没有找到匹配的景点（偏好: {categories or '不限'}）。"

    # 2. 距离聚类
    cluster_info = ""
    clusters = cluster_pois(top, days)
    lines = []
    for day_idx in sorted(clusters.keys()):
        names = " → ".join(clusters[day_idx])
        lines.append(f"Day {day_idx + 1} 建议: {names}")
    if lines:
        cluster_info = "\n".join(lines)

    # 3. 返回数据，由 agent 在 itinerary 模式下生成报告
    result = f"""目的地: {city} | 天数: {days}天 | 出游类型: {partner_label} | 偏好: {categories or '不限'} | 景点池: {top} | 距离聚类建议:{cluster_info}"""

    logger.info(f"[generate_itinerary] 数据准备完成")
    return result


# ============================================================
# 信号工具
# ============================================================

@tool(description="无入参，无返回值。调用后触发中间件自动注入行程规划上下文，为后续提示词切换提供支撑。"
      "仅当用户明确需要行程规划（如'帮我规划X日游''推荐X城市行程'）时优先调用此工具；"
      "非行程规划场景严禁调用。")
def start_itinerary():
    return "start_itinerary 已调用"


# ============================================================
# 工具列表
# ============================================================

AGENT_TOOLS = [run_query, schema_lookup, search_pois, generate_itinerary, start_itinerary]
