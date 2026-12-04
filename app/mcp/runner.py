"""async↔sync 桥：后台线程常驻事件循环，同步侧线程安全投递协程。

纪律（RF#1）：run() 只能从非 loop 线程调用——loop 线程自己 .result() 等自己 = 死锁。
本项目 loop 线程只跑 run_forever，永远不调 run()。
"""
import asyncio
import threading


class LoopRunner:
    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self._loop = None
        self._thread = None
        self._closed = False

    @property
    def loop(self):
        """事件循环本体（open_bundle 需要 raw loop 来投放长生命周期任务）。"""
        return self._loop

    def start(self):
        if self._loop is not None:          # 幂等
            return
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever,
                                        daemon=True, name="mcp-loop")
        self._thread.start()

    def run(self, coro, timeout: float | None = None):
        if self._closed:
            raise RuntimeError("runner closed")
        self.start()                        # 懒启动：未 start 也能直接 run
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout or self.timeout)   # timeout 绝不能省（子进程挂死防护）

    def close(self):
        if self._closed:                    # 幂等：finally + 异常路径会双触发
            return
        self._closed = True
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)   # 线程安全地停
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._loop = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
