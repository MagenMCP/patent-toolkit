"""Configuration for the toolkit: defaults.yaml (packaged) < ./config/*.yaml < user.yaml < PATROLL_* environment
< an explicit data_dir. Only what the toolkit needs: the offline switch, storage paths and SQLite settings.

The environment prefix stays PATROLL_ so existing environments and the existing data directory keep working."""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """The configuration is missing something the toolkit has no other source for."""


class StorageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_path: Path = Field(default=Path("data"))
    database_path: Path = Field(default=Path("data/patroll.db"))
    docs_path: str = "documents"
    exports_path: str = "exports"
    cache_path: str = "cache"
    logs_path: str = "logs"
    max_pdf_size_mb: int = 50
    max_html_size_mb: int = 10

    @property
    def docs_dir(self) -> Path:
        return self.base_path / self.docs_path

    @property
    def exports_dir(self) -> Path:
        return self.base_path / self.exports_path

    @property
    def cache_dir(self) -> Path:
        return self.base_path / self.cache_path

    @property
    def logs_dir(self) -> Path:
        return self.base_path / self.logs_path


class DatabaseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    journal_mode: str = "WAL"
    synchronous: str = "NORMAL"
    cache_size: int = -32768
    busy_timeout: int = 30000


class LibraryConfig(BaseModel):
    """The shared local document library (Phase 4.2): files the owner downloaded by hand; the tool never fetches."""
    model_config = ConfigDict(extra="forbid")

    # Directory holding rfc-index.xml and rfcNNNN.txt (outside the repository). None: pass the mirror directory or set
    # PATROLL_RFC_MIRROR. Never a default path in the repository.
    rfc_mirror_path: Optional[str] = None
    max_file_mb: int = Field(default=10, ge=1)  # an RFC text larger than this is skipped as garbled
    max_index_mb: int = Field(default=100, ge=1)  # rfc-index.xml larger than this aborts the import
    # NUL bytes are removed as padding only when they are at most this share of the file; more is not padding
    # (UTF-16 text, binary) and the file is skipped. Unvalidated: the real mirror's worst padded file is 15%.
    max_nul_fraction: float = Field(default=0.3, gt=0.0, lt=1.0)
    batch_size: int = Field(default=500, ge=1)  # documents per SQLite transaction
    top_k: int = Field(default=50, ge=1)  # library search returns at most this many hits per query
    search_enabled: bool = True  # contest searches also query the library
    # Library documents whose every public-availability date is wholly on/after the contest cutoff cannot be prior
    # art and are not searched (counted in the log). Documents with no usable date are kept.
    exclude_after_cutoff: bool = True
    # Merging contest-local and library hits: reciprocal-rank fusion, 1 / (k + rank in its own list). Unvalidated.
    merge_rrf_k: int = Field(default=60, ge=1)


class BM25Config(BaseModel):
    """BM25 scoring parameters of the library search (the library index uses the same formula as the contest search
    it came from)."""
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    k1: float = 1.2
    b: float = 0.75
    epsilon: float = 0.25
    index_rebuild_batch_size: int = 1000


class SearchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bm25: BM25Config = Field(default_factory=BM25Config)


class Settings(BaseSettings):
    """Runtime settings from environment variables (PATROLL_*)."""

    model_config = SettingsConfigDict(env_prefix="PATROLL_", case_sensitive=False, extra="ignore",
                                      env_file=".env", env_file_encoding="utf-8")

    offline: Optional[bool] = None
    storage_base_path: Optional[Path] = None
    database_path: Optional[Path] = None
    docs_path: Optional[str] = None
    exports_path: Optional[str] = None
    cache_path: Optional[str] = None
    logs_path: Optional[str] = None
    max_pdf_size_mb: Optional[int] = None
    max_html_size_mb: Optional[int] = None


_ENV_MAPPING = {
    "offline": ("offline",),
    "storage_base_path": ("storage", "base_path"),
    "database_path": ("storage", "database_path"),
    "docs_path": ("storage", "docs_path"),
    "exports_path": ("storage", "exports_path"),
    "cache_path": ("storage", "cache_path"),
    "logs_path": ("storage", "logs_path"),
    "max_pdf_size_mb": ("storage", "max_pdf_size_mb"),
    "max_html_size_mb": ("storage", "max_html_size_mb"),
}


class Config:
    """Unified configuration accessor merging defaults + user.yaml + environment."""

    def __init__(self, config_dir: Optional[Path] = None, data_dir: Optional[Path] = None):
        self.config_dir = config_dir or Path("config")
        self.data_dir = Path(data_dir) if data_dir else None
        self._env = Settings()
        self._merged: dict[str, Any] = {}
        self._load_all()

    def _load_all(self) -> None:
        defaults = self._read_yaml("defaults.yaml")
        user: dict[str, Any] = {}
        user_path = self.config_dir / "user.yaml"
        if user_path.exists():
            user = yaml.safe_load(user_path.read_text(encoding="utf-8")) or {}
        self._merged = self._deep_merge(defaults, user)
        for key, path in _ENV_MAPPING.items():
            value = getattr(self._env, key, None)
            if value is not None:
                self._set_nested(self._merged, path, value)
        if self.data_dir is not None:  # an explicit data directory beats files and environment
            self._set_nested(self._merged, ("storage", "base_path"), self.data_dir)
            self._set_nested(self._merged, ("storage", "database_path"), self.data_dir / "patroll.db")

    def _read_yaml(self, name: str) -> dict[str, Any]:
        """A file in the config directory wins; otherwise the copy packaged with the toolkit."""
        path = self.config_dir / name
        if path.exists():
            text = path.read_text(encoding="utf-8")
        else:
            text = (resources.files("toolkit.common") / "data" / name).read_text(encoding="utf-8")
        return yaml.safe_load(text) or {}

    def _deep_merge(self, base: dict, override: dict) -> dict:
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    def _set_nested(self, d: dict, path: tuple, value: Any) -> None:
        for key in path[:-1]:
            d = d.setdefault(key, {})
        d[path[-1]] = value

    @property
    def offline(self) -> bool:
        """Network kill switch. Fails closed: anything but an explicit False is offline."""
        return self._merged.get("offline", True) is not False

    @property
    def storage(self) -> StorageConfig:
        return StorageConfig(**self._merged.get("storage", {}))

    @property
    def search(self) -> SearchConfig:
        return SearchConfig(**self._merged.get("search", {}))

    @property
    def library(self) -> LibraryConfig:
        return LibraryConfig(**self._merged.get("library", {}))

    @property
    def database(self) -> DatabaseConfig:
        return DatabaseConfig(**self._merged.get("database", {}))


_current: Optional[Config] = None


def get_config(config_dir: Optional[Path] = None, data_dir: Optional[Path] = None) -> Config:
    """The process-wide configuration. With a config or data directory it builds a new instance and makes it current."""
    global _current
    if config_dir is not None or data_dir is not None or _current is None:
        _current = Config(config_dir, data_dir)
    return _current


def _cache_clear() -> None:
    global _current
    _current = None


get_config.cache_clear = _cache_clear  # type: ignore[attr-defined]


def reload_config(config_dir: Optional[Path] = None, data_dir: Optional[Path] = None) -> Config:
    _cache_clear()
    return get_config(config_dir, data_dir)
