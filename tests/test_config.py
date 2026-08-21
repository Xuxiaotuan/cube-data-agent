from app.config import Settings


def test_settings_defaults_to_deepseek_flash(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.deepseek_model == "deepseek-v4-flash"
    assert settings.app_timezone == "Asia/Shanghai"


def test_settings_reads_deepseek_configuration(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
    settings = Settings(_env_file=None)
    assert settings.deepseek_api_key == "test-key"
    assert settings.deepseek_model == "deepseek-v4-flash"
