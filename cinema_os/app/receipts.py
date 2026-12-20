"""Kaufbelege aus E-Mails lesen: Apple (TV-App/iTunes) und Amazon Prime Video.

Jede Funktion liefert eine Liste von Positionen (dict) mit:
provider, order_id, purchase_date, title, kind ('kauf'|'leihe'|'offen'), media ('movie'|'tv'),
price, store_id, artwork, raw_title
"""
import email
import html
import re
import urllib.parse
from email import policy
from email.message import EmailMessage
from email.utils import parsedate_to_datetime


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
    return part.get_content() if part else ""


def mail_date(msg: EmailMessage) -> str | None:
    try:
        return parsedate_to_datetime(msg["date"]).date().isoformat()
    except (TypeError, ValueError):
        return None


# ---------------- Apple ----------------
APPLE_VIDEO = {"Film": ("movie", "kauf"), "Leihfilm": ("movie", "leihe")}


def parse_apple(msg: EmailMessage) -> list[dict]:
    h = _body(msg, "html")
    desk = h.split('<div class="aapl-mobile-div"')[0]      # nur Desktop-Block, der mobile wiederholt alles
    order = re.search(r"BESTELLNR\..*?>([A-Z0-9]{8,12})<", desk, re.S)
    date = re.search(r"RECHNUNGSDATUM.*?(\d{2}\.\d{2}\.\d{4})", desk, re.S)
    purchase_date = "-".join(reversed(date.group(1).split("."))) if date else mail_date(msg)
    items = []
    for row in re.findall(r'<tr style="max-height:114px;">(.*?)</table>\s*</td>\s*</tr>', desk, re.S):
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
        img = re.search(r'<img src="([^"]+mzstatic[^"]+)"', row)
        price = re.search(r'price-cell.*?white-space:nowrap;">([^<]+)<', row, re.S)
        title = g("title")
        items.append({
            "provider": "apple", "order_id": order.group(1) if order else None,
            "purchase_date": purchase_date, "title": title, "raw_title": title,
            "kind": kind, "media": media, "price": money(price.group(1) if price else None),
            "store_id": adam.group(1) if adam else None,
            "artwork": img.group(1).replace("128x128bb", "600x900bb") if img else None,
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
    titles = [lines[i - 1] for i, l in enumerate(lines) if l == "Prime Video" and i > 0]
    asins = []
    for u in re.findall(r'href="([^"]+)"', h):
        u = html.unescape(u)
        real = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("U", [u])[0]
        m = re.search(r"/dp/(B0[0-9A-Z]{8})/ref=[^\"]*TE_M1DP", real)
        if m and m.group(1) not in asins:
            asins.append(m.group(1))
    return [{
        "provider": "amazon", "order_id": order.group(1) if order else None,
        "purchase_date": mail_date(msg), "title": ti, "raw_title": ti,
        "kind": "offen", "media": "tv" if re.search(r"Staffel|Season|Folge", ti, re.I) else "movie",
        "price": money(total.group(1)) if total and len(titles) == 1 else None,
        "store_id": asins[i] if i < len(asins) else None, "artwork": None, "genre_store": None,
    } for i, ti in enumerate(titles)]


# ---------------- Amazon physisch (Discs) ----------------
FORMATS = [  # (Muster im Artikelnamen, Quelle, Bild)
    (r"4K\s*Ultra\s*HD|4K\s*UHD|\bUHD\b|4K\b", "uhd", "4K"),
    (r"Blu-?ray", "bluray", "HD"),
    (r"\bDVD\b", "dvd", "SD"),
]
TV_HINT = r"Staffel|Season|Series\b|Serie\b|Komplettbox|Die komplette|Complete Collection|Folge\s*\d|Episoden"


def disc_format(title: str) -> dict | None:
    """Erkennt Disc-Format, Steelbook und Serie am Artikelnamen. None = kein Film/keine Serie."""
    tags = " ".join(re.findall(r"\[([^\]]+)\]", title))   # Amazon: Format steht in [eckigen Klammern]
    for pattern, source, video in FORMATS:
        if tags and re.search(pattern, tags, re.I):
            return {"source": source, "video": video,
                    "steelbook": bool(re.search(r"steel\s*book", title, re.I)),
                    "media": "tv" if re.search(TV_HINT, title, re.I) else "movie"}
    return None


def parse_amazon_order(msg: EmailMessage) -> list[dict]:
    t = _body(msg, "plain")
    h = _body(msg, "html")
    order = re.search(r"Bestellnr\.?\s*\W*\s*(\d{3}-\d{7}-\d{7})", t) or re.search(r"(\d{3}-\d{7}-\d{7})", t)
    asins = []
    for u in re.findall(r'href="([^"]+)"', h):
        u = urllib.parse.unquote(html.unescape(u))
        m = re.search(r"/dp/([A-Z0-9]{10})", u)
        if m and m.group(1) not in asins:
            asins.append(m.group(1))
    rows = re.findall(r"^\*\s*(.+?)\s*\n\s*Menge:\s*(\d+)\s*\n\s*([\d.,]+)\s*EUR", t, re.M)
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
def detect(msg: EmailMessage) -> str | None:
    frm = (msg["from"] or "").lower()
    subj = (msg["subject"] or "").lower()
    if "apple.com" in frm and ("rechnung" in subj or "receipt" in subj or "beleg" in subj):
        return "apple"
    if "primevideo.com" in frm or ("amazon" in frm and "prime video" in _body(msg, "plain")[:4000].lower()):
        return "amazon_video"
    if "amazon" in frm and ("bestellbestaetigung" in frm or "auto-confirm" in frm or subj.startswith("bestellt:")):
        return "amazon_order"
    return None


def parse_message(raw: bytes) -> tuple[str | None, list[dict]]:
    """Gibt (Message-ID, Positionen) zurück. Unbekannte Mails liefern eine leere Liste."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    mid = (msg["message-id"] or "").strip() or None
    kind = detect(msg)
    try:
        if kind == "apple":
            return mid, parse_apple(msg)
        if kind == "amazon_video":
            return mid, parse_amazon_video(msg)
        if kind == "amazon_order":
            return mid, parse_amazon_order(msg)
    except (AttributeError, IndexError, ValueError):
        return mid, []
    return mid, []
