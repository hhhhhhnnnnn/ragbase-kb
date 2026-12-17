# ragbase 生产镜像（Linux amd64/arm64）
# 运行时不需要 Node：前端产物已在 app/aiui_static/（构建同步走 scripts/sync_aiui_ui.py，在开发机做）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# faiss-cpu 需要 libgomp 运行库；slim 里没有
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖层（pyproject 变动才重装），再拷源码层
COPY pyproject.toml README.md alembic.ini ./
COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
RUN pip install --no-cache-dir -e .

# 数据根：config.root 默认 = /app → 数据落 /app/data（uploads/vectorstores/logs/sqlite/checkpoints）
# 生产必须挂卷持久化 /app/data
VOLUME ["/app/data"]

# config.yaml 不打进镜像（含密钥）——用挂载或 RAGBASE_* 环境变量
EXPOSE 8900

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8900/health', timeout=3).status==200 else 1)"]

# run_server.py：Linux 下跳过 Windows 策略分支，仍强制 Selector 循环（psycopg async 稳定）；
# host/port 读 config.yaml（容器内用 RAGBASE_API_HOST=0.0.0.0 覆盖）
CMD ["python", "scripts/run_server.py"]
