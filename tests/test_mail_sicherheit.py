"""Mail-Import mit möglichst wenig Zugriff: einmaliger Abruf, .mbox, sparsames Laden, umgeleitete Belege."""
import imaplib
import io
import time

from test_import import FIX, client, upload  # noqa: F401

GEHEIM = "ganz-geheim-4711"


def head_of(raw):
    return raw.replace(b"\r\n", b"\n").split(b"\n\n", 1)[0] + b"\n\n"


class FakeIMAP:
    mails, bodies, logins = [], [], []

    def __init__(self, *a, **k):
        pass

    def login(self, user, pw):
        FakeIMAP.logins.append((user, pw))

    def select(self, folder, readonly=False):
        assert readonly
        return "OK", [b"1"]

    def uid(self, cmd, uid, *args):
        if cmd == "SEARCH":
            want = args[-1].strip('"').encode()
            hits = [str(i + 1).encode() for i, m in enumerate(self.mails) if want in head_of(m)]
            return "OK", [b" ".join(hits)]
        raw = self.mails[int(uid) - 1]
        if "HEADER" in args[0]:
            return "OK", [(b"1", head_of(raw)), b")"]
        FakeIMAP.bodies.append(raw)
        return "OK", [(b"1", raw), b")"]

    def logout(self):
        pass


SECURITY = (b"From: Apple <appleid@id.apple.com>\nSubject: Dein Sicherheitscode\nMessage-ID: <sec@apple>\n\nCode 123456\n")


def once(client, **kw):  # noqa: F811
    data = {"host": "imap.example.org", "username": "ich@example.org", "password": GEHEIM, **kw}
    r = client.post("/import/einmal", data=data)
    for _ in range(50):
        if not client.main.importer.lock.locked():
            break
        time.sleep(.05)
    return r


def test_one_time_fetch_stores_no_credentials(client, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.mails, FakeIMAP.bodies, FakeIMAP.logins = [SECURITY, (FIX / "apple_kauf.eml").read_bytes()], [], []
    r = once(client)
    assert "nicht gespeichert" in r.text
    assert FakeIMAP.logins == [("ich@example.org", GEHEIM)]
    assert [m["title"] for m in client.main.db.list_movies()] == ["Asteroid City"]
    assert client.main.settings.mailboxes == [] and not (tmp_path / "mailboxes.json").exists()
    for f in tmp_path.rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert GEHEIM.encode() not in data and b"ich@example.org" not in data, f
    assert GEHEIM not in caplog.text and GEHEIM not in r.text
    # Die Sicherheitsmail von Apple wurde nie geladen
    assert len(FakeIMAP.bodies) == 1 and b"123456" not in FakeIMAP.bodies[0]


def test_one_time_fetch_checks_input(client):  # noqa: F811
    assert "gültigen IMAP-Server" in once(client, host="kein server").text
    assert "Passwort angeben" in once(client, password="").text


def mbox(*raws, sep=b"From 123@xxx Mon Jan 01 10:00:00 +0000 2024\n"):
    return b"\n".join(sep + r.replace(b"\r\n", b"\n") + b"\n" for r in raws)


def test_mbox_import(client):  # noqa: F811
    private = (b"From: Oma <oma@example.org>\nSubject: Rechnung\nMessage-ID: <oma@x>\n\nHallo\n\n"
               b">From hier an\n\nFrom nun an kein Trenner\n")
    data = mbox(private, (FIX / "apple_kauf.eml").read_bytes(), SECURITY, (FIX / "amazon_order_disc.eml").read_bytes())
    r = client.post("/import/dateien", files=[("files", ("Belege.mbox", data, "application/mbox"))])
    assert "2 Belege in 4 Mails gefunden" in r.text
    assert "Asteroid City" in [m["title"] for m in client.main.db.list_movies()]
    assert not client.main.db.message_seen("<oma@x>")
    r = client.post("/import/dateien", files=[("files", ("Belege.mbox", data, "application/mbox"))])
    assert "0 neue Positionen" in r.text


def test_mbox_thunderbird_without_extension_and_huge_mail(client):  # noqa: F811
    from app.receipts import MAX_MAIL_BYTES, read_mbox
    huge = b"From: a@apple.com\nSubject: Rechnung\n\n" + b"x" * 70 + b"\n" + (b"y" * 70 + b"\n") * 40000
    data = mbox(huge, (FIX / "apple_kauf.eml").read_bytes(), sep=b"From \n")
    parts = list(read_mbox(io.BytesIO(data)))
    assert len(parts) == 2 and MAX_MAIL_BYTES < len(parts[0]) < MAX_MAIL_BYTES + 200
    r = client.post("/import/dateien", files=[("files", ("Belege", data, "application/octet-stream"))])
    assert "1 Belege in 2 Mails gefunden: 1 neue" in r.text


def redirected(name):
    """So kommt eine per Filter umgeleitete Mail an: Absender bleibt, SPF scheitert, DKIM/DMARC bestehen."""
    return (b"Received: from haupt.example.org by zweit.example.org\n"
            b"Authentication-Results: zweit.example.org; spf=fail; dkim=pass header.d=example; dmarc=pass\n"
            b"X-Forwarded-To: belege@example.org\nResent-From: ich@example.org\nResent-To: belege@example.org\n"
            + (FIX / name).read_bytes().replace(b"\r\n", b"\n"))


def test_redirected_receipts_are_recognized():
    from app.receipts import maybe_receipt, parse_message
    for f in sorted(FIX.glob("*.eml")):
        assert parse_message(redirected(f.name))[1] == parse_message(f.read_bytes())[1], f.name
        assert maybe_receipt(head_of(f.read_bytes())), f.name


def test_encoded_apple_subject():
    from app.receipts import maybe_receipt
    assert maybe_receipt(b"From: Apple <no_reply@email.apple.com>\nSubject: =?UTF-8?B?RGVpbmUgUmVjaG51bmcgdm9uIEFwcGxl?=\n\n")
    assert not maybe_receipt(b"From: \"apple.com\" <x@evil.example>\nSubject: Rechnung\n\n")


def test_pages_explain_access(client):  # noqa: F811
    page = client.get("/import").text
    assert "ganze Postfach" in page and "Setup → Postfächer" in page and "Konfiguration → Postfächer" not in page
    assert "ganze Postfach" in client.get("/einstellungen").text


def test_backup_excludes_credentials_and_restore_shows_hint(client, tmp_path):  # noqa: F811
    from pathlib import Path, PurePath
    import yaml
    cfg = yaml.safe_load((Path(__file__).parent.parent / "cinema_os/config.yaml").read_text())
    data = PurePath("/data/addons/data/x_cinema_os")          # so prüft der Supervisor
    hit = lambda n: any((data / n).match(e) for e in cfg["backup_exclude"])  # noqa: E731
    assert hit("mailboxes.json") and hit(".mailboxes-ab12") and not hit("cinema_os.db")

    for n in ("privat", "alt"):
        client.post("/postfaecher", data={"name": n, "host": "imap.example.org", "username": "ich@example.org",
                                          "password": GEHEIM})
    assert "Zugangsdaten fehlen" not in client.get("/import").text
    assert GEHEIM.encode() not in b"".join(p.read_bytes() for p in tmp_path.glob("cinema_os.db*"))
    (tmp_path / "mailboxes.json").unlink()                     # Wiederherstellung ohne Zugangsdaten
    assert "Zugangsdaten fehlen für: alt, privat" in client.get("/import").text
    client.post("/postfaecher", data={"name": "privat", "host": "imap.example.org", "username": "ich@example.org",
                                      "password": GEHEIM})
    assert "Zugangsdaten fehlen für: alt." in client.get("/import").text
    client.post("/postfaecher/vergessen")
    assert "Zugangsdaten fehlen" not in client.get("/einstellungen").text
    assert client.main.missing_mailboxes() == []


def test_every_upload_page_has_companion_app_hint():
    from pathlib import Path
    tpl = Path(__file__).parent.parent / "cinema_os/app/templates"
    pages = [p for p in tpl.glob("*.html") if 'type="file"' in p.read_text() or "getUserMedia" in p.read_text()]
    assert len(pages) >= 5
    for p in pages:
        assert '_appnote.html' in p.read_text(), p.name
