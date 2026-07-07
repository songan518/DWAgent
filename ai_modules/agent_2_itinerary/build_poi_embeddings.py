"""
构建景点 FAISS 向量索引（用于 Agent 2 智能路线推荐）

运行: python build_poi_embeddings.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from langchain_core.documents import Document
from langchain_community.vectorstores import FAISS
from common.llm_client import get_embeddings
from common.hive_connector import table

INDEX_DIR = Path(__file__).parent / "poi_index"


def build():
    print("=" * 60)
    print("Building POI Embedding Index for Itinerary Agent")
    print("=" * 60)

    # 1. 从 Hive 读取景点数据
    print("\n[1] Reading POI data from Hive...")
    df = table("dwd.dwd_poi_info")
    print(f"    Loaded {len(df)} POIs")

    # 2. 构建 Document
    print("[2] Building documents...")
    documents = []
    for _, row in df.iterrows():
        labels = row.get("label", [])
        if isinstance(labels, str):
            labels = [labels]
        label_str = ", ".join(labels) if labels else "无标签"

        # page_content: 用于语义检索
        page_content = f"{row['name']} | {row['city']} | {label_str} | {row['category']}"

        # metadata: 用于 SelfQueryRetriever 结构化过滤
        metadata = {
            "poi_id": str(row["poi_id"]),
            "name": str(row["name"]),
            "city": str(row["city"]),
            "category": str(row["category"]),
            "labels": label_str,
        }

        documents.append(Document(page_content=page_content, metadata=metadata))

    print(f"    Created {len(documents)} documents")

    # 3. 批量生成 Embedding 并构建 FAISS
    print("[3] Generating embeddings in batches...")
    embeddings = get_embeddings()
    BATCH_SIZE = 100

    vectorstore = None
    for i in range(0, len(documents), BATCH_SIZE):
        batch = documents[i:i + BATCH_SIZE]
        if vectorstore is None:
            vectorstore = FAISS.from_documents(batch, embeddings)
        else:
            batch_vs = FAISS.from_documents(batch, embeddings)
            vectorstore.merge_from(batch_vs)
        print(f"    Batch {i // BATCH_SIZE + 1}/{(len(documents) + BATCH_SIZE - 1) // BATCH_SIZE} done ({min(i + BATCH_SIZE, len(documents))}/{len(documents)} POIs)")

    # 4. 保存
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(INDEX_DIR))
    print(f"\n[OK] POI FAISS index saved to: {INDEX_DIR}")

    # 5. 验证检索
    print("\n--- Verification ---")
    results = vectorstore.similarity_search("北京历史文化古迹", k=5)
    for r in results:
        print(f"  {r.metadata['name']} | {r.metadata['city']} | {r.metadata['category']}")


if __name__ == "__main__":
    build()
