from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

DEFAULT_HOME = Path.home() / ".archivision"
DEFAULT_DB_PATH = DEFAULT_HOME / "archive.db"
DEFAULT_CONFIG_PATH = DEFAULT_HOME / "config.json"

DEFAULT_MODEL = "gemini-4-hydrogen"
SUPPORTED_MODELS = {
    "hydrogen": "gemini-4-hydrogen",
    "flash-lite": "gemini-3.5-flash-lite",
    "neon": "gemini-4-neon",
    "argon": "gemini-4-argon",
}


@dataclass
class AppConfig:
    api_key: Optional[str] = None
    model: str = DEFAULT_MODEL
    db_path: Path = field(default_factory=lambda: DEFAULT_DB_PATH)
    workers: int = 3
    pages_per_batch: int = 4
    dpi_width: int = 1200

    @classmethod
    def load(cls, config_path: Path = DEFAULT_CONFIG_PATH) -> "AppConfig":
        cfg = cls()
        if config_path.exists():
            try:
                raw = json.loads(config_path.read_text(encoding="utf-8"))
                if raw.get("api_key"):
                    cfg.api_key = raw["api_key"]
                if raw.get("model"):
                    cfg.model = raw["model"]
                if raw.get("db_path"):
                    cfg.db_path = Path(raw["db_path"]).expanduser()
                if raw.get("workers"):
                    cfg.workers = int(raw["workers"])
                if raw.get("pages_per_batch"):
                    cfg.pages_per_batch = int(raw["pages_per_batch"])
            except Exception:
                pass

        # Environment variables override saved config
        env_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if env_key:
            cfg.api_key = env_key
        env_model = os.environ.get("ARCHIVISION_MODEL")
        if env_model:
            cfg.model = resolve_model_name(env_model)
        env_db = os.environ.get("ARCHIVISION_DB")
        if env_db:
            cfg.db_path = Path(env_db).expanduser()

        return cfg

    def save(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "api_key": self.api_key,
            "model": self.model,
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


def resolve_model_name(name: str) -> str:
    return SUPPORTED_MODELS.get(name.strip().lower(), name.strip())
