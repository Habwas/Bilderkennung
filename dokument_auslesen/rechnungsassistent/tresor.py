"""Verschlüsselte gemeinsame Ablage auf der NAS (Klaus, 22.12.2026).

Mehrere Laptops teilen sich einen Ordner. Jede Datei darin ist mit AES-256-GCM verschlüsselt, mit einem
gemeinsamen Datenschlüssel. Auf jedem Laptop liegt dieser Schlüssel mit Windows-DPAPI geschützt: nur das
Windows-Konto, das ihn eingerichtet hat, kann ihn öffnen. Im Alltag gibt also niemand etwas ein.

Der Hauptschlüssel (256 Bit) entsteht zufällig auf dem ersten Laptop. Lesbar geschrieben bewahrt Klaus ihn auf.
Mit ihm wird ein weiterer Laptop eingerichtet oder einer, dessen Windows neu ist.

Wer den Ordner ohne Schlüssel öffnet, sieht nur Datensalat. Der Pfad jeder Datei ist in ihre Verschlüsselung
eingebunden: eine Datei unter fremdem Namen lässt sich nicht unterschieben.

Die Verschlüsselung ist freiwillig (Klaus, 22.12.2026): Ohne Schlüssel (None) liegen dieselben Dateien lesbar da.
Was gilt, merkt sich jeder Laptop selbst. Eine geänderte Kopfdatei schaltet die Verschlüsselung also nicht ab.
Nachträglich verschlüsseln geht (umzug.verschluesseln), zurück nicht.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import secrets
from ctypes import wintypes
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KOPF = "tresor.json"  # unverschlüsselt: woran man den Ordner und den passenden Schlüssel erkennt
DATEN = "daten"  # darin die verschlüsselten Dateien, Name wie im Programm plus ENDUNG
ENDUNG = ".tresor"
_MAGIE = b"RATRESOR1\n"
_PRUEFTEXT = b"Rechnungs-Assistent"


class TresorFehler(OSError):
    """Schlüssel passt nicht, Datei ist beschädigt oder der Ordner gehört nicht dem Programm. Ein OSError: wer bisher
    mit einer fehlenden NAS rechnet, schreibt dann ebenso nichts."""


# --- Schlüssel ----------------------------------------------------------------


def neuer_schluessel() -> bytes:
    return secrets.token_bytes(32)


def als_text(schluessel: bytes) -> str:
    """Hauptschlüssel zum Aufschreiben: 52 Zeichen in Vierergruppen, nur Großbuchstaben und 2–7 (Base32)."""
    roh = base64.b32encode(schluessel).decode("ascii").rstrip("=")
    return "-".join(roh[i:i + 4] for i in range(0, len(roh), 4))


def aus_text(text: str) -> bytes:
    """Genau so, wie er angezeigt wurde (Klaus, 22.12.2026). Nur Leerraum davor und danach zählt nicht, den bringt
    das Kopieren oft mit."""
    text = text.strip()
    if not re.fullmatch(r"[A-Z2-7]{4}(-[A-Z2-7]{4}){12}", text):
        raise TresorFehler("Der Hauptschlüssel hat 13 Gruppen zu je 4 Zeichen aus A bis Z und 2 bis 7, getrennt "
                           "durch Bindestriche, genau wie angezeigt.")
    return base64.b32decode(text.replace("-", "") + "====")


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(inhalt: bytes, schuetzen: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    puffer = ctypes.create_string_buffer(inhalt, len(inhalt))
    rein = _Blob(len(inhalt), ctypes.cast(puffer, ctypes.POINTER(ctypes.c_char)))
    raus = _Blob()
    ohne_fenster = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if schuetzen:
        ok = crypt32.CryptProtectData(ctypes.byref(rein), "Rechnungs-Assistent", None, None, None, ohne_fenster,
                                      ctypes.byref(raus))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(rein), None, None, None, None, ohne_fenster, ctypes.byref(raus))
    if not ok:
        raise TresorFehler("Der Schlüssel dieses Laptops lässt sich nicht öffnen. Bitte mit dem "
                           "Hauptschlüssel neu einrichten.")
    try:
        return ctypes.string_at(raus.pbData, raus.cbData)
    finally:
        kernel32.LocalFree(raus.pbData)


def schuetzen(schluessel: bytes) -> bytes:
    """Für die Datei auf diesem Laptop: nur dieses Windows-Konto kann sie wieder öffnen."""
    return _dpapi(schluessel, True)


def oeffnen(geschuetzt: bytes) -> bytes:
    return _dpapi(geschuetzt, False)


# --- Ordner -------------------------------------------------------------------


def _pruefwert(schluessel: bytes) -> str:
    nonce = secrets.token_bytes(12)
    return base64.b64encode(nonce + AESGCM(schluessel).encrypt(nonce, _PRUEFTEXT, b"pruef")).decode("ascii")


def ist_tresor(ordner: Path) -> bool:
    return (ordner / KOPF).is_file()


def ist_offen(ordner: Path) -> bool:
    """Gemeinsamer Ordner ohne Verschlüsselung?"""
    try:
        return json.loads((ordner / KOPF).read_text("utf-8")).get("verschluesselt") is False
    except (OSError, ValueError, AttributeError):
        return False


def ist_verschluesselt(ordner: Path) -> bool:
    """Nur wenn die Kopfdatei es sagt; ohne NAS: nein."""
    try:
        return "pruefwert" in json.loads((ordner / KOPF).read_text("utf-8"))
    except (OSError, ValueError, TypeError):
        return False


def anlegen(ordner: Path, schluessel: bytes | None) -> None:
    """Macht einen (leeren oder neuen) Ordner zum Tresor, ohne Schlüssel unverschlüsselt. Gibt es dort schon einen: FileExistsError."""
    ordner.mkdir(parents=True, exist_ok=True)
    with open(ordner / KOPF, "x", encoding="utf-8") as f:
        f.write(_kopf(schluessel))
    (ordner / DATEN).mkdir(exist_ok=True)


def _kopf(schluessel: bytes | None) -> str:
    return json.dumps({"art": "Rechnungs-Assistent, gemeinsame Daten", "fassung": 1,
                       **({"pruefwert": _pruefwert(schluessel)} if schluessel else {"verschluesselt": False})}, indent=1)


def umschalten(ordner: Path, schluessel: bytes) -> None:
    """Ab jetzt gelten die verschlüsselten Dateien, für alle Laptops. In einem Schritt."""
    if not ist_offen(ordner):
        raise TresorFehler("Der gemeinsame Ordner ist nicht mehr unverschlüsselt.")
    neu = ordner / f"{KOPF}.{secrets.token_hex(4)}.neu"
    with open(neu, "x", encoding="utf-8") as f:
        f.write(_kopf(schluessel))
        f.flush()
        os.fsync(f.fileno())
    os.replace(neu, ordner / KOPF)


def passt(ordner: Path, schluessel: bytes | None) -> bool:
    """Gehört der Schlüssel zu diesem Ordner? None: ist er unverschlüsselt?"""
    if schluessel is None:
        return ist_offen(ordner)
    try:
        roh = base64.b64decode(json.loads((ordner / KOPF).read_text("utf-8"))["pruefwert"])
        return AESGCM(schluessel).decrypt(roh[:12], roh[12:], b"pruef") == _PRUEFTEXT
    except (InvalidTag, ValueError, KeyError, TypeError):
        return False


class Tresor:
    def __init__(self, ordner: Path, schluessel: bytes | None):
        self.ordner = Path(ordner)
        self._aes = AESGCM(schluessel) if schluessel else None
        self._endung = ENDUNG if schluessel else ""

    def _datei(self, name: str) -> Path:
        teile = PurePosixPath(name).parts
        if not teile or name.startswith("/") or any(t in ("", ".", "..") or re.search(r'[\\:*?"<>|]', t)
                                                    for t in teile):
            raise TresorFehler("Ungültiger Name im gemeinsamen Ordner")
        return self.ordner.joinpath(DATEN, *teile[:-1], teile[-1] + self._endung)

    def verbunden(self) -> None:
        """Ohne NAS nie so tun, als gäbe es eine Datei nicht: sonst finge ein Laptop mit leerem Zustand an."""
        if not ist_tresor(self.ordner):
            raise OSError("Der gemeinsame Ordner ist nicht erreichbar. Ist die NAS verbunden?")
        if self._aes is None and ist_verschluesselt(self.ordner):  # sonst schriebe dieser Laptop lesbar weiter
            raise TresorFehler("Der gemeinsame Ordner ist inzwischen verschlüsselt. Bitte das Programm beenden, neu "
                               "öffnen und den Hauptschlüssel eingeben.")

    def _verschluesseln(self, name: str, inhalt: bytes) -> bytes:
        if self._aes is None:
            return inhalt
        nonce = secrets.token_bytes(12)
        return _MAGIE + nonce + self._aes.encrypt(nonce, inhalt, name.encode("utf-8"))

    def lesen(self, name: str) -> bytes | None:
        """None: die Datei gibt es (noch) nicht."""
        self.verbunden()
        try:
            roh = self._datei(name).read_bytes()
        except FileNotFoundError:
            return None
        if self._aes is None:
            return roh
        if not roh.startswith(_MAGIE):
            raise TresorFehler(f"{name} im gemeinsamen Ordner ist keine Datei des Programms.")
        rest = roh[len(_MAGIE):]
        try:
            return self._aes.decrypt(rest[:12], rest[12:], name.encode("utf-8"))
        except InvalidTag:
            raise TresorFehler(f"{name} im gemeinsamen Ordner ist beschädigt oder gehört zu einem anderen "
                               "Schlüssel.") from None

    def vorhanden(self, name: str) -> bool:
        self.verbunden()
        return self._datei(name).is_file()

    def _zwischen(self, ziel: Path, inhalt: bytes) -> Path:
        ziel.parent.mkdir(parents=True, exist_ok=True)
        zwischen = ziel.with_name(f"{ziel.name}.{secrets.token_hex(4)}.neu")
        with open(zwischen, "xb") as f:
            f.write(inhalt)
            f.flush()
            os.fsync(f.fileno())
        return zwischen

    def anlegen(self, name: str, inhalt: bytes) -> None:
        """Neue Datei, überschreibt nie (FileExistsError). Erst ganz geschrieben, dann unter ihrem Namen."""
        self.verbunden()
        ziel = self._datei(name)
        zwischen = self._zwischen(ziel, self._verschluesseln(name, inhalt))
        try:
            os.rename(zwischen, ziel)  # unter Windows: Fehler, wenn das Ziel schon da ist
        except OSError:
            zwischen.unlink(missing_ok=True)
            raise

    def schreiben(self, name: str, inhalt: bytes) -> None:
        """Ersetzt die Datei in einem Schritt: es bleibt nie eine halbe."""
        self.verbunden()
        ziel = self._datei(name)
        os.replace(self._zwischen(ziel, self._verschluesseln(name, inhalt)), ziel)

    def loeschen(self, name: str, inhalt: bytes) -> None:
        """Endgültig, nur wenn es noch genau diese Datei ist. Leere Ordner darüber gehen mit."""
        if self.lesen(name) != inhalt:
            raise TresorFehler(f"{name} im gemeinsamen Ordner hat sich geändert.")
        pfad = self._datei(name)
        pfad.unlink()
        for ordner in list(pfad.parents)[:len(PurePosixPath(name).parts) - 1]:
            try:
                ordner.rmdir()
            except OSError:
                break

    def namen(self, unter: str = "") -> list[str]:
        """Alle Dateien (Namen wie im Programm), auf Wunsch nur unter einem Ordner."""
        self.verbunden()
        basis = self.ordner / DATEN
        return sorted(p.relative_to(basis).as_posix().removesuffix(self._endung) for p in basis.rglob("*" + self._endung)
                      if p.is_file() and p.suffix != ".neu" and (self._aes or p.suffix != ENDUNG) and p.relative_to(basis).as_posix().startswith(unter))
