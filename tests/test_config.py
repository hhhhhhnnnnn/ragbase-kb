from pathlib import Path

from app.core.config import Settings, get_settings


def test_settings_defaults_without_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.database_url == "sqlite:///./data/ragbase.db"
    assert s.api_port == 8900
    assert s.default_embed_model == "bge-large-zh-v1.5"


def test_corrupt_yaml_boots_with_defaults(tmp_path, monkeypatch):
    # Review Focus #2：config.yaml 损坏（解析失败）必须以内置默认值启动，不能崩溃
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    yaml_path = Path(__file__).resolve().parent.parent / "config.yaml"
    original = yaml_path.read_text(encoding="utf-8")
    yaml_path.write_text("api_port: [ unclosed", encoding="utf-8")
    try:
        get_settings.cache_clear()
        s = get_settings()
        assert s.api_port == 8900 and s.root == tmp_path
    finally:
        yaml_path.write_text(original, encoding="utf-8")
        get_settings.cache_clear()


def test_type_invalid_yaml_falls_back_to_defaults(tmp_path, monkeypatch):
    # Review Focus #2 的变体：YAML 能解析但字段类型非法 → 校验失败也必须兜底
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    yaml_path = Path(__file__).resolve().parent.parent / "config.yaml"
    original = yaml_path.read_text(encoding="utf-8")
    yaml_path.write_text("api_port: abc\n", encoding="utf-8")
    try:
        get_settings.cache_clear()
        s = get_settings()
        assert s.api_port == 8900 and s.root == tmp_path
    finally:
        yaml_path.write_text(original, encoding="utf-8")
        get_settings.cache_clear()


def test_missing_yaml_file_boots(tmp_path, monkeypatch):
    # yaml_file 指向不存在的路径：告警并以内置默认值启动
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setitem(Settings.model_config, "yaml_file", tmp_path / "nope.yaml")
    get_settings.cache_clear()
    s = get_settings()
    assert s.api_port == 8900 and s.root == tmp_path


def test_root_anchors_to_package_not_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("RAGBASE_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)          # 换 cwd 再取配置
    get_settings.cache_clear()
    s = get_settings()
    assert s.root.resolve() != tmp_path.resolve()  # root 锚定项目根，不随 cwd 漂移


def test_make_dirs_creates_data_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert (s.data_dir / "logs").is_dir()
    assert (s.data_dir / "uploads").is_dir()
    assert (s.data_dir / "vectorstores").is_dir()


def test_yaml_overrides_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    # autouse 已把 yaml 源隔离到 tmp 空文件——这里改指自己的临时 yaml，
    # 不再临时改写/还原仓库真实 config.yaml（旧写法对运行中的服务有竞态风险）
    yaml_path = tmp_path / "test-config.yaml"
    yaml_path.write_text("api_port: 9001\n", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "yaml_file", yaml_path)
    get_settings.cache_clear()
    assert get_settings().api_port == 9001


def test_m2_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.embedding_base_url == "https://embed.example.com/v1"
    assert s.embedding_api_key == "" and s.embedding_model == "bge-large-zh-v1.5"
    assert s.embedding_batch_size == 16 and s.embedding_timeout == 60
    assert s.chunk_size == 750 and s.chunk_overlap == 150
    assert s.title_enhance is True and s.max_file_mb == 20


def test_m3_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.llm_base_url == "https://llm.example.com/v1"
    assert s.llm_api_key == "" and s.llm_model == ""
    assert s.llm_temperature == 0.3 and s.llm_max_tokens == 2048
    assert s.chat_top_k == 5 and s.chat_score_threshold is None


def test_m7_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.api_token == ""  # 空 = 鉴权关闭（本地开发零打扰）


def test_api_token_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setenv("RAGBASE_API_TOKEN", "tk-env")
    get_settings.cache_clear()
    assert get_settings().api_token == "tk-env"


def test_m9_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.jwt_secret == ""  # 空 = 每次启动随机生成（重启全员失效），生产必设
    assert s.session_expire_days == 7


def test_jwt_secret_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setenv("RAGBASE_JWT_SECRET", "sec-env")
    get_settings.cache_clear()
    assert get_settings().jwt_secret == "sec-env"


def test_config_example_in_sync_with_settings():
    # M8 密钥治理：模板必须与 Settings 字段同步（将来加字段忘更新模板 → 这里红）
    from pathlib import Path

    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    assert example.is_file(), "config.example.yaml 不存在"
    text = example.read_text(encoding="utf-8")
    keys = {
        line.split(":")[0].strip()
        for line in text.splitlines()
        if line and not line.strip().startswith("#") and ":" in line
    }
    unknown = keys - set(Settings.model_fields)
    assert not unknown, f"example 里有 Settings 不认识的字段: {unknown}"


def test_config_example_parses_with_empty_secrets(tmp_path, monkeypatch):
    # 模板可直接解析（新人 cp 后改值即可用），且所有密钥字段必须留空
    from pathlib import Path

    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    monkeypatch.setitem(Settings.model_config, "yaml_file", example)
    get_settings.cache_clear()
    s = get_settings()
    assert s.llm_api_key == ""
    assert s.embedding_api_key == ""
    assert s.search_api_key == ""
    assert s.api_token == ""