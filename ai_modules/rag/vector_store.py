import os
from langchain_chroma import Chroma
from model.factory import embed_model
from langchain_text_splitters import RecursiveCharacterTextSplitter
from utils.config_handler import chroma_conf
from utils.file_handler import get_file_md5_hext, txt_loader, listdir_with_allowed_type
from utils.logger_handler import logger
from utils.path_tool import get_abs_path

PERSIST_DIR = get_abs_path(chroma_conf["persist_directory"])
SCHEMA_DOCS_DIR = get_abs_path(chroma_conf["schema_docs_store"])
MD5_STORE = get_abs_path(chroma_conf["md5_hex_store"])


class VectorStoreService:
    def __init__(self):
        self.vector_store = Chroma(
            collection_name=chroma_conf["collection_name"],
            embedding_function=embed_model,
            persist_directory=PERSIST_DIR,
        )

        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chroma_conf["chunk_size"],
            chunk_overlap=chroma_conf["chunk_overlap"],
            separators=chroma_conf["separators"],
            length_function=len
        )

    #功能：获取知识库片段，返回k个相关内容
    def get_retriever(self):
        return self.vector_store.as_retriever(
            search_kwargs={"k": chroma_conf["retrieval_k"]}
        )

    #功能：从数据文件夹读取数据，转为向量存入向量库（利用md5进行去重）
    def load_document(self, doc_dir=None):

        #向量知识库文件夹默认来自SCHEMA_DOCS_DIR
        if doc_dir is None:
            doc_dir = SCHEMA_DOCS_DIR

#------嵌套功能函数-----------------------------------------------------
        #功能：和md5库对比去重
        def check_md5_hex(md5_for_check):
            if not os.path.exists(MD5_STORE):
                open(MD5_STORE, "w", encoding="utf-8").close()
                return False

            with open(MD5_STORE, "r", encoding="utf-8") as f:
                for line in f.readlines():
                    line = line.strip()
                    if line == md5_for_check:
                        return True

                return False

        #功能：存入md5库
        def save_md5_hex(md5_hex):
            with open(MD5_STORE, "a", encoding="utf-8") as f:
                f.write(md5_hex + "\n")

        #功能：对指定后缀文件进行处理
        def get_file_documents(path):
            if path.endswith("txt"):
                return txt_loader(path)
            return []

# ----函数主体-------------------------------------------------------------

        #拿到可处理的文件路径
        allowed_files_path= listdir_with_allowed_type(
            doc_dir,
            tuple(chroma_conf["allow_knowledge_file_types"])
        )

        for path in allowed_files_path:
            #获取文件的md5
            md5_hex = get_file_md5_hext(path)

            #检查
            if check_md5_hex(md5_hex):
                logger.info(f"[加载知识库] {path} 已存在，跳过")
                continue

            try:
                #转文档
                doc = get_file_documents(path)

                if not doc:
                    logger.warning(f"[加载知识库]{path}文件内没有有效文本内容")
                    continue

                #切割文档
                split_doc = self.splitter.split_documents(doc)

                if not split_doc:
                    logger.warning(f"[加载知识库] {path} 分片后为空")
                    continue

                #存入向量库
                self.vector_store.add_documents(split_doc)

                #存入md5库
                save_md5_hex(md5_hex)

                logger.info(f"[加载知识库] {path} 加载成功")
            except Exception as e:
                logger.error(f"[加载知识库] {path} 加载失败: {str(e)}", exc_info=True)


if __name__ == '__main__':
    vs = VectorStoreService()
    vs.load_document()
    retriever = vs.get_retriever()
    res = retriever.invoke("城市热度")
    for r in res:
        print(r.page_content[:200])
        print("---")
