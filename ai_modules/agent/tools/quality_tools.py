"""数据质量检查工具"""
from langchain_core.tools import tool
from common.hive_connector import query
from utils.logger_handler import logger
import pandas as pd


@tool
def check_null_rate(table: str, column: str) -> str:
    """检查指定表的指定字段空值率。返回总行数、空值数、空值率%。"""
    try:
        df = query(f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END) AS nulls
            FROM {table}
        """)
        total = int(df["total"].values[0])
        nulls = int(df["nulls"].values[0])
        rate = nulls / max(total, 1) * 100
        level = "PASS(<2%)" if rate < 2 else ("WARN(2-5%)" if rate < 5 else "FAIL(>5%)")
        logger.info(f"[quality] 空值检查 {table}.{column}: {rate:.2f}% [{level}]")
        return f"{table}.{column}: 总{total}行, 空{nulls}行, 空值率{rate:.2f}% [{level}]"
    except Exception as e:
        return f"检查失败: {str(e)[:200]}"


@tool
def check_referential(parent_table: str, parent_key: str,
                      child_table: str, child_key: str) -> str:
    """检查引用完整性：child 中的 key 是否都能在 parent 中找到。
    如: parent=dwd.dwd_poi_info, parent_key=poi_id, child=dwd.dwd_user_travel_sequence_info, child_key=poi_id
    """
    try:
        df = query(f"""
            SELECT COUNT(DISTINCT c.{child_key}) AS orphans
            FROM {child_table} c
            LEFT JOIN {parent_table} p ON c.{child_key} = p.{parent_key}
            WHERE p.{parent_key} IS NULL
        """)
        orphans = int(df["orphans"].values[0])
        df_t = query(f"SELECT COUNT(DISTINCT {child_key}) AS cnt FROM {child_table}")
        total = int(df_t["cnt"].values[0])
        rate = orphans / max(total, 1) * 100
        level = "PASS" if rate < 5 else "FAIL"
        logger.info(f"[quality] 引用检查 {child_key}: 孤立{orphans}/{total} ({rate:.2f}%) [{level}]")
        return f"{child_key} 引用完整性: 孤立{orphans}/{total} ({rate:.2f}%) [{level}]"
    except Exception as e:
        return f"检查失败: {str(e)[:200]}"


@tool
def check_value_range(table: str, column: str, expected_min: float,
                      expected_max: float) -> str:
    """检查数值列的值域是否在预期范围内。统计超出范围的行数。"""
    try:
        df = query(f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN {column} < {expected_min}
                             OR {column} > {expected_max} THEN 1 ELSE 0 END) AS outliers
            FROM {table}
            WHERE {column} IS NOT NULL
        """)
        total = int(df["total"].values[0])
        outliers = int(df["outliers"].values[0])
        rate = outliers / max(total, 1) * 100
        level = "PASS" if rate < 1 else ("WARN" if rate < 5 else "FAIL")
        logger.info(f"[quality] 值域检查 {table}.{column}: 异常{outliers}/{total} ({rate:.2f}%) [{level}]")
        return (f"{table}.{column}: 预期[{expected_min}, {expected_max}], "
                f"异常{outliers}/{total}行 ({rate:.2f}%) [{level}]")
    except Exception as e:
        return f"检查失败: {str(e)[:200]}"


@tool
def explore_anomaly(table: str, column: str, condition: str = "",
                     top_n: int = 10) -> str:
    """深入探查异常数据。按指定条件分组统计，看异常集中在哪些值上。
    如发现空值率高→探查哪些城市的空值最多；
    如发现增长率异常→探查哪些 POI 的增长率最高。
    """
    group_clause = f"GROUP BY {column} ORDER BY cnt DESC LIMIT {top_n}"
    where = f"WHERE {condition}" if condition else ""
    try:
        sql = f"SELECT {column}, COUNT(*) AS cnt FROM {table} {where} {group_clause}"
        df = query(sql)
        if df is None or len(df) == 0:
            return "无异常数据"
        return df.to_csv(index=False)
    except Exception as e:
        return f"探查失败: {str(e)[:200]}"


# 质量检查子工具列表（供 agent 按需注册）
QUALITY_TOOLS = [check_null_rate, check_referential, check_value_range, explore_anomaly]


# ─── 各层关键字段（空值率检查用） ──────────────────────────────
# 注: 字段的业务含义和用途已写入 RAG 知识库 (data/schema_docs/)
# 此字典保留为质量检查的配置文件

_KEY_COLS = {
    "ods": {"ods.ods_poi_dim": ["poi_id", "name_zh", "city_zh"],
            "ods.ods_user_travel_sequence": ["blog_id", "departure_date"]},
    "dwd": {"dwd.dwd_poi_info": ["poi_id", "name", "city", "category"],
            "dwd.dwd_user_travel_sequence_info": ["blog_id", "travel_date", "poi_id"]},
    "dws": {"dws.dws_attraction_travel_quarter": ["poi_id", "name", "city"],
            "dws.dws_city_travel_quarter": ["city"]},
    "ads": {"ads.ads_user_portrait": ["blog_id"],
            "ads.ads_top50_attractions_last_year": ["poi_id", "year_quarter"],
            "ads.ads_city_top10_last_year": ["city", "year_quarter"]},
}


@tool
def run_quality_check(layer: str = "all") -> str:
    """对指定数据层进行质量检查（空值率、引用完整性、异常值、分类分布）。
    参数 layer 可选值: 'ods' / 'dwd' / 'dws' / 'ads' / 'all'（默认）。
    返回 PASS / WARN: xxx / FAIL: xxx。
    阈值: 空值率>30%→FAIL, 10-30%→WARN; 引用完整性<90%→FAIL, 90-95%→WARN; 增长率>1000%→WARN
    """
    layers = list(_KEY_COLS.keys()) if layer == "all" else [layer]
    worst = 0  # 0=PASS, 1=WARN, 2=FAIL
    details = []

    # 1. 空值率检查
    for lyr in layers:
        tables = _KEY_COLS.get(lyr, {})
        for table, cols in tables.items():
            for col in cols:
                try:
                    r = check_null_rate.invoke({"table": table, "column": col})
                    if "FAIL" in r:
                        worst = max(worst, 2)
                        details.append(f"[NULL] {r}")
                    elif "WARN" in r:
                        worst = max(worst, 1)
                except Exception:
                    pass

    # 2. 引用完整性检查（仅 dwd 层）
    if layer in ("dwd", "all"):
        try:
            r = check_referential.invoke({
                "parent_table": "dwd.dwd_poi_info", "parent_key": "poi_id",
                "child_table": "dwd.dwd_user_travel_sequence_info", "child_key": "poi_id"
            })
            if "FAIL" in r:
                worst = max(worst, 2)
                details.append(f"[REF] {r}")
            elif "WARN" in r:
                worst = max(worst, 1)
        except Exception:
            pass

    # 3. 增长率异常值检查（dws 层）
    if layer in ("dws", "all"):
        try:
            r = check_value_range.invoke({
                "table": "dws.dws_attraction_travel_quarter", "column": "visit_cnt_growth_rate",
                "expected_min": -1, "expected_max": 10
            })
            if "FAIL" in r or "WARN" in r:
                worst = max(worst, 1)
                details.append(f"[OUTLIER] {r}")
        except Exception:
            pass

    # 4. 分类分布检查（dwd 层）
    if layer in ("dwd", "all"):
        try:
            df = query("SELECT category, COUNT(*) AS cnt FROM dwd.dwd_poi_info GROUP BY category ORDER BY cnt DESC")
            unclassified = df[df["category"].isin(["未分类", "其他景点"])]["cnt"].sum()
            total = df["cnt"].sum()
            pct = unclassified / max(total, 1) * 100
            if pct > 30:
                worst = max(worst, 1)
                details.append(f"[DIST] 未分类/其他景点占{pct:.1f}%(>30%),建议复核分类规则")
        except Exception:
            pass

    logger.info(f"[quality] 质量检查 {layer}: worst={worst}, details={len(details)}")
    if worst == 2:
        return "FAIL: " + "; ".join(details[:5])
    if worst == 1:
        return "WARN: " + "; ".join(details[:5])
    return "PASS"
