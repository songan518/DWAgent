# 数据质量检查工具（仅数据质量检查场景使用）
from langchain_core.tools import tool
from dataware.common.hive_connector import query
from utils.logger_handler import logger


@tool(description="功能: 检查字段空值率。入参: table(字符串)=库名.表名, column(字符串)=列名。出参: 文本。")
def qa_null_rate(table: str, column: str):
    try:

        df = query(f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END) AS nulls
            FROM {table}
        """)

        #计算空值信息
        total = int(df["total"].values[0])
        nulls = int(df["nulls"].values[0])
        rate = nulls / max(total, 1) * 100

        if rate < 2:
            level = "PASS"
        elif rate < 5:
            level = "WARN"
        else:
            level = "FAIL"

        logger.info(f"[quality] 空值检查 {table}.{column}: {rate:.2f}% [{level}]")
        return f"{table}.{column}: 总{total}行, 空{nulls}行, 空值率{rate:.2f}% [{level}]"

    except Exception as e:
        return f"[qa_null_rate]检查失败: {str(e)}"


@tool(description="功能: 检查外键引用完整性。入参: parent_table(字符串)=父表, parent_key(字符串)=父键, child_table(字符串)=子表, child_key(字符串)=外键。出参: 文本。")
def qa_referential(parent_table: str, parent_key: str, child_table: str, child_key: str):
    try:

        df = query(f"""
            SELECT COUNT(DISTINCT c.{child_key}) AS orphans
            FROM {child_table} c
            LEFT JOIN {parent_table} p ON c.{child_key} = p.{parent_key}
            WHERE p.{parent_key} IS NULL
        """)

        #计算孤儿数量
        orphans = int(df["orphans"].values[0])

        #计算孤儿占比
        df_t = query(f"SELECT COUNT(DISTINCT {child_key}) AS cnt FROM {child_table}")
        total = int(df_t["cnt"].values[0])
        rate = orphans / max(total, 1) * 100

        if rate < 5:
            level = "PASS"
        else:
            level = "FAIL"

        logger.info(f"[quality] 引用检查 {child_key}: 孤立{orphans}/{total} ({rate:.2f}%) [{level}]")
        return (f"{child_table}.{child_key} -> {parent_table}.{parent_key}: "
                f"孤立{orphans}/{total} ({rate:.2f}%) [{level}]")

    except Exception as e:
        return f"[qa_referential]检查失败: {str(e)}"


@tool(description="功能: 检查数值列值域范围。入参: table(字符串)=表名, column(字符串)=列名, expected_min(数字)=最小值, expected_max(数字)=最大值。出参: 文本。")
def qa_value_range(table: str, column: str, expected_min: float, expected_max: float):
    try:

        df = query(f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN {column} < {expected_min}
                             OR {column} > {expected_max} THEN 1 ELSE 0 END) AS outliers
            FROM {table}
            WHERE {column} IS NOT NULL
        """)

        #计算超出值占比信息
        total = int(df["total"].values[0])
        outliers = int(df["outliers"].values[0])
        rate = outliers / max(total, 1) * 100

        if rate < 1:
            level = "PASS"
        elif rate < 5:
            level = "WARN"
        else:
            level = "FAIL"

        logger.info(f"[quality] 值域检查 {table}.{column}: 异常{outliers}/{total} ({rate:.2f}%) [{level}]")
        return (f"{table}.{column}: 预期[{expected_min}, {expected_max}], "
                f"异常{outliers}/{total}行 ({rate:.2f}%) [{level}]")

    except Exception as e:
        return f"[qa_value_range]检查失败: {str(e)}"


@tool(description="功能: 检查主键唯一性。入参: table(字符串)=表名, pk_col(字符串)=主键列。出参: 文本。")
def qa_uniqueness(table: str, pk_col: str):
    try:

        df = query(f"""
            SELECT COUNT(*) AS total,
                   COUNT(DISTINCT {pk_col}) AS unique_cnt
            FROM {table}
        """)

        #计算主键重复率信息
        total = int(df["total"].values[0])
        unique_cnt = int(df["unique_cnt"].values[0])
        duplicates = total - unique_cnt
        rate = duplicates / max(total, 1) * 100

        if duplicates == 0:
            level = "PASS"
        else:
            level = "FAIL"

        logger.info(f"[quality] 唯一性检查 {table}.{pk_col}: 重复{duplicates} ({rate:.2f}%) [{level}]")
        return f"{table}.{pk_col}: 总{total}行, 唯一{unique_cnt}个, 重复{duplicates}个 ({rate:.2f}%) [{level}]"

    except Exception as e:
        return f"[qa_uniqueness]检查失败: {str(e)}"


@tool(description="功能: ETL层间行数对账。入参: table_a(字符串)=上游表, table_b(字符串)=下游表。出参: 文本。")
def qa_row_count(table_a: str, table_b: str):
    try:

        df_a = query(f"SELECT COUNT(*) AS cnt FROM {table_a}")
        df_b = query(f"SELECT COUNT(*) AS cnt FROM {table_b}")

        #计算下游值比率
        cnt_a = int(df_a["cnt"].values[0])
        cnt_b = int(df_b["cnt"].values[0])
        rate = cnt_b / max(cnt_a, 1) * 100

        if rate >= 100:
            level = "PASS"
        elif rate >= 90:
            level = "WARN"
        else:
            level = "FAIL"

        logger.info(f"[quality] 行数对账 {table_a}->{table_b}: {cnt_a}->{cnt_b} ({rate:.1f}%) [{level}]")
        return f"{table_a}->{table_b}: 上游{cnt_a}行, 下游{cnt_b}行, 保留率{rate:.1f}% [{level}]"

    except Exception as e:
        return f"[qa_row_count]检查失败: {str(e)}"


@tool(description="功能: 分类分布统计。入参: table(字符串)=表名, column(字符串)=分组列。出参: CSV。")
def qa_distribution(table: str, column: str):
    try:

        df = query(f"""
            SELECT {column}, COUNT(*) AS cnt,
                   ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER(), 2) AS pct
            FROM {table}
            GROUP BY {column}
            ORDER BY cnt DESC
            LIMIT 20
        """)

        if df is None or len(df) == 0:
            return "无数据"
        return df.to_csv(index=False)

    except Exception as e:
        return f"[qa_distribution]检查失败: {str(e)}"


@tool(description="功能: 异常钻取定位根因。入参: table(字符串)=表名, column(字符串)=分组列, condition(字符串,可选)=WHERE条件, top_n(整数,可选)=条数。出参: CSV。")
def qa_explore(table: str, column: str, condition: str = "", top_n: int = 10):

    group_clause = f"GROUP BY {column} ORDER BY cnt DESC LIMIT {top_n}"
    where = ""
    if condition:
        where = f"WHERE {condition}"

    try:

        sql = f"SELECT {column}, COUNT(*) AS cnt FROM {table} {where} {group_clause}"
        df = query(sql)

        if df is None or len(df) == 0:
            return "无异常数据"
        return df.to_csv(index=False)

    except Exception as e:
        return f"[qa_explore]探查失败: {str(e)}"


QUALITY_TOOLS = [qa_null_rate, qa_referential, qa_value_range,
                 qa_uniqueness, qa_row_count, qa_distribution,
                 qa_explore]
