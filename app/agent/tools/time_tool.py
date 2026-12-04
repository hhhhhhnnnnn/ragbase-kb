from datetime import datetime

from langchain_core.tools import tool


@tool
def get_current_time()->str:
    """获取当前本地日期与时间。"""
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')