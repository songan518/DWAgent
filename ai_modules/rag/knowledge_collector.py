"""
Streamlit 启动时扫描昨天日志，提取踩坑经验写入 ChromaDB。
"""
import os, re, hashlib
from datetime import datetime, timedelta

from model.factory import chat_model
from rag.vector_store import VectorStoreService, MD5_STORE
from langchain_core.documents import Document
from utils.path_tool import get_abs_path
from utils.logger_handler import logger

# ─── 正则：匹配 ERROR → 修正 → 成功的三连 ────────────────────

ERROR_PAT = re.compile(
    r"ERROR.*?\[run_query\] SQL执行错误:\s*(.+?)(?=\n\S)",
    re.DOTALL
)
FIX_PAT = re.compile(
    r"INFO.*?\[run_query\] 执行SQL:\s*(.+?)(?=\n\S)",
    re.DOTALL
)
SUCCESS_PAT = re.compile(
    r"INFO.*?\[run_query\] 返回 (\d+) 行"
)


def _regex_scan(log_text: str) -> list[str]:
    """扫日志，返回 SQL报错信息+修正后的SQL 串联的原文块"""
    candidates = []
    lines = log_text.split("\n")

    for i, line in enumerate(lines):
        if "SQL执行错误" not in line:
            continue

        # 找到错误行
        error_block = "\n".join(lines[max(0, i - 2):i + 2])

        # 在后续 20 行内找修正 SQL 和成功标记
        forward = lines[i:i + 20]
        fix_sql = None
        success = False
        for fl in forward:
            if "执行SQL:" in fl and fl != line:
                fix_sql = fl
            if fix_sql and "返回" in fl and SUCCESS_PAT.search(fl):
                success = True
                break

        if fix_sql and success:
            block = error_block + "\n" + fix_sql + "\n" + fl
            candidates.append(block)

    return candidates


# ─── LLM 过滤 + 总结 ──────────────────────────────────────────

FILTER_PROMPT = """你是一个数据仓库知识提炼器。分析以下 agent 执行日志，判断是否包含一条可复用的数据查询经验。

规则：
- 如果错误是 Docker 连接、网络超时、权限等环境问题 → 回复 SKIP
- 如果是 SQL 语法错误、类型不匹配、字段名错误等数据相关的问题，且后续被修正成功 → 用一句中文总结这条经验
- 经验的格式应为"在某表中/某字段上，需要如何操作才能避免什么错误"

日志：
{log_block}

回复（SKIP 或一句中文总结）："""


def _llm_filter(candidates: list[str]) -> list[str]:
    """用 LLM 判断每条候选是否值得总结。返回总结列表（已过滤 SKIP）"""
    useful = []
    for block in candidates:
        try:
            prompt = FILTER_PROMPT.format(log_block=block[:2000])
            resp = chat_model.invoke(prompt)
            summary = resp.content.strip()
            if summary and summary.upper() != "SKIP":
                useful.append(summary)
                logger.info(f"[knowledge_collector] 新知识: {summary[:100]}")
            else:
                logger.debug(f"[knowledge_collector] 跳过")
        except Exception as e:
            logger.error(f"[knowledge_collector] LLM过滤失败: {str(e)[:100]}")
    return useful


# ─── 写入 ChromaDB ────────────────────────────────────────────

def _add_to_chroma(knowledge_items: list[str]):
    """将知识片段写入 ChromaDB，MD5 去重"""
    vs = VectorStoreService()

    # 加载已有 MD5 记录
    existing_md5 = set()
    if os.path.exists(MD5_STORE):
        with open(MD5_STORE, "r", encoding="utf-8") as f:
            existing_md5 = {line.strip() for line in f}

    chunks_added = 0
    for text in knowledge_items:
        md5_hex = hashlib.md5(text.encode("utf-8")).hexdigest()
        if md5_hex in existing_md5:
            logger.debug(f"[knowledge_collector] 已存在，跳过: {text[:80]}")
            continue

        doc = Document(
            page_content=text,
            metadata={"source": f"log_{datetime.now().strftime('%Y%m%d')}"}
        )
        vs.vector_store.add_documents([doc])

        # 保存 MD5
        with open(MD5_STORE, "a", encoding="utf-8") as f:
            f.write(md5_hex + "\n")
        existing_md5.add(md5_hex)
        chunks_added += 1

    if chunks_added:
        logger.info(f"[knowledge_collector] 写入 {chunks_added} 条新知识")


# ─── 入口 ─────────────────────────────────────────────────────

def collect():
    """扫描昨天日志，提取知识写入 ChromaDB。每天只跑一次。"""
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
    log_file = get_abs_path(f"logs/dw_agent_{yesterday}.log")
    marker = get_abs_path(f"logs/.collected_{yesterday}")

    if not os.path.exists(log_file):
        return
    if os.path.exists(marker):
        return

    with open(log_file, "r", encoding="utf-8") as f:
        log_text = f.read()

    # 第一道：正则
    candidates = _regex_scan(log_text)
    if not candidates:
        return

    # 第二道：LLM 过滤 + 总结
    knowledge = _llm_filter(candidates)
    if not knowledge:
        return

    # 写入 ChromaDB
    _add_to_chroma(knowledge)

    # 标记已处理
    open(marker, "w").close()
