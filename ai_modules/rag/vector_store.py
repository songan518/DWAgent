import os
from langchain_chroma import Chroma
from langchain_core.documents import Document
from model.factory import embed_model
from langchain_text_splitters import RecursiveCharacterTextSplitter
from utils.config_handler import chroma_conf
from utils.logger_handler import logger
from utils.path_tool import get_abs_path


CHROMA_DIR = get_abs_path(chroma_conf["persist_directory"])
SCHEMA_DOCS_DIR = get_abs_path("data/schema_docs")
MD5_STORE = os.path.join(CHROMA_DIR, "md5.txt")


class VectorStoreService:
    def __init__(self):
        self.vector_store = Chroma(
            collection_name=chroma_conf["collection_name"],
            embedding_function=embed_model,
            persist_directory=CHROMA_DIR,
        )
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chroma_conf["chunk_size"],
            chunk_overlap=chroma_conf["chunk_overlap"],
            separators=chroma_conf["separators"],
            length_function=len
        )

    def get_retriever(self):
        return self.vector_store.as_retriever(
            search_kwargs={"k": chroma_conf["retrieval_k"]}
        )

    def load_document(self):
        """从 data/schema_docs/ 读取 .txt 文件，MD5 去重后写入向量库"""
        os.makedirs(os.path.dirname(MD5_STORE), exist_ok=True)

        def _check_md5(md5_hex: str) -> bool:
            if not os.path.exists(MD5_STORE):
                open(MD5_STORE, "w", encoding="utf-8").close()
                return False
            with open(MD5_STORE, "r", encoding="utf-8") as f:
                return md5_hex in {line.strip() for line in f}

        def _save_md5(md5_hex: str):
            with open(MD5_STORE, "a", encoding="utf-8") as f:
                f.write(md5_hex + "\n")

        # 收集所有 .txt 文件
        txt_files = []
        if os.path.isdir(SCHEMA_DOCS_DIR):
            for fname in os.listdir(SCHEMA_DOCS_DIR):
                if fname.endswith(".txt"):
                    txt_files.append(os.path.join(SCHEMA_DOCS_DIR, fname))

        if not txt_files:
            logger.warning("[加载知识库] schema_docs/ 中没有 .txt 文件")
            return

        import hashlib

        for path in txt_files:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()

            if not content.strip():
                logger.warning(f"[加载知识库] {path} 文件为空，跳过")
                continue

            md5_hex = hashlib.md5(content.encode("utf-8")).hexdigest()

            if _check_md5(md5_hex):
                logger.info(f"[加载知识库] {os.path.basename(path)} 已存在，跳过")
                continue

            try:
                doc = Document(page_content=content, metadata={"source": os.path.basename(path)})
                chunks = self.splitter.split_documents([doc])

                if not chunks:
                    logger.warning(f"[加载知识库] {os.path.basename(path)} 分片后为空")
                    continue

                self.vector_store.add_documents(chunks)
                _save_md5(md5_hex)
                logger.info(f"[加载知识库] {os.path.basename(path)} 加载成功 ({len(chunks)} 片段)")
            except Exception as e:
                logger.error(f"[加载知识库] {os.path.basename(path)} 加载失败: {str(e)}", exc_info=True)


if __name__ == '__main__':
    vs = VectorStoreService()
    vs.load_document()
    retriever = vs.get_retriever()
    res = retriever.invoke("城市热度")
    for r in res:
        print(r.page_content[:200])
        print("---")
