"""Kaufbelege aus E-Mails lesen: Apple (TV-App/iTunes) und Amazon Prime Video.

Jede Funktion liefert eine Liste von Positionen (dict) mit:
provider, order_id, purchase_date, title, kind ('kauf'|'leihe'|'offen'), media ('movie'|'tv'),
price, store_id, artwork, raw_title
"""
import bisect
import email
import html
import re
import urllib.parse
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime

from .tmdb import TITLE_MAX

MAX_MAIL_BYTES = 1_000_000      # echte Belege sind deutlich kleiner; größere Mails werden nicht gelesen
MAX_PART_CHARS = 600_000
ARTWORK_RE = re.compile(r"https://[a-z0-9.-]+\.mzstatic\.com/[^\s\"'<>]{1,500}")


def money(s: str | None) -> float | None:
    if not s:
        return None
    m = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2}|\d+[.,]\d{1,2})", s.replace("\u00a0", " "))
    if not m:
        return None
    v = m.group(1)
    v = v.replace(".", "").replace(",", ".") if "," in v else v
    return round(float(v), 2)


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _body(msg: EmailMessage, kind: str) -> str:
    part = msg.get_body(preferencelist=(kind,))
    if not part:
        return ""
    try:
        return part.get_content()[:MAX_PART_CHARS]
    except (LookupError, UnicodeError, ValueError):     # unbekannter Zeichensatz o. Ä.: Teil überspringen
        return ""


def _title(s: str) -> str:
    return s[:TITLE_MAX].strip()


def mail_date(msg: EmailMessage) -> str | None:
    try:
        return parsedate_to_datetime(msg["date"]).date().isoformat()
    except (TypeError, ValueError):
        return None


def _after(text: str, label: str, pattern: str, window: int = 2000):
    """Muster nur in einem begrenzten Fenster hinter der Beschriftung suchen (kein quadratisches .*?)."""
    i = text.find(label)
    return re.search(pattern, text[i + len(label):i + len(label) + window]) if i >= 0 else None


ROW_START = '<tr style="max-height:114px;">'
ROW_END = re.compile(r"</table>\s{0,200}</td>\s{0,200}</tr>")


def _apple_rows(desk: str) -> list[str]:
    """Inhalt jeder Zeile bis zum nächsten Zeilenende – linear statt '(.*?)</table>' je Zeilenanfang."""
    ends = [(m.start(), m.end()) for m in ROW_END.finditer(desk)]
    rows, pos = [], 0
    while (i := desk.find(ROW_START, pos)) >= 0:
        start = i + len(ROW_START)
        k = bisect.bisect_left(ends, (start, 0))
        if k == len(ends):
            break
        rows.append(desk[start:ends[k][0]])
        pos = ends[k][1]
    return rows


# ---------------- Apple ----------------
APPLE_VIDEO = {"Film": ("movie", "kauf"), "Leihfilm": ("movie", "leihe")}


def parse_apple(msg: EmailMessage) -> list[dict]:
    h = _body(msg, "html")
    desk = h.split('<div class="aapl-mobile-div"')[0]      # nur Desktop-Block, der mobile wiederholt alles
    order = _after(desk, "BESTELLNR.", r">([A-Z0-9]{8,12})<")
    date = _after(desk, "RECHNUNGSDATUM", r"(\d{2}\.\d{2}\.\d{4})")
    purchase_date = "-".join(reversed(date.group(1).split("."))) if date else mail_date(msg)
    items = []
    for row in _apple_rows(desk):
        def g(cls):
            m = re.search(rf'class="{cls}"[^>]*>(.*?)</span>', row, re.S)
            return _text(m.group(1)) if m else ""
        typ = g("type")
        if typ in APPLE_VIDEO:
            media, kind = APPLE_VIDEO[typ]
        elif re.search(r"Staffel|Folge|Episode|TV-Sendung|Serie", typ, re.I):
            media, kind = "tv", ("leihe" if "Leih" in typ else "kauf")
        else:
            continue                                          # Apps, Musik, Abos, iCloud …
        adam = re.search(r"reportAProblem\?a=(\d+)", row)
        img = re.search(r'<img src="([^"]{1,600})"', row)
        img_url = img.group(1) if img and ARTWORK_RE.fullmatch(img.group(1)) else None
        price = re.search(r'price-cell.*?white-space:nowrap;">([^<]+)<', row, re.S)
        title = _title(g("title"))
        items.append({
            "provider": "apple", "order_id": order.group(1) if order else None,
            "purchase_date": purchase_date, "title": title, "raw_title": title,
            "kind": kind, "media": media, "price": money(price.group(1) if price else None),
            "store_id": adam.group(1) if adam else None,
            "artwork": img_url.replace("128x128bb", "600x900bb") if img_url else None,
            "genre_store": g("artist") or None,
        })
    return items


# ---------------- Amazon Prime Video ----------------
def parse_amazon_video(msg: EmailMessage) -> list[dict]:
    t = _body(msg, "plain")
    h = _body(msg, "html")
    order = re.search(r"Bestellung\s+#:\s*(D\d{2}-\d{7}-\d{7})", t)
    total = re.search(r"Gesamtbetrag für diese Bestellung:\s*EUR\s*([\d.,]+)", t)
    seg = next((x for x in re.split(r"\.{20,}", t) if "Verkauft von" in x), "")
    lines = [l for l in (re.sub(r"</?br>", "", l).strip() for l in seg.splitlines()) if l]
    titles = [_title(lines[i - 1]) for i, l in enumerate(lines) if l == "Prime Video" and i > 0]
    asins, seen = [], set()
    for u in re.findall(r'href="([^"]{1,2000})"', h):
        u = html.unescape(u)
        real = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("U", [u])[0]
        m = re.search(r"/dp/(B0[0-9A-Z]{8})/ref=[^\"]{0,300}?TE_M1DP", real)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            asins.append(m.group(1))
    return [{
        "provider": "amazon", "order_id": order.group(1) if order else None,
        "purchase_date": mail_date(msg), "title": ti, "raw_title": ti,
        "kind": "offen", "media": "tv" if re.search(r"Staffel|Season|Folge", ti, re.I) else "movie",
        "price": money(total.group(1)) if total and len(titles) == 1 else None,
        "store_id": asins[i] if i < len(asins) else None, "artwork": None, "genre_store": None,
    } for i, ti in enumerate(titles)]


MONATE = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober",
          "november", "dezember")
ORDER_SUBJECT = "Ihre Amazon.de Bestellung von "


def _order_date(t: str) -> str | None:
    """'Aufgegeben am Mittwoch, 23. Dezember 2026' – das Datum der Mail selbst ist UTC und kann einen Tag früher sein."""
    m = re.search(r"Aufgegeben am \w{1,12}, (\d{1,2})\. (\w{3,9}) (\d{4})", t)
    if not m or m.group(2).lower() not in MONATE:
        return None
    return f"{m.group(3)}-{MONATE.index(m.group(2).lower()) + 1:02d}-{int(m.group(1)):02d}"


def parse_amazon_video_order(msg: EmailMessage) -> list[dict]:
    """Neueres Belegformat: 'Bestellnr.: D01-…', je Titel eine Zeile vor 'Verkauft von:'."""
    t = _body(msg, "plain")
    order = re.search(r"Bestellnr\.?:\s*(D\d{2}-\d{7}-\d{7})", t)
    if not order:
        return []
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    rows, asin = [], None
    for i, line in enumerate(lines):
        m = re.search(r"/dp/([A-Z0-9]{10})/ref=TE_DP", line)
        if m:
            asin = m.group(1)
        elif line.startswith("Verkauft von:") and i:
            rows.append((lines[i - 1], asin))
            asin = None
    total = re.search(r"Gesamtsumme:\s*EUR\s*([\d.,]+)", t)
    subject = re.sub(r"\s+", " ", str(msg["subject"] or "")).strip()
    if len(rows) == 1 and subject.startswith(ORDER_SUBJECT):       # bei Folgen steht die Serie nur im Betreff
        rows = [(subject[len(ORDER_SUBJECT):].rstrip("."), rows[0][1])]
    return [{
        "provider": "amazon", "order_id": order.group(1), "purchase_date": _order_date(t) or mail_date(msg),
        "title": _title(ti), "raw_title": _title(ti), "kind": "offen",
        "media": "tv" if re.search(r"Staffel|Season|Folge", ti, re.I) else "movie",
        "price": money(total.group(1)) if total and len(rows) == 1 else None,
        "store_id": a, "artwork": None, "genre_store": None,
    } for ti, a in rows]


# ---------------- Amazon physisch (Discs) ----------------
FORMATS = [  # (Muster im Artikelnamen, Quelle, Bild)
    (r"4K\s*Ultra\s*HD|4K\s*UHD|\bUHD\b|4K\b", "uhd", "4K"),
    (r"Blu-?ray", "bluray", "HD"),
    (r"\bDVD\b", "dvd", "SD"),
    (r"\bVHS\b", "vhs", "SD"),
]
TV_HINT = r"Staffel|Season|Series\b|Serie\b|Komplettbox|Die komplette|Complete Collection|Folge\s*\d|Episoden"


def disc_format(title: str) -> dict | None:
    """Erkennt Disc-Format, Steelbook und Serie am Artikelnamen. None = kein Film/keine Serie."""
    tags = " ".join(re.findall(r"\[([^\[\]]{1,100})\]", title))   # Amazon: Format steht in [eckigen Klammern]
    for pattern, source, video in FORMATS:
        if tags and re.search(pattern, tags, re.I):
            return {"source": source, "video": video,
                    "steelbook": bool(re.search(r"steel\s*book", title, re.I)),
                    "media": "tv" if re.search(TV_HINT, title, re.I) else "movie"}
    return None


def _amazon_rows(t: str) -> list[tuple[str, str, str]]:
    """Positionen '* Titel' / 'Menge: n' / 'x,yy EUR' zeilenweise lesen (das alte Muster lief kubisch)."""
    lines = [l.strip() for l in t.splitlines()]
    rows = []
    for i, line in enumerate(lines[:-2]):
        if not line.startswith("*"):
            continue
        qty = re.fullmatch(r"Menge:[ \t]{0,20}(\d{1,4})", lines[i + 1])
        price = re.match(r"([\d.,]{1,20})[ \t]{0,20}EUR", lines[i + 2])
        title = line[1:].strip()
        if title and qty and price:
            rows.append((_title(title), qty.group(1), price.group(1)))
    return rows


def parse_amazon_order(msg: EmailMessage) -> list[dict]:
    t = _body(msg, "plain")
    h = _body(msg, "html")
    order = re.search(r"Bestellnr\.?\s*\W*\s*(\d{3}-\d{7}-\d{7})", t) or re.search(r"(\d{3}-\d{7}-\d{7})", t)
    asins, seen = [], set()
    for u in re.findall(r'href="([^"]{1,2000})"', h):
        u = urllib.parse.unquote(html.unescape(u))
        m = re.search(r"/dp/([A-Z0-9]{10})", u)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            asins.append(m.group(1))
    rows = _amazon_rows(t)
    items = []
    for i, (title, qty, price) in enumerate(rows):
        fmt = disc_format(title)
        if not fmt:
            continue                                          # Duschgel, Kabel, Bücher …
        items.append({
            "provider": "amazon", "order_id": order.group(1) if order else None,
            "purchase_date": mail_date(msg), "title": title, "raw_title": title,
            "kind": "kauf", "media": fmt["media"], "price": money(price.replace(",", ".")),
            "store_id": asins[i] if i < len(asins) else None, "artwork": None, "genre_store": None,
            "disc": fmt,
        })
    return items


# ---------------- Einstieg ----------------
AMAZON_DOMAINS = ("amazon.de", "amazon.com", "amazon.at")


def sender(msg: EmailMessage) -> tuple[str, str]:
    """(Lokalteil, Domain) der echten Absenderadresse – der Anzeigename zählt nicht."""
    addrs = getaddresses([str(msg["from"] or "")])
    if len(addrs) != 1 or "@" not in addrs[0][1]:
        return "", ""
    local, _, domain = addrs[0][1].strip().lower().rpartition("@")
    return local, domain.rstrip(".")


def from_domain(domain: str, *bases: str) -> bool:
    return any(domain == b or domain.endswith("." + b) for b in bases)


def auth_failed(msg: EmailMessage) -> bool:
    """Der eigene Mailserver hat DMARC ausdrücklich als fehlgeschlagen markiert (gefälschter Absender)."""
    results = " ".join(str(v) for v in (msg.get_all("authentication-results") or [])).lower()
    return bool(re.search(r"\bdmarc=(?:fail|permerror)\b", results))


def apple_receipt_subject(subject: str) -> bool:
    return any(w in subject.lower() for w in ("rechnung", "receipt", "beleg"))


def maybe_receipt(head: bytes) -> bool:
    """Entscheidet allein anhand der Kopfzeilen, ob sich das Laden des Mailtextes lohnt."""
    try:
        msg = email.message_from_bytes(head, policy=policy.default)
        local, domain = sender(msg)
        if from_domain(domain, "apple.com"):
            return apple_receipt_subject(str(msg["subject"] or ""))
        return from_domain(domain, "primevideo.com") or from_domain(domain, *AMAZON_DOMAINS)
    except (AttributeError, IndexError, LookupError, UnicodeError, ValueError):
        return False


MBOX_FROM = re.compile(rb"From (?:\s*$|.*\d\d:\d\d)")


def is_mbox(name: str, start: bytes) -> bool:
    return name.lower().endswith(".mbox") or start.startswith(b"From ")


def read_mbox(f):
    """Mails eines exportierten Mailordners nacheinander liefern, ohne die Datei ganz in den Speicher zu laden.

    Zu große Mails werden abgeschnitten (parse_message verwirft sie dann)."""
    buf, size, blank, started = [], 0, True, False
    while line := f.readline(MAX_MAIL_BYTES):
        if blank and line.startswith(b"From ") and MBOX_FROM.match(line):
            if buf:
                yield b"".join(buf)
            buf, size, blank, started = [], 0, False, True
            continue
        blank = not line.strip()
        if started and size <= MAX_MAIL_BYTES:
            buf.append(line[1:] if re.match(rb">+From ", line) else line)
            size += len(line)
    if buf:
        yield b"".join(buf)


def detect(msg: EmailMessage) -> str | None:
    local, domain = sender(msg)
    if not domain or auth_failed(msg):
        return None
    subj = (msg["subject"] or "").lower()
    if from_domain(domain, "apple.com") and apple_receipt_subject(subj):
        return "apple"
    if from_domain(domain, "primevideo.com") or (
            from_domain(domain, *AMAZON_DOMAINS) and "prime video" in _body(msg, "plain")[:4000].lower()):
        return "amazon_video"
    if from_domain(domain, *AMAZON_DOMAINS) and (
            local in ("bestellbestaetigung", "auto-confirm") or subj.startswith("bestellt:")):
        return "amazon_order"
    return None


def parse_message(raw: bytes) -> tuple[str | None, list[dict]]:
    """Gibt (Message-ID, Positionen) zurück. Unbekannte Mails liefern eine leere Liste."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    mid = (msg["message-id"] or "").strip() or None
    if len(raw) > MAX_MAIL_BYTES:
        return mid, []
    try:
        kind = detect(msg)
        if kind == "apple":
            return mid, parse_apple(msg)
        if kind == "amazon_video":
            return mid, parse_amazon_video(msg) or parse_amazon_video_order(msg)
        if kind == "amazon_order":
            return mid, parse_amazon_order(msg)
    except (AttributeError, IndexError, LookupError, UnicodeError, ValueError):
        return mid, []
    return mid, []
