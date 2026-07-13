"""
YAML 配置加载器
"""

import yaml
from utils.path_tool import get_abs_path

#获取agent配置文件
def load_agent_config(config_path = get_abs_path("config/agent.yml"), encoding="utf-8"):
    with open(config_path, "r", encoding=encoding) as f:
        return yaml.load(f, Loader=yaml.FullLoader)

#获取hive配置文件
def load_hive_config(config_path = get_abs_path("config/hive.yml"), encoding="utf-8"):
    with open(config_path, "r", encoding=encoding) as f:
        return yaml.load(f, Loader=yaml.FullLoader)

#获取prompts配置文件
def load_prompts_config(config_path = get_abs_path("config/prompts.yml"), encoding="utf-8"):
    with open(config_path, "r", encoding=encoding) as f:
        return yaml.load(f, Loader=yaml.FullLoader)

#获取chroma配置文件
def load_chroma_config(config_path = get_abs_path("config/chroma.yml"), encoding="utf-8"):
    with open(config_path, "r", encoding=encoding) as f:
        return yaml.load(f, Loader=yaml.FullLoader)

#快捷获取
agent_conf = load_agent_config()
hive_conf = load_hive_config()
prompts_conf = load_prompts_config()
chroma_conf = load_chroma_config()

if __name__ == '__main__':
    print(agent_conf["model_name"])
