import logging
from utils.path_tool import get_abs_path
import os
from datetime import datetime

#日志保存根目录
LOG_ROOT = get_abs_path("logs")

#确保日志目录存在
os.makedirs(LOG_ROOT, exist_ok=True)

#日志的格式配置
DEFAULT_LOG_FORMAT = logging.Formatter(
    #输出时间-名字-级别（error、info、debug。。。）-文件名：哪一行-日志正文
    '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
)

def get_logger(
        name = "dw_agent",
        console_level = logging.INFO,   #输出台级别
        file_level = logging.DEBUG,     #文件级别
        log_file = None
):
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    #避免重复添加handler
    if logger.handlers:
        return logger

    #控制台handler
    console_handler = logging.StreamHandler()           #创建控制台handler对象
    console_handler.setLevel(console_level)             #设置控制台输出级别
    console_handler.setFormatter(DEFAULT_LOG_FORMAT)    #设置格式

    logger.addHandler(console_handler)                  #添加handler对象

    #文件handler
    if not log_file:    #日志文件的存放路径
        log_file = os.path.join(LOG_ROOT, f"{name}_{datetime.now().strftime('%Y%m%d')}.log")

    file_handler = logging.FileHandler(log_file, encoding="utf-8")      #创建文件handler对象
    file_handler.setLevel(file_level)                                   #设置文件handler级别
    file_handler.setFormatter(DEFAULT_LOG_FORMAT)                       #设置格式

    logger.addHandler(file_handler)                     #添加handler对象

    return logger

#快捷获取日志器
logger = get_logger()

if __name__ == '__main__':
    logger.info("信息日志")
    logger.error("错误日志")
    logger.warning("警告日志")
    logger.debug("调试日志")
