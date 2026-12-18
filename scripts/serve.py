r"""Windows 服务启动入口（P4 E2E 实测修复，p4-agents 账本 T9 Ruling）。

为什么不用 `python -m uvicorn app.main:create_app`：uvicorn ≥0.36 在 win32 的
asyncio loop factory **硬编码 ProactorEventLoop**（uvicorn/loops/asyncio.py），且循环
在 app.main 导入（其中设置 Selector 策略）**之前**创建——psycopg async 在 Proactor 上
直接 InterfaceError，uvicorn 把 lifespan 异常吞成 exit 3 静默退出（无 traceback）。

本脚本在**任何循环创建之前**装 Selector 策略，再交给 uvicorn——程序化 uvicorn.run
由本进程内的 asyncio.run 按当前策略创建循环。

用法：`.venv\Scripts\python.exe scripts\serve.py [--port 8911]`
"""
import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn

from app.core.config import get_settings

if __name__ == "__main__":
    s = get_settings()
    port = s.api_port
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    # loop="none"：uvicorn 不接管循环创建（0.56 的 win32 asyncio 工厂硬编码
    # ProactorEventLoop）——回落到本文件顶部设置的 Selector 策略。
    uvicorn.run("app.main:create_app", host=s.api_host, port=port, factory=True, loop="none")
