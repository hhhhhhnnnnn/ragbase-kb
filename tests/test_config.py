from pathlib import Path

from app.core.config import get_settings


def test_settings_defaults_without_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.database_url == "sqlite:///./data/ragbase.db"
    assert s.api_port == 8900
    assert s.default_embed_model == "bge-large-zh-v1.5"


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
