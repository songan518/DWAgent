"""LLM 客户端 — 通义千问 (DashScope)"""
import os
import time
import requests
from typing import List
from dotenv import load_dotenv
from langchain_core.embeddings import Embeddings

load_dotenv()

_llm_instance = None
EMBED_MODEL = "qwen3-vl-embedding"  # 2560 dims, multimodal endpoint


def get_llm(temperature: float = 0.1):
    global _llm_instance
    if _llm_instance is not None:
        return _llm_instance

    api_key = os.environ.get("DASHSCOPE_API_KEY")
    if not api_key:
        raise RuntimeError("[llm_client] DASHSCOPE_API_KEY not set.")

    from langchain_openai import ChatOpenAI
    _llm_instance = ChatOpenAI(
        model="qwen3.7-max",
        api_key=api_key,
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        temperature=temperature,
        timeout=60,
        max_retries=2,
    )
    print(f"[llm_client] LLM ready: qwen3.7-max @ DashScope")
    return _llm_instance


class _VisionEmbeddings(Embeddings):
    """自定义 Embedding：使用 DashScope 多模态 API (qwen3-vl-embedding)"""

    def __init__(self, api_key: str, model: str = EMBED_MODEL):
        self.api_key = api_key
        self.model = model

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        url = "https://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        results = []
        # Batch by 10 to avoid oversized requests
        for i in range(0, len(texts), 10):
            batch = texts[i:i + 10]
            payload = {
                "model": self.model,
                "input": {"contents": [{"text": t} for t in batch]},
            }
            for attempt in range(3):
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=30)
                    if resp.status_code == 200:
                        data = resp.json()
                        results.extend([e["embedding"] for e in data["output"]["embeddings"]])
                        break
                    elif resp.status_code == 429:
                        time.sleep(2 ** attempt)
                    else:
                        msg = resp.json().get("message", resp.text)[:100]
                        raise RuntimeError(f"Embedding API error: {msg}")
                except requests.exceptions.RequestException:
                    if attempt == 2:
                        raise
                    time.sleep(2 ** attempt)
        return results

    def embed_query(self, text: str) -> List[float]:
        return self.embed_documents([text])[0]


def get_embeddings():
    api_key = os.environ.get("DASHSCOPE_API_KEY")
    if not api_key:
        raise RuntimeError("[llm_client] DASHSCOPE_API_KEY not set.")
    return _VisionEmbeddings(api_key)


def llm_available() -> bool:
    try:
        return get_llm() is not None
    except RuntimeError:
        return False


if __name__ == "__main__":
    llm = get_llm()
    resp = llm.invoke("用一句话介绍杭州西湖")
    print(f"LLM: {resp.content[:50]}...")
    emb = get_embeddings()
    v = emb.embed_query("测试")
    print(f"Embedding: {len(v)} dims OK")
