"""Schema 知识库检索工具"""
from langchain_core.tools import tool
from rag.rag_service import get_schema_rag
from utils.logger_handler import logger


@tool
def schema_lookup(query: str) -> str:
    """从数据仓库 schema 知识库中检索表结构、字段含义、SQL 陷阱和常见查询示例。
    当你需要了解某张表的结构、不确定 SQL 写法（如 MAP/ARRAY 类型怎么处理）、
    或需要知道业务规则（如 is_hot_rising 的判断标准）时使用此工具。

    示例查询:
    - "dws 层有哪些表"
    - "城市季度热度表怎么查"
    - "MAP 类型的字段怎么过滤"
    - "is_hot_rising 字段的含义"
    """
    logger.info(f"[schema_lookup] 查询: {query[:150]}")
    try:
        rag = get_schema_rag()
        result = rag.rag_summarize(query)
        logger.info(f"[schema_lookup] 返回结果 ({len(result)} 字符)")
        return result
    except Exception as e:
        logger.error(f"[schema_lookup] 检索失败: {str(e)}")
        return f"schema 检索失败: {str(e)[:200]}"
