"""
创建VectorStore类
类内函数如下
1、获取query相关知识文档
2、删去Chroma中对应source的所有内容
3、删去指定路径上已不存在的文件在Chroma中的旧数据
4、文件加载进Chroma
"""

from langchain_chroma import Chroma
from model.factory import embed_model
from langchain_text_splitters import RecursiveCharacterTextSplitter
from utils.config_handler import chroma_conf
from utils.file_handler import get_file_md5_hext, get_file_documents, listdir_with_allowed_type, check_md5_hex, save_md5_hex
from utils.logger_handler import logger
from utils.path_tool import get_abs_path


PERSIST_DIR = get_abs_path(chroma_conf["persist_directory"])
SCHEMA_DOCS_DIR = get_abs_path(chroma_conf["schema_docs_store"])
MD5_STORE = get_abs_path(chroma_conf["md5_hex_store"])


class VectorStore:
    def __init__(self):
        self.chroma = Chroma(
            collection_name = chroma_conf["collection_name"],
            embedding_function = embed_model,
            persist_directory = PERSIST_DIR,
        )

        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size = chroma_conf["chunk_size"],
            chunk_overlap = chroma_conf["chunk_overlap"],
            separators = chroma_conf["separators"],
            length_function = len
        )

    #功能：获取知识库片段，返回k个相关内容
    def get_retriever(self):
        return self.chroma.as_retriever(
            search_kwargs={"k": chroma_conf["retrieval_k"]}
        )


    #功能：删去Chroma对应source的所有 chunk
    def delete_by_source(self, source):
        #寻找给定source的id
        ids = self.chroma.get(where={"source": source})["ids"]
        #对找到的id进行删除
        if ids:
            self.chroma.delete(ids)


    #功能：清掉指定路径上已不存在的文件在Chroma中的旧数据
    def clean_dead_sources(self, doc_dir):

        #拿到指定的所有文件路径（进行差集运算用集合类型）
        paths = set(
            listdir_with_allowed_type(doc_dir, tuple(chroma_conf["allow_knowledge_file_types"]))
        )

        #收集Chroma中所有source
        chroma_sources = set()
        for meta in self.chroma.get()["metadatas"]:
            #筛 无meta 以及 meta无source
            if meta and "source" in meta:
                chroma_sources.add(meta["source"])

        #磁盘已删除的 → 从 Chroma 清掉
        for source in (chroma_sources - paths):
            self.delete_by_source(source)
            logger.info(f"[加载知识库] 清理死文件: {source}")


    #功能：从数据文件夹读取数据，转为向量存入向量库（利用md5进行去重）
    def file_to_chroma(self, doc_dir=None):

        #向量知识库文件夹默认来自SCHEMA_DOCS_DIR(准备外部调用)
        if doc_dir is None:
            doc_dir = SCHEMA_DOCS_DIR

        #清掉磁盘上已不存在的文件在 Chroma 中的旧数据
        self.clean_dead_sources(doc_dir)

        #拿到可处理的文件路径
        allowed_files_path = listdir_with_allowed_type(
            doc_dir,
            tuple(chroma_conf["allow_knowledge_file_types"])
        )

        for path in allowed_files_path:

            #转md5,存在就跳过，包括未发生改动
            md5_hex = get_file_md5_hext(path)
            if check_md5_hex(md5_hex, MD5_STORE):
                logger.info(f"[加载知识库] {path} 已存在，跳过")
                continue

            try:
                #文件转文档
                doc = get_file_documents(path)

                if not doc:
                    logger.warning(f"[加载知识库]{path}文件内没有有效文本内容")
                    continue

                #切割文档
                split_doc = self.splitter.split_documents(doc)

                if not split_doc:
                    logger.warning(f"[加载知识库] {path} 分片后为空")
                    continue

                #清理该文件旧版本的向量数据（md5 已变说明内容修改）
                self.delete_by_source(path)

                #存入向量库
                self.chroma.add_documents(split_doc)

                #存入md5库
                save_md5_hex(md5_hex, MD5_STORE)

                logger.info(f"[加载知识库] {path} 加载成功")
            except Exception as e:
                logger.error(f"[加载知识库] {path} 加载失败: {str(e)}", exc_info=True)


if __name__ == '__main__':
    vs = VectorStore()
    vs.file_to_chroma()
    retriever = vs.get_retriever()
    res = retriever.invoke("城市热度")
    for r in res:
        print(r.page_content[:200])
        print("---")
