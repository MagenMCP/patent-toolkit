"""Configuration loading. Moved from tests/unit/test_config.py and test_packaged_config.py (PATROLL-only assertions
(sources, ranking rules, CLI init) removed)."""

from __future__ import annotations

import yaml
from pathlib import Path

from toolkit.common.config import Config, Settings, StorageConfig, DatabaseConfig

ROOT = Path(__file__).resolve().parents[3]


class TestConfig:
    """Test configuration loading."""
    
    def test_load_defaults(self, test_config):
        """Test loading default configuration."""
        assert test_config.storage.base_path.exists() or str(test_config.storage.base_path).startswith("/")
        assert test_config.database.journal_mode == "WAL"
    
    def test_storage_config(self):
        """Test storage config model."""
        storage = StorageConfig(
            base_path="/mnt/t7/patroll",
            database_path="/mnt/t7/patroll/patroll.db",
        )
        assert storage.docs_dir == Path("/mnt/t7/patroll/documents")
        assert storage.exports_dir == Path("/mnt/t7/patroll/exports")
    
    def test_env_override(self, monkeypatch, temp_dir):
        """Test environment variable override."""
        monkeypatch.setenv("PATROLL_STORAGE_BASE_PATH", str(temp_dir / "custom"))
        
        # Need to reload config
        from toolkit.common.config import reload_config
        config = reload_config()
        
        assert config.storage.base_path == Path(temp_dir / "custom")
    
    def test_user_config_merge(self, temp_dir):
        """Test user config merges with defaults."""
        config_dir = temp_dir / "config"
        config_dir.mkdir()
        
        # Write defaults
        with open(config_dir / "defaults.yaml", "w") as f:
            yaml.dump({"storage": {"base_path": "/default"}}, f)
        
        # Write user config
        with open(config_dir / "user.yaml", "w") as f:
            yaml.dump({"storage": {"database_path": "/custom/db.sqlite"}}, f)
        
        config = Config(config_dir)
        assert config.storage.base_path == Path("/default")
        assert config.storage.database_path == Path("/custom/db.sqlite")


def test_config_loads_without_any_config_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no ./config here
    cfg = Config()
    assert cfg.storage.base_path == Path("data")
    assert cfg.storage.database_path == Path("data/patroll.db")


def test_data_dir_option_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = Config(data_dir=tmp_path / "elsewhere")
    assert cfg.storage.database_path == tmp_path / "elsewhere" / "patroll.db"


def test_no_dead_logging_section():
    import yaml
    assert "logging" not in yaml.safe_load((ROOT / "toolkit/common/data/defaults.yaml").read_text())
    assert not hasattr(Config, "get_logging_config")
    assert not (ROOT / "config" / "logging.yaml").exists()
