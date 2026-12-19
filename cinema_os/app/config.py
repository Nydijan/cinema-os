"""Einstellungen: aus /data/options.json (HA-App) oder Umgebungsvariablen (lokal)."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(os.environ.get("CINEMA_DATA", "/data"))


@dataclass
class Settings:
    tmdb_token: str = ""
    language: str = "de-DE"
    region: str = "DE"

    @property
    def tmdb_enabled(self) -> bool:
        return bool(self.tmdb_token.strip())


def load_settings() -> Settings:
    opts = {}
    path = DATA_DIR / "options.json"
    if path.exists():
        try:
            opts = json.loads(path.read_text())
        except (OSError, ValueError):
            opts = {}
    return Settings(
        tmdb_token=os.environ.get("TMDB_TOKEN", opts.get("tmdb_token") or ""),
        language=opts.get("language") or "de-DE",
        region=opts.get("region") or "DE",
    )
