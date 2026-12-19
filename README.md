# Cinema OS

Home-Assistant-App für die eigene Filmsammlung und das Heimkino.

## Installation

1. In Home Assistant: **Einstellungen → Apps → App Store → ⋮ → Repositories**
2. Die URL dieses Repositorys eintragen
3. **Cinema OS** installieren, TMDB-Token in der Konfiguration eintragen, starten

Details zur Einrichtung stehen in [cinema_os/DOCS.md](cinema_os/DOCS.md).

## Entwicklung

```bash
pip install -r cinema_os/requirements.txt pytest
python -m pytest tests
cd cinema_os && CINEMA_DATA=./devdata TMDB_TOKEN=... uvicorn app.main:app --reload --port 8099
```
