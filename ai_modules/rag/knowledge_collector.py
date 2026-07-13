"""
Streamlit 启动时扫描昨天日志，提取踩坑经验写入 ChromaDB。
"""
import os, re
from datetime import datetime, timedelta
from model.factory import chat_model
from rag.vector_store import VectorStoreService
from utils.config_handler import chroma_conf
from utils.path_tool import get_abs_path
from utils.logger_handler import logger
from utils.prompt_loader import load_filter_prompt

# ─── 正则：场景判断代码+修正的sql+成功的sql ────────────────────
SUCCESS_PAT = re.compile(
    r"INFO.*?\[run_query\] 返回 (\d+) 行"
)

def regex_scan(log_text):

    #候选经验列表
    candidates = []
    lines = log_text.split("\n")

    for i in range(len(lines)):
        line = lines[i]

        #找执行错误的日志信息
        if "SQL执行错误" not in line:
            continue

        #取错误行的前2行到后1行作为错误信息上下文，方便llm判断场景
        error_block = "\n".join(lines[max(0, i - 2):i + 2])

        #往后看20行，看日志中怎么进行修复
        forward = lines[i:i + 20]

        fix_sql = None
        success = False

        for fl in forward:
            #排除当前行本身寻找修正后的sql
            if "执行SQL:" in fl and fl != line:
                fix_sql = fl

            #确认这个修正sql成功完成情况
            if fix_sql and "返回" in fl and SUCCESS_PAT.search(fl):
                success = True
                break

        #场景判断代码+修正的sql+成功的sql
        if fix_sql and success:
            block = error_block + "\n" + fix_sql + "\n" + fl
            candidates.append(block)

    return candidates


# ─── LLM 过滤 + 总结 ──────────────────────────────────────────

#得到llm过滤提示词
FILTER_PROMPT = load_filter_prompt()

def llm_filter(candidates):
    """用 LLM 判断每条候选是否值得总结。返回总结列表（已过滤 SKIP）"""

    #有用信息列表
    useful = []

    #对得到的块：场景判断代码+修正的sql+成功的sql进行处理
    for block in candidates:
        try:

            #使用.format()替换占位符、询问llm、得到回答
            prompt = FILTER_PROMPT.format(log_block=block[:2000])
            resp = chat_model.invoke(prompt)
            summary = resp.content.strip()

            #有用的summary注入useful列表
            if summary and summary.upper() != "SKIP":
                useful.append(summary)
                logger.info(f"[knowledge_collector] 新知识: {summary[:100]}")

            else:
                logger.debug(f"[knowledge_collector] 跳过")

        except Exception as e:
            logger.error(f"[knowledge_collector] LLM过滤失败: {str(e)[:100]}")

    return useful


# ─── 写入 ChromaDB ────────────────────────────────────────────
KNOWLEDGE_STORE = get_abs_path(chroma_conf["knowledge_store"])

def add_to_chroma(knowledge_items):
    if not knowledge_items:
        return

    os.makedirs(KNOWLEDGE_STORE, exist_ok=True)

    filepath = os.path.join(KNOWLEDGE_STORE, f"log_{datetime.now().strftime('%Y%m%d')}.txt")
    with open(filepath, "w", encoding="utf-8") as f:
        for text in knowledge_items:
            f.write(f"## 日志经验\n{text}\n\n")

    VectorStoreService().load_document(KNOWLEDGE_STORE)


# ─── 入口 ─────────────────────────────────────────────────────

def collect():
    """扫描昨天日志，提取知识写入 ChromaDB。每天只跑一次。"""

    #获取昨日日志信息
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
    log_file = get_abs_path(f"logs/dw_agent_{yesterday}.log")

    #标记文件
    marker = get_abs_path(f"logs/.collected_{yesterday}")

    #昨日没有日志文件
    if not os.path.exists(log_file):
        return
    #有标记文件就不再清理
    if os.path.exists(marker):
        return

    with open(log_file, "r", encoding="utf-8") as f:
        log_text = f.read()

    # 第一道：正则
    candidates = regex_scan(log_text)
    if not candidates:
        return

    # 第二道：LLM 过滤 + 总结
    knowledge = llm_filter(candidates)
    if not knowledge:
        return

    # 写入 ChromaDB
    add_to_chroma(knowledge)

    # 标记已处理
    open(marker, "w").close()