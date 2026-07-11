"""
Schema 知识库总结服务：用户提问 → 检索 → 提交给模型总结回复
"""
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from model.factory import chat_model
from rag.vector_store import VectorStoreService
from utils.prompt_loader import load_rag_prompt
from utils.logger_handler import logger


class RagSummarizeService:
    def __init__(self):
        self.vector_store = VectorStoreService()
        self.vector_store.load_document()    # 首次初始化时加载知识文档
        self.retriever = self.vector_store.get_retriever()
        self.prompt_text = load_rag_prompt()
        self.prompt_template = PromptTemplate.from_template(self.prompt_text)
        self.model = chat_model
        self.chain = self._init_chain()

    def _init_chain(self):
        chain = self.prompt_template | self.model | StrOutputParser()
        return chain

    def rag_summarize(self, query: str) -> str:
        # 检索参考资料
        context_docs = self.retriever.invoke(query)

        # 拼接字符串
        context = ""
        for i, doc in enumerate(context_docs, 1):
            context += f"[参考资料{i}]: {doc.page_content} | 来源: {doc.metadata}\n"

        logger.info(f"[RAG] 查询: {query[:100]} | 检索到 {len(context_docs)} 条参考资料")

        return self.chain.invoke({
            "input": query,
            "context": context,
        })


_schema_rag = None


def get_schema_rag() -> RagSummarizeService:
    """延迟初始化单例"""
    global _schema_rag
    if _schema_rag is None:
        _schema_rag = RagSummarizeService()
    return _schema_rag


if __name__ == '__main__':
    rag = RagSummarizeService()
    print(rag.rag_summarize("城市季度热度表怎么查"))
