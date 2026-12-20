"""Einstellungen: aus /data/options.json (HA-App) oder Umgebungsvariablen (lokal)."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(os.environ.get("CINEMA_DATA", "/data"))


@dataclass
class Settings:
    tmdb_token: str = ""
    language: str = "de-DE"
    region: str = "DE"
    mailboxes: list = field(default_factory=list)
    mail_interval: int = 30
    mail_since: str | None = "2010-01-01"
    ean_search_token: str = ""
    omdb_key: str = ""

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
        mailboxes=[b for b in (opts.get("mailboxes") or []) if isinstance(b, dict) and b.get("host")],
        mail_interval=int(opts.get("mail_interval") or 0),   # 0 = nur auf Knopfdruck
        mail_since=opts.get("mail_since") or None,
        ean_search_token=(opts.get("ean_search_token") or "").strip(),
        omdb_key=(opts.get("omdb_key") or "").strip(),
    )
