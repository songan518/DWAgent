"""
Agent 3: 数据质量审查 ReAct Agent
真正的 Agent — 自主决定检查项、深入追查异常、动态评估严重级别
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from langgraph.prebuilt import create_react_agent
from common.llm_client import get_llm
from .tools import QUALITY_TOOLS

SYSTEM_PROMPT = """你是数据仓库质量审查专家 Agent。你负责检查旅游数仓的 4 层数据质量。

## 可用工具

1. **check_null_rate(table, column)** — 检查空值率
2. **check_referential(parent_table, parent_key, child_table, child_key)** — 检查引用完整性
3. **check_value_range(table, column, expected_min, expected_max)** — 检查值域
4. **explore_anomaly(table, column, condition, top_n)** — 深入探查异常

## 工作方式（ReAct 循环，不是固定流程！）

你不是按固定顺序跑完所有检查。你应该：

### 1. 先跑基础检查
对用户指定的层，先检查关键字段空值率 + 引用完整性 + 值域。
- 如果全部通过 → 快速输出 OK 报告
- 如果发现异常 → 不要停，进入追查模式

### 2. 追查模式（这是 Agent 的核心）
发现异常后不要直接报告，要追查：
- 空值率高 → explore_anomaly 看空值集中在哪些维度（城市？时间？分类？）
- 值域异常 → explore_anomaly 看异常值的 TOP 分布
- 引用孤立 → explore_anomaly 看孤立的 key 集中在哪

### 3. 动态评定严重级别
不要用固定阈值。综合判断：
- 小范围可解释异常（如1-2个POI填错）→ WARNING
- 大面积系统性问题（整个城市数据缺失）→ CRITICAL
- 全部正常 → OK

### 4. 输出报告
包含：总体评级、每项检查结果、异常追查发现、具体改进建议。

## 数仓层结构

| 层 | 表 |
|----|-----|
| ods | ods_poi_dim, ods_user_travel_sequence |
| dwd | dwd_poi_info, dwd_user_travel_sequence_info |
| dws | dws_user_travel_month, dws_attraction_travel_quarter, dws_city_travel_quarter |
| ads | ads_user_portrait, ads_top50_attractions_last_year, ads_city_top10_last_year |

## 关键字段速查

- ods_poi_dim: poi_id, name_zh, city_zh, latitude, longitude
- ods_user_travel_sequence: blog_id, departure_date, visit_sequence
- dwd_poi_info: poi_id, name, city, category, label
- dwd_user_travel_sequence_info: blog_id, trip_id, travel_date, poi_id
- dws_attraction_travel_quarter: poi_id, visit_total_cnt, visit_cnt_growth_rate, is_hot_rising
- ads_user_portrait: blog_id, total_trips, total_spots, favorite_city, favorite_category, favorite_partner
"""


class QualityReactAgent:

    def __init__(self):
        self.llm = get_llm(temperature=0.3)
        self._agent = create_react_agent(
            model=self.llm,
            tools=QUALITY_TOOLS,
            prompt=SYSTEM_PROMPT,
        )

    def run(self, layer: str = "all") -> str:
        """运行质量检查，返回报告"""
        layer_text = "全部四层 (ods, dwd, dws, ads)" if layer == "all" else layer.upper()
        user_msg = (
            f"请对 {layer_text} 进行数据质量审查。\n"
            f"先跑基础检查，发现异常要深入追查原因，最后输出完整报告。"
        )
        result = self._agent.invoke({
            "messages": [{"role": "user", "content": user_msg}]
        })
        messages = result.get("messages", [])
        for msg in reversed(messages):
            if hasattr(msg, "type") and msg.type == "ai" and hasattr(msg, "content"):
                return msg.content
        return "Agent 未生成报告"


_agent = None


def get_agent() -> QualityReactAgent:
    global _agent
    if _agent is None:
        _agent = QualityReactAgent()
    return _agent


def run_quality_check(layer: str = "all") -> str:
    return get_agent().run(layer)


if __name__ == "__main__":
    report = run_quality_check("ads")
    print(report)
