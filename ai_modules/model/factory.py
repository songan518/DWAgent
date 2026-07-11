from abc import ABC, abstractmethod
from typing import Optional, List
from langchain_core.embeddings import Embeddings
from langchain_community.chat_models.tongyi import BaseChatModel, ChatTongyi
from utils.config_handler import agent_conf, chroma_conf

import dashscope


class DashScopeMultiModalEmbeddings(Embeddings):
    """DashScope 多模态 Embedding，实现 LangChain Embeddings 接口"""

    def __init__(self, model: str = None):
        self.model = model or chroma_conf["embedding_model"]
        self.model = model

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        results = []
        for text in texts:
            resp = dashscope.MultiModalEmbedding.call(
                model=self.model,
                input=[{"text": text}],
            )
            if resp.status_code == 200:
                results.append(resp.output["embeddings"][0]["embedding"])
            else:
                raise RuntimeError(
                    f"Embedding failed: {resp.code} - {resp.message}"
                )
        return results

    def embed_query(self, text: str) -> List[float]:
        return self.embed_documents([text])[0]


class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        pass


class ChatModelFactory(BaseModelFactory):
    def generator(self) -> Optional[BaseChatModel | Embeddings]:
        return ChatTongyi(model=agent_conf['model_name'])


class EmbeddingsFactory(BaseModelFactory):
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        return DashScopeMultiModalEmbeddings(chroma_conf["embedding_model"])


chat_model = ChatModelFactory().generator()
embed_model = EmbeddingsFactory().generator()
