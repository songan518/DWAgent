"""
文件处理函数
1、md5相关；2、筛选合适文档；3、指定类型文档加载器；4、指定类型文件转document类型
"""
import os, hashlib
from langchain_community.document_loaders import TextLoader
from utils.logger_handler import logger

#==================md5相关==================
#功能：获取文件md5的十六进制字符串
def get_file_md5_hext(filepath):

    if not os.path.exists(filepath):
        logger.error(f"[md5计算]文件{filepath}不存在")
        return None

    if not os.path.isfile(filepath):
        logger.error(f"[md5计算]路径{filepath}不是文件")
        return None

    #创建md5对象
    md5_obj = hashlib.md5()

    chunk_size = 4096       #4kb分片，避免文件过大

    try:
        with open(filepath, 'rb') as f:     #分片模式必须二进制读写
            while chunk := f.read(chunk_size):
                md5_obj.update(chunk)
            md5_hex = md5_obj.hexdigest()
            return md5_hex
    except Exception as e:
        logger.error(f"计算文件{filepath}md5失败，{str(e)}")
        return None

#功能：检查 md5 是否已在记录文件中
def check_md5_hex(md5_for_check, md5_store):
    if not os.path.exists(md5_store):
        open(md5_store, "w", encoding="utf-8").close()
        return False

    with open(md5_store, "r", encoding="utf-8") as f:
        for line in f.readlines():
            line = line.strip()
            if line == md5_for_check:
                return True

    return False

#功能：将 md5 追加写入记录文件
def save_md5_hex(md5_hex, md5_store):
    with open(md5_store, "a", encoding="utf-8") as f:
        f.write(md5_hex + "\n")

#==================md5相关==================


#======================筛选指定类型文本内容 ======================

#返回文件夹内的文件路径列表（允许的文件后缀）
def listdir_with_allowed_type(path, allowed_types):
    files = []

    if not os.path.isdir(path):
        logger.error(f"[listdir_with_allowed_type]{path}不是文件夹")
        return allowed_types

    for f in os.listdir(path):
        if f.endswith(allowed_types):
            files.append(os.path.join(path, f))

    return tuple(files)     #转成元组不允许改变

#======================筛选指定类型文本内容 ======================


#==================指定类型内容加载器 ==================

def txt_loader(filepath):
    return TextLoader(filepath, encoding='utf-8').load()

#==================指定类型内容加载器 ==================


#=======指定后缀文件转成Document类型=======

def get_file_documents(path):
    if path.endswith("txt"):
        return txt_loader(path)
    return []

#=======指定后缀文件转成Document类型=======