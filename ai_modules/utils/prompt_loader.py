from utils.config_handler import prompts_conf
from utils.path_tool import get_abs_path
from utils.logger_handler import logger


def load_system_prompt():
    try:
        system_prompt_path = get_abs_path(prompts_conf["system_prompt_path"])
    except KeyError as e:
        logger.error(f"[load_system_prompt]在yaml配置中没有system_prompt_path配置项")
        raise e

    try:
        return open(system_prompt_path, "r", encoding="utf-8").read()
    except Exception as e:
        logger.error(f"[load_system_prompt]解析系统提示词出错，{str(e)}")
        raise e


def load_itinerary_prompt():
    try:
        itinerary_prompt_path = get_abs_path(prompts_conf["itinerary_prompt_path"])
    except KeyError as e:
        logger.error(f"[load_itinerary_prompt]在yaml配置中没有itinerary_prompt_path配置项")
        raise e

    try:
        return open(itinerary_prompt_path, "r", encoding="utf-8").read()
    except Exception as e:
        logger.error(f"[load_itinerary_prompt]解析系统提示词出错，{str(e)}")
        raise e


def load_query_prompt():
    try:
        query_prompt_path = get_abs_path(prompts_conf["query_prompt_path"])
    except KeyError as e:
        logger.error(f"[load_query_prompt]在yaml配置中没有query_prompt_path配置项")
        raise e

    try:
        return open(query_prompt_path, "r", encoding="utf-8").read()
    except Exception as e:
        logger.error(f"[load_query_prompt]解析系统提示词出错，{str(e)}")
        raise e


def load_filter_prompt():
    try:
        filter_prompt_path = get_abs_path(prompts_conf["filter_prompt_path"])
    except KeyError as e:
        logger.error(f"[load_filter_prompt]在yaml配置中没有filter_prompt_path配置项")
        raise e

    try:
        return open(filter_prompt_path, "r", encoding="utf-8").read()
    except Exception as e:
        logger.error(f"[load_filter_prompt]解析系统提示词出错，{str(e)}")
        raise e


if __name__ == '__main__':
    print(load_system_prompt())
    print(load_itinerary_prompt())
    print(load_query_prompt())
