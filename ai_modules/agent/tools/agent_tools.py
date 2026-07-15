# Agent 工具：数据查询 + 行程规划 + 知识检索 + 信号工具
from langchain_core.tools import tool
from dataware.common.hive_connector import query
from utils.logger_handler import logger
from agent.tools.itinerary_helpers import score_pois, cluster_pois
from rag.rag_service import RagSummarizeService


# --知识检索工具---------------------------------
schema_rag = RagSummarizeService()

@tool(description="功能: 检索表结构、字段含义等信息。入参: query(字符串)=检索词。出参: 文本。")
def schema_lookup(query: str):
    logger.info(f"[schema_lookup] 查询: {query}")

    try:
        #调用模型进行答案生成
        result = schema_rag.rag_summarize(query)

        logger.info(f"[schema_lookup] 返回结果 ({len(result)} 字符)")
        return result

    except Exception as e:
        logger.error(f"[schema_lookup] 检索失败: {str(e)}")
        return f"schema 检索失败: {str(e)}"


# --数据查询工具---------------------------------
FORBIDDEN_KEYWORDS = ["DROP", "TRUNCATE", "ALTER", "DELETE", "INSERT", "UPDATE", "CREATE"]

@tool(description="功能: 自动连接hive执行SELECT查询。入参: sql(字符串)=SELECT语句。出参: CSV。")
def run_query(sql: str):

    if not sql or not sql.strip():
        logger.warning("[run_query] 收到空 SQL，拒绝执行")
        return "错误: SQL 为空"

    # 安全检查：禁止非 SELECT 操作
    sql_upper = sql.upper()
    for kw in FORBIDDEN_KEYWORDS:
        if kw in sql_upper:
            logger.warning(f"[run_query] 拒绝含 {kw} 的 SQL")
            return f"错误: SQL 含禁止的关键字 {kw}，仅允许 SELECT 查询"

    logger.info(f"[run_query] 执行SQL: {sql}")

    try:
        #发生hive查询
        df = query(sql)

        if df is None or len(df) == 0:
            return "查询无数据。请检查：1)条件是否正确 2)表名是否存在 3)是否超出数据时间范围"

        logger.info(f"[run_query] 返回 {len(df)} 行")
        return df.to_csv(index=False)       #不输出行号

    except Exception as e:
        logger.error(f"[run_query] SQL执行错误: {str(e)}")
        return f"SQL执行错误: {str(e)}\n请分析错误并重写 SQL。"


# --内部函数：景点搜索（generate_itinerary 调用）------------------
def search_pois(city, categories = ""):

    #获取city构造where条件
    city = city.strip()
    where = f"p.city LIKE '%{city}%'"
    if categories and categories.strip():
        where += f" AND p.category IN ({categories})"

    #编写sql语句查询景点信息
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

        #将结果转为字典进行打分、排序
        results = df.to_dict("records")
        score_pois(results)

        results.sort(key=lambda p: p.get("score", 0), reverse=True)

        logger.info(f"[search_pois] 找到 {len(results)} 个景点")
        return results

    except Exception as e:
        logger.error(f"[search_pois] 搜索失败: {str(e)}")
        return []


@tool(description="功能: 根据输入参数搜索相关景点，根据经纬度作为进行聚类，距离相对近的在一天，输出。入参: city(字符串)=城市, days(整数)=天数, partner_label(字符串)=出游类型, categories(字符串, 可选)=SQL值。出参: 文本(景点池+聚类建议)。")
def generate_itinerary(city: str, days: int, partner_label: str, categories: str = ""):

    logger.info(f"[generate_itinerary]数据注入 city={city}, days={days}, partner={partner_label}, categories={categories or '不限'}")

    # 1. 搜索景点池
    top = search_pois(city, categories)
    if not top:
        return f"在 {city} 没有找到匹配的景点（偏好: {categories or '不限'}）。"

    # 2. 距离聚类
    cluster_info = ""
    clusters = cluster_pois(top, days)

    # 3.控制返回信息格式
    lines = []
    for day_idx in sorted(clusters.keys()):
        names = "-".join(clusters[day_idx])
        lines.append(f"Day {day_idx + 1} 建议: {names}")
    if lines:
        cluster_info = "\n".join(lines)

    # 4. 返回数据，由 agent 在 itinerary 模式下生成报告
    result = f"""目的地: {city} | 天数: {days}天 | 出游类型: {partner_label} | 偏好: {categories or '不限'} | 景点池: {top} | 距离聚类建议:{cluster_info}"""

    logger.info(f"[generate_itinerary] 数据准备完成")
    return result


# --信号工具---------------------------------
@tool(description="功能: 触发行程规划模式。入参: 无。出参: 无。仅行程规划场景调用。")
def start_itinerary():
    return "start_itinerary 已调用"


# --工具列表---------------------------------
AGENT_TOOLS = [run_query, schema_lookup, generate_itinerary, start_itinerary]