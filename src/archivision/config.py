from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

DEFAULT_HOME = Path.home() / ".archivision"
DEFAULT_DB_PATH = DEFAULT_HOME / "archive.db"
DEFAULT_CONFIG_PATH = DEFAULT_HOME / "config.json"

DEFAULT_PROVIDER = "gemini"
DEFAULT_MODEL = "gemini-4-hydrogen"

PROVIDER_ALIASES: Dict[str, str] = {
    "gemini": "gemini",
    "google": "gemini",
    "openai": "openai",
    "openai-compatible": "openai",
    "openrouter": "openrouter",
    "ollama": "ollama",
    "gigachat": "gigachat",
    "sber": "gigachat",
    "yandex": "yandex",
    "alice": "yandex",
    "alisa": "yandex",
    "алиса": "yandex",
    "яндекс": "yandex",
    "сбер": "gigachat",
}

PROVIDER_DEFAULTS: Dict[str, Dict[str, str]] = {
    "gemini": {
        "model": "gemini-4-hydrogen",
        "base_url": "",
        "env_key": "GEMINI_API_KEY",
    },
    "openai": {
        "model": "gpt-4o-mini",
        "base_url": "https://api.openai.com/v1",
        "env_key": "OPENAI_API_KEY",
    },
    "openrouter": {
        "model": "qwen/qwen2.5-vl-72b-instruct",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
    },
    "ollama": {
        "model": "qwen2.5vl:7b",
        "base_url": "http://localhost:11434/v1",
        "env_key": "",
    },
    "gigachat": {
        "model": "GigaChat-2-Max",
        "base_url": "https://gigachat.devices.sberbank.ru/api/v1",
        "env_key": "GIGACHAT_AUTH_KEY",
    },
    "yandex": {
        "model": "qwen3.6-35b-a3b",
        "base_url": "https://ai.api.cloud.yandex.net/v1",
        "env_key": "YANDEX_API_KEY",
    },
}

SUPPORTED_MODELS: Dict[str, str] = {
    "hydrogen": "gemini-4-hydrogen",
    "flash-lite": "gemini-3.5-flash-lite",
    "neon": "gemini-4-neon",
    "argon": "gemini-4-argon",
    "giga-max": "GigaChat-2-Max",
    "giga-pro": "GigaChat-2-Pro",
    "alice": "aliceai-llm",
}


def resolve_provider_name(name: str) -> str:
    key = name.strip().lower()
    if key not in PROVIDER_ALIASES:
        valid = ", ".join(sorted(PROVIDER_DEFAULTS.keys()))
        raise ValueError(f"Неизвестный провайдер '{name}'. Доступны: {valid} (или алиасы: sber, alice, openrouter, ollama).")
    return PROVIDER_ALIASES[key]


def resolve_model_name(name: str) -> str:
    return SUPPORTED_MODELS.get(name.strip().lower(), name.strip())


@dataclass
class AppConfig:
    provider: str = DEFAULT_PROVIDER
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    folder_id: Optional[str] = None
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_verify_ssl: bool = False
    db_path: Path = field(default_factory=lambda: DEFAULT_DB_PATH)
    workers: int = 3
    pages_per_batch: int = 4
    dpi_width: int = 1200

    def effective_model(self, override: Optional[str] = None, provider: Optional[str] = None) -> str:
        if override:
            return resolve_model_name(override)
        if self.model:
            return resolve_model_name(self.model)
        prov = resolve_provider_name(provider or self.provider)
        return PROVIDER_DEFAULTS[prov]["model"]

    def effective_base_url(self, override: Optional[str] = None, provider: Optional[str] = None) -> str:
        if override:
            return override.rstrip("/")
        if self.base_url:
            return self.base_url.rstrip("/")
        prov = resolve_provider_name(provider or self.provider)
        return PROVIDER_DEFAULTS[prov]["base_url"].rstrip("/")

    def effective_api_key(self, provider: Optional[str] = None) -> str:
        prov = resolve_provider_name(provider or self.provider)
        env_var = PROVIDER_DEFAULTS[prov]["env_key"]
        if env_var and os.environ.get(env_var):
            return os.environ[env_var]
        if prov == "gemini" and os.environ.get("GOOGLE_API_KEY"):
            return os.environ["GOOGLE_API_KEY"]
        if prov == "gigachat" and os.environ.get("GIGACHAT_CREDENTIALS"):
            return os.environ["GIGACHAT_CREDENTIALS"]
        return self.api_key or ""

    @classmethod
    def load(cls, config_path: Path = DEFAULT_CONFIG_PATH) -> "AppConfig":
        cfg = cls()
        if config_path.exists():
            try:
                raw = json.loads(config_path.read_text(encoding="utf-8"))
                if raw.get("provider"):
                    cfg.provider = resolve_provider_name(raw["provider"])
                if raw.get("api_key"):
                    cfg.api_key = raw["api_key"]
                if raw.get("model"):
                    cfg.model = raw["model"]
                if raw.get("base_url"):
                    cfg.base_url = raw["base_url"]
                if raw.get("folder_id"):
                    cfg.folder_id = raw["folder_id"]
                if raw.get("gigachat_scope"):
                    cfg.gigachat_scope = raw["gigachat_scope"]
                if "gigachat_verify_ssl" in raw:
                    cfg.gigachat_verify_ssl = bool(raw["gigachat_verify_ssl"])
                if raw.get("db_path"):
                    cfg.db_path = Path(raw["db_path"]).expanduser()
                if raw.get("workers"):
                    cfg.workers = int(raw["workers"])
                if raw.get("pages_per_batch"):
                    cfg.pages_per_batch = int(raw["pages_per_batch"])
            except Exception:
                pass

        if os.environ.get("ARCHIVISION_PROVIDER"):
            cfg.provider = resolve_provider_name(os.environ["ARCHIVISION_PROVIDER"])
        if os.environ.get("ARCHIVISION_BASE_URL"):
            cfg.base_url = os.environ["ARCHIVISION_BASE_URL"]
        if os.environ.get("ARCHIVISION_MODEL"):
            cfg.model = resolve_model_name(os.environ["ARCHIVISION_MODEL"])
        if os.environ.get("ARCHIVISION_DB"):
            cfg.db_path = Path(os.environ["ARCHIVISION_DB"]).expanduser()
        if os.environ.get("YANDEX_FOLDER_ID"):
            cfg.folder_id = os.environ["YANDEX_FOLDER_ID"]
        if os.environ.get("GIGACHAT_SCOPE"):
            cfg.gigachat_scope = os.environ["GIGACHAT_SCOPE"]

        return cfg

    def save(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": self.provider,
            "api_key": self.api_key,
            "model": self.model,
            "base_url": self.base_url,
            "folder_id": self.folder_id,
            "gigachat_scope": self.gigachat_scope,
            "gigachat_verify_ssl": self.gigachat_verify_ssl,
            "db_path": str(self.db_path),
            "workers": self.workers,
            "pages_per_batch": self.pages_per_batch,
        }
        config_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
