"""全局配置：pydantic-settings + 项目根单文件 config.yaml，环境变量 RAGBASE_* 优先。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from loguru import logger
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
            YamlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )


@lru_cache
def get_settings() -> Settings:
    try:
        settings = Settings()
    except Exception as exc:  # config.yaml 缺失/损坏时以内置默认值启动
        logger.warning(f"config.yaml 加载失败，使用内置默认值: {exc}")
        settings = Settings(_env_ignore_empty=True)

    for p in (
        settings.data_dir,
        settings.uploads_dir,
        settings.vectorstores_dir,
        settings.logs_dir,
    ):
        p.mkdir(parents=True, exist_ok=True)
    return settings
