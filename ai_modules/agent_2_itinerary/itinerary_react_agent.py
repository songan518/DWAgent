"""
Agent 2: 智能路线规划 ReAct Agent
真正的 Agent — 搜索→生成→自检→修正→输出
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from langgraph.prebuilt import create_react_agent
from common.llm_client import get_llm
from .tools import ITINERARY_TOOLS
from agent_3_quality.tools import run_quality_check

SYSTEM_PROMPT = """你是旅游数据仓库的行程规划 Agent。你的工具：

1. **search_pois** — 搜索景点池（按城市+分类，返回评分排序的景点）
2. **calc_distance** — 计算两景点间距离
3. **verify_itinerary** — 校验行程是否合规

## 工作方式（ReAct 循环）

### 第一步: 搜索
调用 search_pois 获取景点素材池。

### 第二步: 生成初版行程
基于景点池生成 {days} 日行程，输出格式为 4 列表格：
```
## Day N: 主题
| 景点 | 类型 | 景点简介 | 推荐理由 |
|------|------|----------|----------|
| 【景点名】| 【类型】| 【客观简介】| 【历史总访问X人次，环比+Y%——来自dws表】|
```

### 第三步: 自检
调用 verify_itinerary 校验行程，传入你生成的行程文本 + 景点名列表（逗号分隔）。
- PASS → 输出最终行程
- 校验失败 → 根据错误描述修正，回到第二步

### 第四步: 距离检查
对每天的相邻景点调用 calc_distance，如果距离 > 50km 或路线明显不合理（跨区域折返），重新分配景点到不同天。

## 关键约束
- 只能推荐 search_pois 返回的景点，绝不编造
- 禁止使用"未列出"、"值得一去"等变相推荐
- 推荐理由必须引用具体数据（历史总访问人次 + 环比增长率）
- 表中出游类型英文转中文: Solo=独自出游, Friend(s)=双人/结伴, Family member(s)=家庭/多人

## 数据来源
- 景点列表 → dwd.dwd_poi_info
- 历史总访问、环比增长率 → dws.dws_attraction_travel_quarter
- 评分 = 历史总人次(60%) + 环比增长率(40%)，min-max归一化
"""

PARTNER_LABELS = ["不限", "独自出游", "双人/结伴", "家庭/多人"]
PARTNER_SUB = {
    "双人/结伴": ["朋友结伴", "情侣出游", "其他"],
    "家庭/多人": ["亲子家庭", "项目团建", "其他"],
}


class ItineraryReactAgent:

    def __init__(self):
        self.llm = get_llm(temperature=0.7)
        self._agent = create_react_agent(
            model=self.llm,
            tools=ITINERARY_TOOLS,
            prompt=SYSTEM_PROMPT,
        )

    def recommend(self, city: str, days: int, partner_label: str,
                  partner_sub: str, categories: list[str]) -> str:
        """生成行程，返回 Markdown"""
        cat_text = ", ".join(categories) if categories else "不限"
        sub_text = f"细分: {partner_sub}" if partner_sub and partner_sub not in ("其他", "（无）") else ""

        # 前置质量检查：dws 热度数据是否可用
        degrade_note = ""
        try:
            qr = run_quality_check("dws")
            if qr.startswith("FAIL"):
                degrade_note = (
                    "\n⚠️ 热度数据(dws层)暂时不可用，请降级推荐："
                    "不引用热度数字，仅基于景点分类和地理位置生成行程。"
                    "告知用户'当前推荐基于景点分类和地理位置，热度数据暂时不可用'。\n"
                )
        except Exception:
            pass  # 质量检查不可用时静默跳过

        user_msg = (
            f"请为以下需求规划行程:\n"
            f"目的地: {city}\n天数: {days}天\n"
            f"出游类型: {partner_label} {sub_text}\n"
            f"景点偏好: {cat_text}\n"
            f"仅1天行程时，如景点距离>50km无法跨天调整，请提示用户减少景点或延长天数。\n"
            f"{degrade_note}\n"
            f"请先搜索景点池，然后生成行程，再自检修正，最后输出。"
        )

        result = self._agent.invoke({
            "messages": [{"role": "user", "content": user_msg}]
        })

        messages = result.get("messages", [])
        final_text = ""
        for msg in reversed(messages):
            if hasattr(msg, "type") and msg.type == "ai" and hasattr(msg, "content"):
                final_text = msg.content
                break

        if not final_text:
            return "Agent 未能生成行程"

        header = f"## {city} {days}日游\n\n"
        header += f"出游类型: {partner_label}"
        if sub_text:
            header += f" ({sub_text})"
        header += f" | 景点偏好: {cat_text}\n\n---\n\n"
        return header + final_text


_agent = None


def get_agent() -> ItineraryReactAgent:
    global _agent
    if _agent is None:
        _agent = ItineraryReactAgent()
    return _agent
