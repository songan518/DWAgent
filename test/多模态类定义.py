from abc import ABC, abstractmethod
from typing import Optional
from langchain_community.chat_models.tongyi import BaseChatModel
from langchain_core.embeddings import Embeddings
from utils.config_handler import chroma_conf
from utils.logger_handler import logger
import dashscope

class DashScopeMultiModalEmbeddings(Embeddings):
    """DashScope 多模态 Embedding，实现 LangChain Embeddings 接口"""

    def __init__(self, model = None):
        self.model = model or chroma_conf["embedding_model"]

    def embed_documents(self, texts):
        resp = dashscope.MultiModalEmbedding.call(
            model=self.model,
            input=[{"text": t} for t in texts],
        )

        if resp.status_code == 200:     #表示成功
            return [e["embedding"] for e in resp.output["embeddings"]]
        logger.error(f"[embedding模型调用]调用错误，错误信息{resp.code} - {resp.message}")
        raise RuntimeError

    def embed_query(self, text):
        return self.embed_documents([text])[0]

class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        pass

class EmbeddingsFactory(BaseModelFactory):
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        return DashScopeMultiModalEmbeddings(chroma_conf["embedding_model"])