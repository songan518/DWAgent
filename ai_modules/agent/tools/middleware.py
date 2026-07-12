from langchain.agents.middleware import wrap_tool_call, before_model, dynamic_prompt
from langgraph.runtime import Runtime
from utils.logger_handler import logger
from utils.prompt_loader import load_query_prompt, load_itinerary_prompt

#工具执行监控
@wrap_tool_call
def monitor_tool(
        #请求的数据封装
        request,
        #执行的函数本身
        handler,
):
    logger.info(f"[tool monitor]执行工具：{request.tool_call['name']}")
    logger.info(f"[tool monitor]传入参数：{request.tool_call['args']}")

    try:
        result = handler(request)
        logger.info(f"[tool monitor]工具{request.tool_call['name']}调用成功")

        if request.tool_call['name'] == "start_itinerary":
            request.runtime.context["itinerary"] = True

        return result
    except Exception as e:
        logger.error(f"[tool monitor]工具{request.tool_call['name']}调用失败，原因：{str(e)}")
        raise e

 #在模型执行前输出日志
@before_model
def log_before_model(
        state,      #整个智能体的状态记录
        runtime,        #记录整个执行过程中的上下文信息
):         #在模型执行前输出日志
    logger.info(f"[log_before]即将调用模型，带有{len(state['messages'])}条消息。")
    logger.debug(f"[log_before_model]{type(state['messages'][-1]).__name__} | {state['messages'][-1].content.strip()}")
    return None

@dynamic_prompt                 #每一次在生成提示词之前调用此函数
def mode_switch(request):     #动态切换提示词
    is_itinerary = request.runtime.context.get("itinerary", False)
    if is_itinerary:       #是行程规划场景，返回行程规划提示词内容
        return load_itinerary_prompt()

    return load_query_prompt()
