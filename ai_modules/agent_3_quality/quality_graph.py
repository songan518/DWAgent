"""
Agent 3: 数据质量监控 — LangGraph 状态机

运行: python quality_graph.py
"""
import sys
from pathlib import Path
from typing import TypedDict, List

sys.path.insert(0, str(Path(__file__).parent.parent))

from langgraph.graph import StateGraph, END
from common.hive_connector import query
from common.llm_client import get_llm


# ─── State ───────────────────────────────────────────────────────

class QualityState(TypedDict):
    layer: str                     # 检查的层: ods/dwd/dws/ads
    tables: List[str]              # 该层的表名
    checks: dict                   # {table: {check_name: {status, value, threshold}}}
    overall_severity: str          # OK / WARNING / CRITICAL
    report: str                    # 最终中文报告


# ─── 各层表定义 ──────────────────────────────────────────────────

LAYER_TABLES = {
    "ods": ["ods.ods_poi_dim", "ods.ods_user_travel_sequence"],
    "dwd": ["dwd.dwd_poi_info", "dwd.dwd_user_travel_sequence_info"],
    "dws": ["dws.dws_user_travel_month", "dws.dws_attraction_travel_quarter", "dws.dws_city_travel_quarter"],
    "ads": ["ads.ads_user_portrait", "ads.ads_top50_attractions_last_year", "ads.ads_city_top10_last_year"],
}

# 每个表的关键字段（空值率检查）
KEY_COLUMNS = {
    "ods.ods_poi_dim": ["poi_id", "name_zh", "city_zh"],
    "ods.ods_user_travel_sequence": ["blog_id", "departure_date", "visit_sequence"],
    "dwd.dwd_poi_info": ["poi_id", "name", "city", "category"],
    "dwd.dwd_user_travel_sequence_info": ["blog_id", "travel_date", "poi_id"],
    "dws.dws_user_travel_month": ["blog_id"],
    "dws.dws_attraction_travel_quarter": ["poi_id", "name", "city"],
    "dws.dws_city_travel_quarter": ["city"],
    "ads.ads_user_portrait": ["blog_id", "user_level", "user_status"],
    "ads.ads_top50_attractions_last_year": ["poi_id", "year_quarter"],
    "ads.ads_city_top10_last_year": ["city", "year_quarter"],
}


# ─── Check Nodes ─────────────────────────────────────────────────

def validate_completeness(state: QualityState) -> QualityState:
    """检查各表关键字段的空值率"""
    results = {}
    for table in state["tables"]:
        cols = KEY_COLUMNS.get(table, [])
        table_results = {}
        for col in cols:
            try:
                df = query(f"""
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END) AS nulls
                    FROM {table}
                """)
                null_rate = float(df["nulls"].values[0]) / max(float(df["total"].values[0]), 1)
                table_results[col] = {
                    "status": "PASS" if null_rate < 0.02 else ("WARN" if null_rate < 0.05 else "FAIL"),
                    "value": round(null_rate, 4),
                    "threshold": 0.05,
                    "detail": f"{col}: {null_rate*100:.2f}% 空值"
                }
            except Exception as e:
                table_results[col] = {"status": "ERROR", "value": None, "detail": str(e)[:200]}
        results[table] = table_results

    state["checks"] = results
    print(f"  [completeness] checked {len(state['tables'])} tables")
    return state


def validate_consistency(state: QualityState) -> QualityState:
    """检查引用完整性"""
    checks = state.get("checks", {})

    # DWD User 的 poi_id 是否都在 DWD POI 中
    try:
        df = query("""
            SELECT COUNT(DISTINCT u.poi_id) AS orphan_poi
            FROM dwd.dwd_user_travel_sequence_info u
            LEFT JOIN dwd.dwd_poi_info p ON u.poi_id = p.poi_id
            WHERE p.poi_id IS NULL
        """)
        orphan = int(df["orphan_poi"].values[0])
        df_total = query("SELECT COUNT(DISTINCT poi_id) AS cnt FROM dwd.dwd_user_travel_sequence_info")
        total = int(df_total["cnt"].values[0])
        rate = orphan / max(total, 1)

        checks["_referential"] = {
            "check": "poi_id 引用完整性 (DWD User → DWD POI)",
            "status": "FAIL" if rate > 0.05 else ("WARN" if rate > 0.02 else "PASS"),
            "value": round(rate, 4),
            "detail": f"孤立 poi_id: {orphan}/{total} ({rate*100:.2f}%)"
        }
    except Exception as e:
        checks["_referential"] = {"status": "ERROR", "detail": str(e)[:200]}

    # 检查景点分类是否稳定（"未分类"占比是否突然增大）
    try:
        df = query("""
            SELECT category, COUNT(*) AS cnt
            FROM dwd.dwd_poi_info
            WHERE category IN ('未分类', '其他景点')
            GROUP BY category
        """)
        for _, row in df.iterrows():
            checks[f"_category_{row['category']}"] = {
                "check": f"景点分类 '{row['category']}' 占比",
                "status": "WARN",
                "value": int(row["cnt"]),
                "detail": f"'{row['category']}' 分类有 {row['cnt']} 个景点，建议人工复核"
            }
    except Exception:
        pass

    state["checks"] = checks
    print(f"  [consistency] checked referential integrity")
    return state


def validate_accuracy(state: QualityState) -> QualityState:
    """检查数值范围合理性"""
    checks = state.get("checks", {})

    # 年份范围
    try:
        df = query("SELECT MIN(travel_year) AS mn, MAX(travel_year) AS mx FROM dwd.dwd_user_travel_sequence_info")
        mn, mx = int(df["mn"].values[0]), int(df["mx"].values[0])
        checks["_year_range"] = {
            "check": "年份范围 (应: 2011-2021)",
            "status": "PASS" if (2010 <= mn <= 2011 and 2021 <= mx <= 2022) else "FAIL",
            "value": f"{mn}-{mx}",
            "detail": f"实际年份范围: {mn}-{mx}, 预期: 2011-2021"
        }
    except Exception as e:
        checks["_year_range"] = {"status": "ERROR", "detail": str(e)[:200]}

    # 环比增长率不应离谱（>500%）
    try:
        df = query("""
            SELECT MAX(ABS(visit_cnt_growth_rate)) AS max_growth
            FROM dws.dws_attraction_travel_quarter
            WHERE visit_cnt_growth_rate IS NOT NULL
        """)
        max_growth = float(df["max_growth"].values[0])
        checks["_growth_rate"] = {
            "check": "环比增长率范围 (不应>500%)",
            "status": "FAIL" if max_growth > 5.0 else "PASS",
            "value": round(max_growth, 2),
            "detail": f"最大增长率为 {max_growth*100:.1f}%"
        }
    except Exception:
        pass

    state["checks"] = checks
    print(f"  [accuracy] checked value ranges")
    return state


def assess_severity(state: QualityState) -> QualityState:
    """根据检查结果评估总体严重程度"""
    has_critical = False
    has_warning = False

    for table, table_checks in state["checks"].items():
        if isinstance(table_checks, str):
            continue
        if not isinstance(table_checks, dict):
            continue
        for check_name, check_data in table_checks.items():
            if isinstance(check_data, str):
                continue
            if not isinstance(check_data, dict):
                continue
            status = check_data.get("status", "PASS")
            if status == "FAIL" or status == "ERROR":
                has_critical = True
            elif status == "WARN":
                has_warning = True

    if has_critical:
        state["overall_severity"] = "CRITICAL"
    elif has_warning:
        state["overall_severity"] = "WARNING"
    else:
        state["overall_severity"] = "OK"

    print(f"  [severity] {state['overall_severity']}")
    return state


def generate_report(state: QualityState) -> QualityState:
    """用 LLM 生成中文质量报告"""
    # 构建数据摘要
    summary_lines = [f"检查层级: {state['layer']}"]
    summary_lines.append(f"表数量: {len(state['tables'])}")
    summary_lines.append(f"总体评级: {state['overall_severity']}")
    summary_lines.append("")

    for table, table_checks in state["checks"].items():
        summary_lines.append(f"\n## {table}")
        if not isinstance(table_checks, dict):
            summary_lines.append(f"  {str(table_checks)[:100]}")
            continue
        for check_name, check_data in table_checks.items():
            if isinstance(check_data, str):
                summary_lines.append(f"  {check_data[:100]}")
                continue
            if not isinstance(check_data, dict):
                summary_lines.append(f"  {str(check_data)[:100]}")
                continue
            status_icon = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]", "ERROR": "[ERR]"}.get(
                check_data.get("status", "?"), "[?]"
            )
            summary_lines.append(f"  {status_icon} {check_data.get('detail', check_name)}")

    data_summary = "\n".join(summary_lines)

    # LLM 生成报告
    try:
        llm = get_llm(temperature=0.3)
        resp = llm.invoke(
            "你是数据质量监控专家。根据以下检查结果生成简洁中文报告（200字以内），包括: 总体评价、主要问题、改进建议。\n\n" + data_summary
        )
        report = f"## 数据质量报告 -- {state['layer'].upper()} 层\n\n"
        report += f"**总体评级: {state['overall_severity']}**\n\n"
        report += f"{resp.content}\n\n"
        report += f"---\n\n### 详细检查结果\n{data_summary}"
    except Exception:
        report = f"## 📊 数据质量报告 — {state['layer'].upper()} 层\n\n**总体评级: {state['overall_severity']}**\n\n{data_summary}"

    state["report"] = report
    return state


# ─── Build Graph ─────────────────────────────────────────────────

def build_quality_graph():
    """构建 LangGraph 状态机"""
    workflow = StateGraph(QualityState)

    # 添加节点
    workflow.add_node("validate_completeness", validate_completeness)
    workflow.add_node("validate_consistency", validate_consistency)
    workflow.add_node("validate_accuracy", validate_accuracy)
    workflow.add_node("assess_severity", assess_severity)
    workflow.add_node("generate_report", generate_report)

    # 设置流程
    workflow.set_entry_point("validate_completeness")
    workflow.add_edge("validate_completeness", "validate_consistency")
    workflow.add_edge("validate_consistency", "validate_accuracy")
    workflow.add_edge("validate_accuracy", "assess_severity")

    # 条件边：所有级别都走 generate_report
    workflow.add_edge("assess_severity", "generate_report")
    workflow.add_edge("generate_report", END)

    return workflow.compile()


# ─── Public API ──────────────────────────────────────────────────

_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_quality_graph()
    return _graph


def run_quality_check(layer: str = "all") -> QualityState:
    """运行质量检查，返回最终状态"""
    graph = get_graph()

    if layer == "all":
        all_tables = []
        for tables in LAYER_TABLES.values():
            all_tables.extend(tables)
        initial_state = QualityState(
            layer="全层 (ODS+DWD+DWS+ADS)",
            tables=all_tables,
            checks={},
            overall_severity="OK",
            report="",
        )
    else:
        initial_state = QualityState(
            layer=layer.upper(),
            tables=LAYER_TABLES.get(layer, []),
            checks={},
            overall_severity="OK",
            report="",
        )

    final_state = graph.invoke(initial_state)
    return final_state


if __name__ == "__main__":
    result = run_quality_check("ads")
    print(result["report"])
