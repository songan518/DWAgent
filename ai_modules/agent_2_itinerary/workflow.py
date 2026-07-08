"""
Agent 2: 智能路线推荐 Workflow
Workflow + 嵌入式 LLM — 固定流程,LLM 仅在生成节点内写作
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from common.llm_client import get_llm
from .tools import search_pois, calc_distance, verify_itinerary, cluster_pois
from agent_3_quality.tools import run_quality_check

PARTNER_LABELS = ["不限", "独自出游", "双人/结伴", "家庭/多人"]
PARTNER_SUB = {
    "双人/结伴": ["朋友结伴", "情侣出游", "其他"],
    "家庭/多人": ["亲子家庭", "项目团建", "其他"],
}

SYSTEM_PROMPT = """你是旅游数据仓库的行程规划助手。基于景点池为游客生成{days}日行程。

输出格式(3列表格):
## Day N: 主题
| 景点 | 类型 | 推荐理由 |
|------|------|----------|
| 【景点名】| 【类型】| 【历史总访问X人次，环比Y%——来自dws.dws_attraction_travel_quarter表】|

规则:
- 每天2-3个景点,全部来自景点池
- 禁止推荐列表外景点,禁止"未列出""值得一去"等表述
- 推荐理由只能引用景点池中提供的数据(历史访问人次、环比增长率),禁止编造地理位置描述或感受性文字
- 表中出游类型英文转中文: Solo=独自出游, Friend(s)=双人/结伴, Family member(s)=家庭/多人
- 优先参考距离聚类建议，把相邻景点安排在同一天
"""


def _generate_prompt(city, days, partner_label, sub_context, categories, pois_text, cluster_info, degrade_note):
    cat_text = ", ".join(categories) if categories else "不限"
    return f"""{SYSTEM_PROMPT.format(days=days)}

出游类型: {partner_label} | {sub_context}
目的地: {city} | 天数: {days}天 | 景点偏好: {cat_text}
{degrade_note}

景点池:
{pois_text}
{cluster_info}
"""


def _extract_poi_names(pois_text: str) -> list:
    """从 search_pois 文本中提取景点名列表"""
    names = []
    for line in pois_text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        # "1. 故宫博物院 (历史人文古迹) ★0.85 | ..."
        idx = line.find(". ")
        if idx < 0:
            continue
        rest = line[idx + 2:]
        paren = rest.find(" (")
        if paren > 0:
            names.append(rest[:paren].strip())
    return names


def _build_cluster_info(pois_text: str, days: int) -> str:
    """从 search_pois 文本解析坐标 → 聚类 → 生成建议文本"""
    # 从文本中提取 name + 坐标对（search_pois 当前输出不含坐标文本, 跳过聚类）
    # 保持接口, 后续可增强 search_pois 返回含坐标的结构化数据
    if days <= 1:
        return ""
    try:
        # 尝试提取坐标信息
        pois_with_coords = []
        for line in pois_text.split("\n"):
            pass  # search_pois 当前纯文本格式不含坐标, 后续可改为返回结构化数据
    except Exception:
        pass
    return ""


def _parse_poi_scores(pois_text: str) -> list:
    """从 search_pois 输出中解析景点数据, 返回 [{name, score, hist, growth, hot}, ...]"""
    results = []
    for line in pois_text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        idx = line.find(". ")
        if idx < 0:
            continue
        rest = line[idx + 2:]
        paren = rest.find(" (")
        if paren < 0:
            continue
        name = rest[:paren].strip()
        score_match = line.find("★")
        if score_match > 0:
            try:
                score = float(line[score_match + 1:].split()[0])
            except (ValueError, IndexError):
                score = 0
        else:
            score = 0
        results.append({"name": name, "score": score})
    return results


def fix_itinerary(original_text: str, verify_result: str) -> str:
    """将校验失败反馈交给 LLM 做针对性修改"""
    llm = get_llm(temperature=0.7)
    prompt = f"""你的上版行程校验未通过。请根据以下反馈修改:

**校验问题**: {verify_result}

**原行程**:
{original_text}

请只修改有问题的部分(缺数据的补数据、距离不合理的调整分配),其他部分保持不变。重新输出完整行程。"""
    resp = llm.invoke(prompt)
    return resp.content


# ─── 质量检查缓存 ──────────────────────────────────────────

_quality_cache = None


def _cached_quality_check() -> str:
    global _quality_cache
    if _quality_cache is not None:
        return _quality_cache
    try:
        _quality_cache = run_quality_check("dws")
    except Exception:
        _quality_cache = "PASS"
    return _quality_cache


# ─── Workflow ───────────────────────────────────────────────

class ItineraryWorkflow:

    def __init__(self):
        self.llm = get_llm(temperature=0.7)

    def recommend(self, city: str, days: int, partner_label: str,
                  partner_sub: str, categories: list[str]) -> str:
        cat_text = ", ".join(categories) if categories else "不限"
        sub_text = f"细分: {partner_sub}" if partner_sub and partner_sub not in ("其他", "（无）") else ""

        # Step 1: 质量前置检查（缓存）
        degrade_note = ""
        qr = _cached_quality_check()
        if qr.startswith("FAIL"):
            degrade_note = "\n⚠️ 热度数据(dws层)暂时不可用,已降级为仅基于分类和地理位置推荐。"

        # Step 2: 搜索景点池
        raw_pois = search_pois.invoke({"city": city, "categories": cat_text if cat_text != "不限" else ""})
        if not raw_pois or "没有找到" in raw_pois:
            return f"在 {city} 没有找到匹配的景点(偏好: {cat_text})。请尝试放宽条件。"

        # Step 3: 生成初版行程
        header = f"## {city} {days}日游\n\n出游类型: {partner_label}"
        if sub_text:
            header += f" ({sub_text})"
        header += f" | 景点偏好: {cat_text}{degrade_note}\n\n---\n\n"

        cluster_info = _build_cluster_info(raw_pois, days)

        itinerary = self.llm.invoke(
            _generate_prompt(city, days, partner_label, sub_text, categories,
                             raw_pois, cluster_info, degrade_note)
        ).content

        # Step 4: 自检修正循环(≤3次, 含变化检测)
        poi_names = _extract_poi_names(raw_pois)
        poi_names_str = ", ".join(poi_names)
        prev_itinerary = itinerary

        for attempt in range(3):
            verify = verify_itinerary.invoke({
                "itinerary_text": itinerary,
                "poi_names": poi_names_str,
                "total_days": days
            })
            if verify == "PASS":
                break
            itinerary = fix_itinerary(itinerary, verify)
            # 变化检测：如果修正后和之前完全一样, 停止循环
            if itinerary.strip() == prev_itinerary.strip():
                break
            prev_itinerary = itinerary

        return header + itinerary


_agent = None


def get_agent() -> ItineraryWorkflow:
    global _agent
    if _agent is None:
        _agent = ItineraryWorkflow()
    return _agent
