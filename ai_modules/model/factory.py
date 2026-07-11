from abc import ABC, abstractmethod
from typing import Optional
from langchain_core.embeddings import Embeddings
from langchain_community.chat_models.tongyi import BaseChatModel, ChatTongyi
from langchain_community.embeddings import DashScopeEmbeddings
from utils.config_handler import agent_conf

# embedding 模型优先级列表（来自 model_beiyong）
# 遇到 URL 错误时依次向下选取
EMBED_MODEL_LIST = [
    "tongyi-embedding-vision-plus-2026-03-06",
    "tongyi-embedding-vision-flash-2026-03-06",
    "tongyi-embedding-vision-flash",
    "multimodal-embedding-v1",
    "qwen3-vl-embedding",            # 最后兜底
]
EMBED_MODEL = EMBED_MODEL_LIST[0]    # 默认选第一个

class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        pass

class ChatModelFactory(BaseModelFactory):
    def generator(self) -> Optional[BaseChatModel | Embeddings]:
        return ChatTongyi(model=agent_conf['model_name'])

class EmbeddingsFactory(BaseModelFactory):
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        return DashScopeEmbeddings(model=EMBED_MODEL)

chat_model = ChatModelFactory().generator()
embed_model = EmbeddingsFactory().generator()
