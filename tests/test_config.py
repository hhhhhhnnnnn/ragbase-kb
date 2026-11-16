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
    yaml_path = Path(__file__).resolve().parent.parent / "config.yaml"
    original = yaml_path.read_text(encoding="utf-8")
    yaml_path.write_text("api_port: 9001\n", encoding="utf-8")
    try:
        get_settings.cache_clear()
        assert get_settings().api_port == 9001
    finally:
        yaml_path.write_text(original, encoding="utf-8")  # 还原模板，避免污染仓库与其余用例
        get_settings.cache_clear()


def test_m2_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.embedding_base_url == "https://embed.example.com/v1"
    assert s.embedding_api_key == "" and s.embedding_model == "bge-large-zh-v1.5"
    assert s.embedding_batch_size == 16 and s.embedding_timeout == 60
    assert s.chunk_size == 750 and s.chunk_overlap == 150
    assert s.title_enhance is True and s.max_file_mb == 20


def test_m2_config_defaults(tmp_path,monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT",str(tmp_path))
    get_settings.cache_clear()
    s=get_settings()
    assert s.embedding_base_url == "https://embed.example.com/v1"
    assert s.embedding_api_key == "" and s.embedding_model == "bge-large-zh-v1.5"
    assert s.embedding_batch_size == 16 and s.embedding_timeout == 60
    assert s.chunk_size == 750 and s.chunk_overlap == 150
    assert s.title_enhance is True and s.max_file_mb == 20