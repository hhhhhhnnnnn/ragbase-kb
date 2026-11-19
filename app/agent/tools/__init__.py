def register_builtin_tools(registry) -> None:
    from app.agent.tools.calculator_tool import calculator
    from app.agent.tools.time_tool import get_current_time
    from app.agent.tools.web_search import web_search

    registry.register(get_current_time)
    registry.register(calculator)
    registry.register(web_search)