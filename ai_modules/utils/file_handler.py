import os, hashlib
from langchain_community.document_loaders import TextLoader
from utils.logger_handler import logger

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

#返回文件夹内的文件路径列表（允许的文件后缀）
def listdir_with_allowed_type(path, allowed_types:tuple):
    files = []

    if not os.path.isdir(path):
        logger.error(f"[listdir_with_allowed_type]{path}不是文件夹")
        return allowed_types

    for f in os.listdir(path):
        if f.endswith(allowed_types):
            files.append(os.path.join(path, f))

    return tuple(files)     #转成元组不允许改变

def txt_loader(filepath:str):
    return TextLoader(filepath, encoding='utf-8').load()