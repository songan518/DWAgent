"""
构建 SQL Agent 的 RAG 知识库。

输入：
  - sql/*.sql  — 10 张 Hive 表的 DDL（表名、字段、注释）
  - etl/*/   — PySpark ETL 脚本中的业务规则
输出：
  - faiss_index/  — FAISS 向量库

运行：python build_vectorstore.py
"""
import os
import sys
import re
from pathlib import Path

# 确保可以从 ai_modules/ 目录运行
sys.path.insert(0, str(Path(__file__).parent.parent))

from langchain_core.documents import Document
from langchain_community.vectorstores import FAISS
from common.llm_client import get_embeddings


PROJECT_ROOT = Path(__file__).parent.parent.parent  # travel_warehouse_project/
SQL_DIR = PROJECT_ROOT / "sql"
ETL_DIR = PROJECT_ROOT / "etl"
INDEX_DIR = Path(__file__).parent / "faiss_index"


# ─── 1. 解析 DDL 文件 ───────────────────────────────────────────

def parse_ddl_files() -> list[Document]:
    """从 sql/*.sql 提取所有表的 DDL 文档"""
    docs = []

    for sql_file in sorted(SQL_DIR.glob("*.sql")):
        content = sql_file.read_text(encoding="utf-8")
        # 按 CREATE TABLE 分割
        blocks = re.split(r"--\s*\S", content)
        for block in blocks:
            if "create external table" not in block.lower() and \
               "create table" not in block.lower():
                continue

            # 提取表名
            table_match = re.search(
                r'(?:create\s+(?:external\s+)?table\s+(?:if\s+not\s+exists\s+)?)(\w+\.\w+)',
                block, re.IGNORECASE
            )
            if not table_match:
                continue

            full_table = table_match.group(1)
            # 提取注释
            comment_match = re.search(r"comment\s+'([^']+)'", block, re.IGNORECASE)
            table_desc = comment_match.group(1) if comment_match else ""
            # 提取字段 (column_name data_type comment "xxx")
            columns = []
            # Match: col_name  type  comment  "xxx"
            col_matches = re.findall(
                r'(\w+)\s+([\w<>,]+(?:\s*\([^)]*\))?)\s+comment\s+[\'"]([^\'"]+)[\'"]',
                block, re.IGNORECASE
            )
            for col_name, col_type, col_comment in col_matches:
                columns.append((col_name, col_type, col_comment))

            if not columns:
                continue

            col_lines = "\n".join(
                f"  - {name}: {dtype} -- {comment}"
                for name, dtype, comment in columns
            )

            page_content = (
                f"表: {full_table}\n"
                f"描述: {table_desc}\n"
                f"字段:\n{col_lines}"
            )

            docs.append(Document(
                page_content=page_content,
                metadata={
                    "source": str(sql_file.name),
                    "type": "table_schema",
                    "table": full_table,
                    "database": full_table.split(".")[0],
                }
            ))

    print(f"[DDL] 解析出 {len(docs)} 张表")
    return docs


# ─── 2. 解析 ETL 业务规则 ────────────────────────────────────────

def parse_etl_business_rules() -> list[Document]:
    """从 etl/*.py 提取业务规则和指标口径"""
    docs = []
    rules_found = set()

    # 业务规则定义（关键词 → 提取模式）
    rule_patterns = {
        "user_level": {
            "keywords": ["高频", "中频", "低频", "user_level", "avg_trip_per_year"],
            "title": "用户分层规则 (user_level)",
            "content": (
                "用户活跃等级分为三级:\n"
                "- 高频: 年均出行次数 >= 3 次\n"
                "- 中频: 年均出行次数 >= 1 次 且 < 3 次\n"
                "- 低频: 年均出行次数 < 1 次\n"
                "计算方式: 总出行次数 / 活跃年数"
            )
        },
        "user_status": {
            "keywords": ["流失", "活跃", "user_status", "days_since_last_trip", "datediff"],
            "title": "用户状态规则 (user_status)",
            "content": (
                "用户状态分为两种:\n"
                "- 活跃: 最后一次出行距今 <= 365天\n"
                "- 流失: 最后一次出行距今 > 365天\n"
                "计算基准: 当前时间为 2022-01-01"
            )
        },
        "hot_rising": {
            "keywords": ["is_hot_rising", "热度上升", "visit_cnt_growth_rate", "0.3", "环比"],
            "title": "热度上升标识规则 (is_hot_rising)",
            "content": (
                "热度上升标识判断规则:\n"
                "- '是': 环比增长率 > 0.3 (30%)\n"
                "- '否': 环比增长率 <= 0.3\n"
                "- '无上期数据': 没有上一期的数据作比较\n"
                "环比增长率 = (本期人次 - 上期人次) / 上期人次"
            )
        },
        "poi_category": {
            "keywords": ["category", "分类", "主题游乐", "文化场馆", "自然风光", "regex"],
            "title": "景点7大分类规则",
            "content": (
                "景点通过标签正则匹配分为以下7类:\n"
                "1. 主题游乐 — 乐园|游乐场|漂流|拓展|骑行|露营|欢乐谷|方特|主题体验\n"
                "2. 文化场馆 — 博物馆|美术馆|纪念馆|展览馆|科技馆|影视基地|故居|名人故居\n"
                "3. 历史人文古迹 — 古镇|古城|古建|古建筑|寺庙|石窟|园林|古村落|城墙|文物古迹|历史遗址|古战场|老城|文庙|道观\n"
                "4. 都市地标 — 城市地标|地标建筑|城市标志建筑|高楼|摩天轮|网红打卡点\n"
                "5. 都市休闲 — 公园|商圈|步行街|广场|绿地|城市公园\n"
                "6. 乡村生态 — 乡村|农庄|农家乐|采摘|田园|民俗村\n"
                "7. 自然风光 — 山|河|江|湖|海|瀑布|草原|峡谷|海滩|海岛|红树林|温泉|生态|山水|风景|自然景观|湖泊|江河|溪流|湿地|森林|花海|赏花\n"
                "8. 未分类 — 标签为'无标签'\n"
                "9. 其他景点 — 不匹配以上任何规则"
            )
        },
        "time_range": {
            "keywords": ["2011", "2021", "travel_year", "时间范围", "年份"],
            "title": "数据时间范围",
            "content": (
                "旅游数据覆盖时间范围: 2011年 ~ 2021年\n"
                "- 年份过滤: travel_year >= 2011 AND travel_year < 2022\n"
                "- 季度定义: travel_quarter = CEIL(travel_month / 3)\n"
                "- 季度格式: year_quarter = CONCAT(travel_year, 'Q', travel_quarter), 如 2021Q1"
            )
        },
        "travel_partners": {
            "keywords": ["travel_partners", "同伴", "Unrecorded", "Friend", "Family", "Solo"],
            "title": "同行伙伴类型",
            "content": (
                "出游同伴类型包括:\n"
                "- Friend(s): 和朋友一起\n"
                "- Family member(s): 和家人一起\n"
                "- Solo: 独自出行\n"
                "- Couple: 情侣出行\n"
                "- Unrecorded: 未记录\n"
                "当 travel_partners 为空时，默认填充为 'Unrecorded'"
            )
        },
    }

    for etl_file in sorted(ETL_DIR.rglob("*.py")):
        if etl_file.name == "__init__.py" or "run_all_etl" in etl_file.name:
            continue
        content = etl_file.read_text(encoding="utf-8")

        for rule_key, rule_info in rule_patterns.items():
            if rule_key in rules_found:
                continue
            # 检查文件中是否包含该规则的关键词
            if any(kw.lower() in content.lower() for kw in rule_info["keywords"]):
                docs.append(Document(
                    page_content=(
                        f"业务规则: {rule_info['title']}\n"
                        f"来源: {etl_file.relative_to(ETL_DIR)}\n\n"
                        f"{rule_info['content']}"
                    ),
                    metadata={
                        "source": str(etl_file.relative_to(PROJECT_ROOT)),
                        "type": "business_rule",
                        "rule": rule_key,
                    }
                ))
                rules_found.add(rule_key)

    # 补充未从代码中匹配到的规则（从 run_all_etl.py）
    for rule_key in ["travel_partners", "time_range"]:
        if rule_key not in rules_found:
            rule_info = rule_patterns[rule_key]
        docs.append(Document(
            page_content=(
                f"业务规则: {rule_info['title']}\n"
                f"来源: etl/run_all_etl.py\n\n"
                f"{rule_info['content']}"
            ),
            metadata={
                "source": "etl/run_all_etl.py",
                "type": "business_rule",
                "rule": rule_key,
            }
        ))
        rules_found.add(rule_key)

    print(f"[ETL] 提取出 {len(docs)} 条业务规则: {list(rules_found)}")
    return docs


# ─── 3. Few-Shot 示例 ────────────────────────────────────────────

def create_fewshot_examples() -> list[Document]:
    """创建 few-shot SQL 示例，帮助 LLM 理解中文字段"""
    examples = [
        {
            "q": "2021年Q3热度上升最快的5个景点是哪些？",
            "sql": "SELECT name, city, visit_cnt_growth_rate, rank FROM ads.ads_top50_attractions_last_year WHERE year_quarter='2021Q3' AND is_hot_rising='是' ORDER BY rank LIMIT 5"
        },
        {
            "q": "高频用户最偏爱哪些景点类型？",
            "sql": "SELECT explode(favorite_category) AS category, COUNT(*) AS user_cnt FROM ads.ads_user_portrait WHERE user_level='高频' GROUP BY category ORDER BY user_cnt DESC"
        },
        {
            "q": "2021年各季度排名第一的城市是什么？",
            "sql": "SELECT year_quarter, city, visit_trip_cnt FROM ads.ads_city_top10_last_year WHERE rank=1 ORDER BY year_quarter"
        },
        {
            "q": "有多少用户处于流失状态？",
            "sql": "SELECT user_status, COUNT(*) AS cnt FROM ads.ads_user_portrait GROUP BY user_status"
        },
        {
            "q": "北京有哪些文化场馆类的景点？",
            "sql": "SELECT name, label FROM dwd.dwd_poi_info WHERE city='北京市' AND category='文化场馆' LIMIT 20"
        },
        {
            "q": "2021年各季度景点热度排名前3的景点名称",
            "sql": "SELECT year_quarter, name, city, rank, visit_total_cnt FROM ads.ads_top50_attractions_last_year WHERE rank <= 3 ORDER BY year_quarter, rank"
        },
        {
            "q": "三亚2021年各季度访问人次是多少？",
            "sql": "SELECT year_quarter, city, visit_trip_cnt FROM ads.ads_city_top10_last_year WHERE city='三亚市' ORDER BY year_quarter"
        },
        {
            "q": "哪些景点在2021年Q1是新上榜的（热度上升）？",
            "sql": "SELECT name, city, category, visit_total_cnt FROM ads.ads_top50_attractions_last_year WHERE year_quarter='2021Q1' AND is_hot_rising='是' ORDER BY rank LIMIT 10"
        },
    ]

    docs = []
    for ex in examples:
        docs.append(Document(
            page_content=f"用户问题: {ex['q']}\n正确SQL: {ex['sql']}",
            metadata={"type": "fewshot_example"}
        ))
    print(f"[FewShot] 创建了 {len(docs)} 个示例")
    return docs


# ─── 4. 构建 FAISS 索引 ─────────────────────────────────────────

def build():
    print("=" * 60)
    print("Building RAG Knowledge Base for SQL Agent")
    print("=" * 60)

    # 收集所有文档
    docs = []
    docs.extend(parse_ddl_files())
    docs.extend(parse_etl_business_rules())
    docs.extend(create_fewshot_examples())

    print(f"\n总计 {len(docs)} 个文档，正在生成向量...")

    # 生成 embedding 并存入 FAISS
    embeddings = get_embeddings()
    vectorstore = FAISS.from_documents(docs, embeddings)

    # 保存
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(INDEX_DIR))
    print(f"\n[OK] FAISS 索引已保存到: {INDEX_DIR}")
    print(f"     包含 {len(docs)} 个文档")

    # 快速验证
    print("\n--- 验证检索 ---")
    results = vectorstore.similarity_search("热度上升", k=3)
    for r in results:
        print(f"  [{r.metadata.get('type', '?')}] {r.page_content[:80]}...")


if __name__ == "__main__":
    build()
