import os
from abc import ABC, abstractmethod
from langchain_community.embeddings import DashScopeEmbeddings
from langchain_openai import ChatOpenAI
from utils.config_handler import agent_conf, chroma_conf


class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self):
        pass


class ChatModelFactory(BaseModelFactory):
    def generator(self):
        return ChatOpenAI(
            model=agent_conf["chat_model"],
            api_key=os.getenv("DASHSCOPE_API_KEY"),
            base_url=agent_conf["base_url"]
        )


class EmbeddingsFactory(BaseModelFactory):
    def generator(self):
        return DashScopeEmbeddings(model=chroma_conf["embedding_model"])


chat_model = ChatModelFactory().generator()
embed_model = EmbeddingsFactory().generator()
