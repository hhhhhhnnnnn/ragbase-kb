"""全局配置：pydantic-settings + 项目根单文件 config.yaml，环境变量 RAGBASE_* 优先。"""
from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import os
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class _TolerantYamlSource(YamlConfigSettingsSource):
    """config.yaml 缺失/损坏时告警并视为空配置（内置默认值兜底），保证应用可启动。"""

    def _read_files(self, files, deep_merge=False):
        if files is None:
            return {}
        raw_files = (
            files if isinstance(files, Sequence) and not isinstance(files, str) else [files]
        )
        merged: dict = {}
        for file in raw_files:
            file_path = Path(file).expanduser() if isinstance(file, (str, Path)) else file
            if isinstance(file_path, Path) and not file_path.is_file():
                logger.warning(f"config.yaml 不存在，使用内置默认值: {file_path}")
                continue
            try:
                updating = self._read_file(file_path) or {}
            except Exception as exc:
                logger.warning(f"config.yaml 解析失败，已忽略: {file_path} ({exc})")
                continue
            merged.update(updating)
        return merged


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAGBASE_",
        yaml_file=PROJECT_ROOT / "config.yaml",
        yaml_file_encoding="utf-8",
    )

    root: Path = PROJECT_ROOT
    database_url: str = "sqlite:///./data/ragbase.db"
    log_level: str = "INFO"
    default_embed_model: str = "bge-large-zh-v1.5"
    api_host: str = "127.0.0.1"
    api_port: int = 8900
    api_token: str = ""
    """M7 极简鉴权的访问令牌；空 = 鉴权关闭（本地开发）。生产部署必设强随机值，
    环境变量 RAGBASE_API_TOKEN 优先于本文件；轮换后需重启进程生效。
    M10c(aiui)：配置后启动 HTML 把它注入前端 token 存储（PraisonAIUI 免登录通道，
    等价无鉴权，仅限 localhost/内网）；前端 /api/* 契约靠它通过全局守卫。"""
    attachment_max_mb: int = 10
    """P1 聊天附件单文件体积上限（MB），超出 413。"""
    attachment_max_chars: int = 8000
    """P1 附件内容注入上下文的总截断字符数（注入面收敛）。"""
    jwt_secret: str = ""
    """M9 JWT 签名密钥；空 = 每次启动随机生成（重启后全部会话失效）并告警。生产必设强随机值，
    环境变量 RAGBASE_JWT_SECRET 优先。"""
    session_expire_days: int = 7
    """M9 登录会话（JWT）有效期（天）。"""

    # ── M2 摄取流水线 ──
    embedding_base_url: str = "https://embed.example.com/v1"
    """OpenAI 兼容 Embedding API 地址（不含 /embeddings 后缀）。"""
    embedding_api_key: str = ""
    """Embedding API 密钥；生产环境建议经环境变量 RAGBASE_EMBEDDING_API_KEY 提供。"""
    embedding_model: str = "bge-large-zh-v1.5"
    """当前生效的 Embedding 模型名；rebuild 全库重建时回写 kb.embed_model。"""
    embedding_batch_size: int = 16
    """单批嵌入的文本条数。"""
    embedding_timeout: float = 60.0
    """Embedding 请求超时（秒）。"""
    vector_backend: Literal["faiss", "pgvector"] = "faiss"
    """向量存储后端：`faiss`（默认，本地/测试）或 `pgvector`（产品，需 PG + vector 扩展）。
    Literal 校验：拼错的值在配置解析时即失败，而不是第一次请求才 500。"""
    embedding_dim: int = 1024
    """Embedding 向量维度（pgvector 列定义与写入校验用）。pgvector 列维度固定：
    换不同维度模型需显式 ALTER kb_vectors.embedding + 全库 rebuild（faiss 后端
    随 rebuild 自动适应新维度）。"""
    chunk_size: int = 750
    """分块目标长度（字符）。"""
    chunk_overlap: int = 150
    """相邻块重叠字符数，必须小于 chunk_size。"""
    title_enhance: bool = True
    """Markdown 摄取时把所在标题前置到每个分块。"""
    max_file_mb: int = 20
    """单文件上传体积上限（MB），超出返回 413。"""

    # ——llm 配置信息——
    llm_base_url: str = "https://llm.example.com/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_temperature: float = 0.3
    llm_max_tokens: int = 2048
    chat_top_k: int = 5
    chat_score_threshold: float | None = None

    # ——tool配置参数——
    search_provider: str = "tavily"
    search_api_key: str = ""
    agent_max_rounds: int = 8

    # ——V2-5 会话记忆压缩——
    memory_compress_threshold: int = 1200
    """历史窗口 token 估算（count_tokens_approximately）超过该值 → 更早轮次压缩为
    conversation.summary 注入 system；message 行永不删除。"""
    memory_keep_messages: int = 6
    """压缩时保留的最近消息条数（≈3 轮），其余进摘要。"""

    # ——M10b 工具审批（interrupt 审批，设计裁定 2）——
    approval_tools: list[str] = []
    """M10b 审批名单（默认空 = 无审批，行为与 v1 一致）。名单内工具的调用触发
    LangGraph interrupt 暂停待审：前端出审批卡，批准=工具真实执行并回灌结果继续
    作答，拒绝=模型收到拒绝文本；裁决经 POST /api/v1/chat/resume 续跑同一轮。"""


    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def vectorstores_dir(self) -> Path:
        return self.data_dir / "vectorstores"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # 优先级：init 参数 > 环境变量 > config.yaml > .env secrets
        return (
            init_settings,
            env_settings,
            _TolerantYamlSource(settings_cls),
            file_secret_settings,
        )


@lru_cache
def get_settings() -> Settings:
    try:
        settings = Settings()
    except Exception as exc:
        # YAML 能解析但字段校验失败等情形：回退到内置默认值 + 环境变量（跳过校验），保证可启动
        logger.warning(f"配置加载失败，使用内置默认值: {exc}")
        values = {name: field.default for name, field in Settings.model_fields.items()}
        for name in Settings.model_fields:
            env_value = os.environ.get(f"RAGBASE_{name.upper()}")
            if env_value is not None:
                values[name] = Path(env_value) if name == "root" else env_value
        settings = Settings.model_construct(**values)

    for p in (
        settings.data_dir,
        settings.uploads_dir,
        settings.vectorstores_dir,
        settings.logs_dir,
    ):
        p.mkdir(parents=True, exist_ok=True)
    return settings
