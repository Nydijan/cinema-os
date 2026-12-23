"""Postfach-Zugangsdaten im privaten Datenordner der App.

Die Add-on-Konfiguration von Home Assistant ist für Admins und Verwaltungswerkzeuge im Klartext
lesbar. Postfächer liegen deshalb in /data/mailboxes.json (nur für die App lesbar). Die Oberfläche
zeigt Passwörter nach dem Speichern nie wieder an.
"""
import json
import os
import re
import tempfile
from pathlib import Path

HOST_RE = re.compile(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
PUBLIC_FIELDS = ("name", "host", "port", "username", "folder")


class MailboxError(ValueError):
    pass


def _clean(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def check(host: str, port, username: str, folder: str) -> dict:
    """Eingaben prüfen und bereinigen (ohne Passwort, ohne zu speichern)."""
    host, username = _clean(host, 253).lower(), _clean(username, 200)
    folder = _clean(folder, 100) or "INBOX"
    if not HOST_RE.fullmatch(host):
        raise MailboxError("Bitte einen gültigen IMAP-Server angeben, z. B. imap.web.de.")
    if not username:
        raise MailboxError("Bitte den Benutzer (Mailadresse) angeben.")
    try:
        port = int(port or 993)
    except (TypeError, ValueError):
        raise MailboxError("Der Port muss eine Zahl sein.") from None
    if not 1 <= port <= 65535:
        raise MailboxError("Der Port muss zwischen 1 und 65535 liegen.")
    return {"host": host, "port": port, "username": username, "folder": folder}


def one_time(host: str, port, username: str, password: str, folder: str) -> dict:
    """Postfach für einen einzelnen Abruf. Wird nur im Arbeitsspeicher gehalten."""
    box = check(host, port, username, folder)
    if not password:
        raise MailboxError("Bitte das Passwort angeben.")
    return {"name": "Einmaliger Abruf", **box, "password": str(password)[:500]}


class MailboxStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [b for b in data if isinstance(b, dict) and b.get("host")] if isinstance(data, list) else []

    def public(self) -> list[dict]:
        """Postfächer ohne Passwort – nur das darf in Seiten und Logs."""
        return [{k: b.get(k) for k in PUBLIC_FIELDS} for b in self.load()]

    def _save(self, boxes: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".mailboxes-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(boxes, f)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def save(self, name: str, host: str, port, username: str, password: str, folder: str) -> list[dict]:
        """Neues Postfach anlegen oder bestehendes (gleicher Name) ändern. Leeres Passwort = altes behalten."""
        entry = check(host, port, username, folder)
        name = _clean(name, 60) or entry["username"]
        boxes = self.load()
        old = next((b for b in boxes if b.get("name") == name), None)
        password = str(password or "")[:500]
        if not password:
            if not old:
                raise MailboxError("Für ein neues Postfach ist ein Passwort nötig.")
            password = old.get("password", "")
        entry = {"name": name, **entry, "password": password}
        boxes = [b for b in boxes if b.get("name") != name] + [entry]
        self._save(boxes)
        return boxes

    def remove(self, name: str) -> list[dict]:
        boxes = [b for b in self.load() if b.get("name") != name]
        self._save(boxes)
        return boxes

    def migrate(self, legacy: list[dict]) -> bool:
        """Postfächer aus der Add-on-Konfiguration einmalig übernehmen, solange noch keine Datei existiert."""
        if self.path.exists() or not legacy:
            return False
        boxes = []
        for b in legacy:
            if not (isinstance(b, dict) and b.get("host") and b.get("username")):
                continue
            boxes.append({"name": _clean(b.get("name"), 60) or _clean(b.get("username"), 200),
                          "host": _clean(b.get("host"), 253).lower(), "port": int(b.get("port") or 993),
                          "username": _clean(b.get("username"), 200), "password": str(b.get("password") or ""),
                          "folder": _clean(b.get("folder"), 100) or "INBOX"})
        if boxes:
            self._save(boxes)
        return bool(boxes)
