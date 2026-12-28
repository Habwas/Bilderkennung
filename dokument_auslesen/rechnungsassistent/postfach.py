"""Ungelesene Mails aus der lokalen Thunderbird-Kopie lesen. Ändert dort nichts."""

from __future__ import annotations

import email
import email.policy
import hashlib
import io
import logging
import mmap
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from bs4 import BeautifulSoup
from PIL import Image

from .freigabe import Freigabe, FreigabeFehler
from .mork import Mork, MorkFehler
from .thunderbird import ordnername

log = logging.getLogger(__name__)

GELESEN = 0x1
GELOESCHT = 0x8
OFFLINE = 0x80  # liegt vollständig auf diesem Rechner
TEILWEISE = 0x400
IMAP_GELOESCHT = 0x200000

# Thunderbird trennt Mails mit "From - <Datum>" oder nur "From ". Danach folgt
# immer eine Kopfzeile. So trennt ein "From ..." im Mailtext nicht versehentlich.
_TRENNER = re.compile(rb"(?:\A|(?<=\n))From (?:- [^\r\n]*)?\r?\n(?=[A-Za-z][A-Za-z0-9-]*:)")
_STATUS = re.compile(rb"^X-Mozilla-Status: *([0-9A-Fa-f]{4})", re.M | re.I)
_MSGID = re.compile(rb"^Message-ID:\s*<?([^>\s]+)>?", re.M | re.I)


@dataclass
class Anhang:
    name: str
    typ: str  # "pdf", "bild", "xml" oder "sonst"
    inhalt: bytes


@dataclass
class Mail:
    kennung: str
    absender_name: str = ""
    absender_adresse: str = ""
    an: str = ""
    betreff: str = ""
    datum: datetime | None = None
    text: str = ""
    anhaenge: list[Anhang] = field(default_factory=list)
    logos: int = 0
    offline: bool = True
    unvollstaendig: bool = False
    original: bytes = b""
    ordner: str = ""  # lesbarer Name, leer: Posteingang
    scan: tuple | None = None  # (Jahr, Dateiname) oder (0, Dateiname, Scan-Ordner), wenn es keine Mail, sondern ein gescannter Beleg ist

    @property
    def absender(self) -> str:
        if self.absender_name and self.absender_adresse:
            return f"{self.absender_name} <{self.absender_adresse}>"
        return self.absender_name or self.absender_adresse


def _hex(text: str | None) -> int:
    try:
        return int(text or "0", 16)
    except ValueError:
        return 0


def _dekodiert(text: str) -> str:
    try:
        return str(make_header(decode_header(text)))
    except Exception:
        return text


def html_zu_text(html: str) -> str:
    suppe = BeautifulSoup(html, "html.parser")
    for weg in suppe(["script", "style", "head", "title"]):
        weg.decompose()
    for umbruch in suppe.find_all("br"):
        umbruch.replace_with("\n")
    for zelle in suppe.find_all(["td", "th"]):
        zelle.append(" ")
    for block in suppe.find_all(["p", "div", "tr", "li", "h1", "h2", "h3", "table"]):
        block.append("\n")
    zeilen = [re.sub(r"[ \t\xa0]+", " ", z).strip() for z in suppe.get_text().splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(zeilen)).strip()


def _ist_logo(inhalt: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(inhalt)) as bild:
            return min(bild.size) < 300
    except Exception:
        return False


def _typ(art: str, name: str, inhalt: bytes) -> str:
    endung = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if inhalt[:1024].lstrip().startswith(b"%PDF") or b"%PDF-" in inhalt[:1024]:
        return "pdf"
    if art.startswith("image/") or endung in ("jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "webp", "heic", "heif"):
        return "bild"
    if art in ("application/xml", "text/xml") or endung == "xml":
        return "xml"
    return "sonst"


def mail_lesen(kennung: str, roh: bytes) -> Mail:
    """Zerlegt eine Mail. Thunderbirds eigene X-Mozilla-Zeilen fallen weg."""
    kopf, trenner, rumpf = roh.partition(b"\r\n\r\n" if b"\r\n\r\n" in roh[:200000] else b"\n\n")
    kopf = re.sub(rb"^X-Mozilla-[^\n]*\n(?:[ \t][^\n]*\n)*", b"", kopf + b"\n", flags=re.M | re.I)[:-1]
    roh = kopf + trenner + rumpf
    nachricht = email.message_from_bytes(roh, policy=email.policy.default)

    mail = Mail(kennung=kennung, original=roh)
    name, adresse = parseaddr(str(nachricht.get("From", "")))
    mail.absender_name, mail.absender_adresse = name, adresse
    mail.an = str(nachricht.get("To", ""))
    mail.betreff = re.sub(r"\s+", " ", str(nachricht.get("Subject", ""))).strip()
    try:
        mail.datum = parsedate_to_datetime(str(nachricht.get("Date", ""))).astimezone()
    except (TypeError, ValueError, OSError, OverflowError):
        pass

    klartext, html, html_roh = [], [], ""
    teile = [t for t in nachricht.walk() if not t.is_multipart()]
    for teil in teile:
        if teil.get_content_type() == "text/html" and not teil.get_filename():
            html_roh += _text(teil)
    nummer = 0
    for teil in teile:
        art, dateiname = teil.get_content_type(), teil.get_filename()
        anlage = teil.get_content_disposition() == "attachment"
        if art == "text/plain" and not dateiname and not anlage:
            klartext.append(_text(teil))
        elif art == "text/html" and not dateiname and not anlage:
            html.append(_text(teil))
        else:
            inhalt = teil.get_payload(decode=True) or b""
            nummer += 1
            cid = str(teil.get("Content-ID", "")).strip("<> ")
            if cid and f"cid:{cid}" in html_roh and art.startswith("image/") and _ist_logo(inhalt):
                mail.logos += 1
                continue
            name = re.sub(r"[\x00-\x1f]", "", dateiname or f"Anhang {nummer}").replace("\\", "/").split("/")[-1]
            if not inhalt:
                mail.unvollstaendig = True
            mail.anhaenge.append(Anhang(name, _typ(art, name, inhalt), inhalt))

    mail.text = "\n\n".join(t.strip() for t in klartext if t.strip())
    if not mail.text:
        mail.text = html_zu_text("\n".join(html))
    fehler = {type(f).__name__ for t in nachricht.walk() for f in t.defects}
    if fehler & {"StartBoundaryNotFoundDefect", "CloseBoundaryNotFoundDefect"}:
        mail.unvollstaendig = True
    return mail


def _text(teil) -> str:
    try:
        return teil.get_content()
    except (LookupError, UnicodeError, KeyError):
        return (teil.get_payload(decode=True) or b"").decode("latin-1")


def _naechste_trennung(puffer, ab: int):
    """Wie _TRENNER.search, aber viel schneller: springt mit find von Zeile zu Zeile, die mit „From “ beginnt."""
    if ab == 0 and (m := _TRENNER.match(puffer)):
        return m
    while (stelle := puffer.find(b"\nFrom ", max(ab - 1, 0))) >= 0:
        if m := _TRENNER.match(puffer, stelle + 1):
            return m
        ab = stelle + 2
    return None


def _abschnitte(puffer) -> list[tuple[int, int, int]]:
    """(Beginn der Trennzeile, Beginn der Mail, Ende der Mail)"""
    treffer, ab = [], 0
    while m := _naechste_trennung(puffer, ab):
        treffer.append((m.start(), m.end()))
        ab = m.end()
    enden = [t[0] for t in treffer[1:]] + [len(puffer)]
    return [(a, b, ende) for (a, b), ende in zip(treffer, enden)]


def _aus_index(kennung: str, zeile: dict[str, str]) -> Mail:
    name, adresse = parseaddr(_dekodiert(zeile.get("sender", "")))
    datum = _hex(zeile.get("date"))
    return Mail(
        kennung=kennung,
        absender_name=name,
        absender_adresse=adresse,
        betreff=_dekodiert(zeile.get("subject", "")),
        datum=datetime.fromtimestamp(datum).astimezone() if datum else None,
        offline=False,
    )


def ungelesene(freigabe: Freigabe, erledigt=frozenset(), probleme: list[str] | None = None, wieder=frozenset()) -> list[Mail]:
    """Alle ungelesenen Mails im Posteingang und in den dazu gewählten Ordnern, neueste zuerst.
    wieder: diese auch, wenn sie dort noch als gelesen stehen.

    Steht eine Mail in mehreren Ordnern, zählt sie einmal. Ist ein dazu gewählter Ordner nicht lesbar, kommt das in
    probleme und die übrigen gehen weiter; beim Posteingang gibt es wie immer einen Fehler.
    """
    mails = {m.kennung: m for m in _aus_ordner(freigabe, erledigt, "", wieder)}
    for pfad in freigabe.mailordner_gewaehlt():
        try:
            weitere = _aus_ordner(freigabe, erledigt, pfad, wieder)
        except (FreigabeFehler, MorkFehler, OSError):
            if probleme is not None:
                probleme.append(f"Der Mailordner „{ordnername(pfad)}“ ließ sich nicht lesen. Gibt es ihn noch? Sonst unter "
                                "„Einstellungen“ → „Mailordner“ abwählen.")
            continue
        for m in weitere:
            if m.kennung not in mails or m.offline and not mails[m.kennung].offline:
                m.ordner = ordnername(pfad)
                mails[m.kennung] = m
    return sorted(mails.values(), key=lambda m: m.datum.timestamp() if m.datum else 0, reverse=True)


def _aus_ordner(freigabe: Freigabe, erledigt, ordner: str, wieder=frozenset()) -> list[Mail]:
    """Gelesene Mails werden nicht zerlegt. Maßgeblich ist der Index (.msf)."""
    # Mails ohne Message-ID heißen nach ihrer Nummer im Ordner, die gibt es in jedem Ordner
    ohne_id = "ohne-id-" + (hashlib.sha256(ordner.encode("utf-8")).hexdigest()[:8] + "-" if ordner else "")
    offen = {}
    for schluessel, zeile in Mork(freigabe.postfach_index(ordner)).nachrichten().items():
        kennung = zeile.get("message-id", "").strip("<> ") or f"{ohne_id}{schluessel}"
        if _hex(zeile.get("flags")) & (GELOESCHT | IMAP_GELOESCHT | (0 if kennung in wieder else GELESEN)):
            continue
        if kennung not in erledigt:
            offen[kennung] = zeile
    if not offen:
        return []  # die Mails selbst gar nicht erst anfassen
    # Der Index nennt die Stelle jeder Mail. Nur dort lesen: ein Ordner kann mehrere GB haben.
    roh: dict[str, bytes] = {}
    with freigabe.postfach_original(ordner) as datei:
        if datei is None:
            return [_aus_index(k, z) for k, z in offen.items()]
        for kennung, zeile in offen.items():
            if not _hex(zeile.get("flags")) & TEILWEISE:
                if inhalt := _an_stelle(datei, zeile.get("storeToken", ""), "" if kennung.startswith(ohne_id) else kennung):
                    roh[kennung] = inhalt
    # Steht eine heruntergeladene Mail dort nicht, etwa weil Thunderbird gerade aufräumt: den ganzen Ordner durchsuchen
    fehlt = {k: z for k, z in offen.items() if k not in roh and _hex(z.get("flags")) & OFFLINE and
             not _hex(z.get("flags")) & TEILWEISE and (ordner, k, z.get("storeToken", "")) not in _vergeblich}
    if fehlt:
        log.warning("Mailordner ganz durchsucht, %d Mails standen nicht an ihrer Stelle", len(fehlt))
        roh |= _durchsuchen(freigabe, ordner, fehlt)
        _vergeblich.update((ordner, k, z.get("storeToken", "")) for k, z in fehlt.items() if k not in roh)
    return [mail_lesen(k, roh[k]) if k in roh else _aus_index(k, z) for k, z in offen.items()]


_vergeblich: set[tuple[str, str, str]] = set()  # auch in der ganzen Datei nicht gefunden: nicht jedes Mal neu suchen


def _kopf(roh: bytes) -> bytes:
    return re.split(rb"\r?\n\r?\n", roh[:65536], maxsplit=1)[0]


def _entfernt(kopf: bytes) -> bool:
    status = _STATUS.search(kopf)
    return bool(status and int(status.group(1), 16) & GELOESCHT)


def _an_stelle(datei, stelle: str, kennung: str) -> bytes | None:
    """Die Mail, die an dieser Stelle beginnt. None, wenn dort nicht genau diese steht (ohne Kennung: eine ohne)."""
    if not stelle.isdecimal():
        return None
    datei.seek(int(stelle))
    puffer = datei.read(1 << 18)
    anfang = _TRENNER.match(puffer)
    if not anfang:
        return None
    kopf = _kopf(puffer[anfang.end():])
    m = _MSGID.search(kopf)
    if _entfernt(kopf) or (m.group(1).decode("utf-8", "replace") if m else "") != kennung:
        return None
    teile, ab = bytearray(puffer), anfang.end()
    while not (ende := _naechste_trennung(teile, ab)):
        ab = max(anfang.end(), len(teile) - 1000)  # eine Trennzeile kann genau auf der Grenze liegen
        mehr = datei.read(1 << 20)
        if not mehr:
            return bytes(teile[anfang.end():])
        teile += mehr
    return bytes(teile[anfang.end():ende.start()])


def _durchsuchen(freigabe: Freigabe, ordner: str, gesucht: dict[str, dict[str, str]]) -> dict[str, bytes]:
    with freigabe.postfach_kopie(ordner) as mbox:
        if mbox.stat().st_size == 0:
            return {}
        with open(mbox, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as puffer:
            nach_kennung, nach_stelle = {}, {}
            for trenner, beginn, ende in _abschnitte(puffer):
                kopf = _kopf(puffer[beginn:min(ende, beginn + 65536)])
                if _entfernt(kopf):
                    continue
                if m := _MSGID.search(kopf):
                    nach_kennung[m.group(1).decode("utf-8", "replace")] = (beginn, ende)
                else:
                    nach_stelle[str(trenner)] = (beginn, ende)
            stellen = {k: nach_kennung.get(k) or nach_stelle.get(z.get("storeToken", "")) for k, z in gesucht.items()}
            return {k: puffer[s[0]:s[1]] for k, s in stellen.items() if s}
