"""Öffnet eine Mail in Thunderbird. Thunderbird selbst markiert sie dabei als gelesen.

Dieses Programm ändert nichts am Postfach und braucht kein Mailpasswort.
"""

from __future__ import annotations

import base64
import configparser
import ctypes
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

# Die Kennung stammt aus einer fremden Mail und landet in einem Programmaufruf.
_KENNUNG = re.compile(r"[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~.@:\[\]]{3,250}")


class ThunderbirdFehler(Exception):
    pass


def _installierte_profile() -> list[Path]:
    """Die Profile des fest installierten Thunderbird in diesem Windows-Konto."""
    basis = Path(os.environ.get("APPDATA") or "?") / "Thunderbird"
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read_string((basis / "profiles.ini").read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, configparser.Error):
        return []
    profile = []
    for abschnitt in cp.sections():
        if abschnitt.lower().startswith("profile") and (pfad := cp.get(abschnitt, "Path", fallback="").strip()):
            profile.append(basis / pfad if cp.get(abschnitt, "IsRelative", fallback="1").strip() == "1" else Path(pfad))
    return profile


def als_profil(ordner: str) -> Path | None:
    """Der Profilordner, auch wenn der Ordner von Thunderbird Portable gewählt wurde. Ohne IMAP-Postfach: None."""
    if not ordner or not Path(ordner).is_absolute():
        return None
    for unter in ("", "Data/profile", "profile"):
        if (Path(ordner) / unter / "ImapMail").is_dir():
            return Path(ordner) / unter
    return None


@dataclass(frozen=True)
class Postfach:
    profil: Path
    konto: str  # Ordner unter ImapMail
    name: str  # Benutzername, sonst das Konto
    offline: bool  # liegt der Posteingang auf diesem Rechner?

    @property
    def kennung(self) -> str:
        return hashlib.sha256(f"{self.profil}|{self.konto}".encode("utf-8")).hexdigest()[:16]


def _benutzer(profil: Path) -> dict[str, str]:
    """Kontoordner -> Benutzername, aus den Einstellungen von Thunderbird. Passwörter stehen dort nicht."""
    try:
        text = (profil / "prefs.js").read_text("utf-8", errors="replace")
    except OSError:
        return {}
    werte: dict[str, dict[str, str]] = {}
    for nr, name, wert in re.findall(r'(?m)^user_pref\("mail\.server\.(server\d+)\.(directory-rel|userName)", ("(?:[^"\\]|\\.)*")\);', text):
        try:
            werte.setdefault(nr, {})[name] = json.loads(wert)
        except ValueError:
            pass
    return {w["directory-rel"].rsplit("/", 1)[-1]: w["userName"] for w in werte.values() if w.get("userName") and
            w.get("directory-rel", "").startswith("[ProfD]ImapMail/")}


def _eigene_ordner() -> list[Path]:
    """Dokumente, Desktop und Downloads dort, wo Windows sie wirklich hat, etwa auf der NAS oder in OneDrive."""
    import winreg
    ordner = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            for name in ("Personal", "Desktop", "{374DE290-123F-4565-9164-39C4925E467B}"):
                try:
                    ordner.append(Path(os.path.expandvars(winreg.QueryValueEx(k, name)[0])))
                except (OSError, TypeError):
                    pass
    except OSError:
        pass
    return ordner


def _portable(ordner: Path) -> list[str]:
    """Ordner direkt darin, die nach Thunderbird heißen."""
    try:
        return [str(p) for p in ordner.iterdir() if "thunderbird" in p.name.lower() and p.is_dir()]
    except OSError:
        return []


def postfaecher(weiteres: str = "") -> list[Postfach]:
    """IMAP-Postfächer in diesem Windows-Konto, fest installiert oder portabel an den üblichen Stellen. Liest keine Mails."""
    lokal, heim = Path(os.environ.get("LOCALAPPDATA") or "?"), Path(os.environ.get("USERPROFILE") or "?")
    orte = [weiteres, *map(str, _installierte_profile()), str(lokal / "Thunderbird" / "Portable")]
    for o in dict.fromkeys((lokal, heim, heim / "Desktop", heim / "Documents", heim / "Downloads", heim / "PortableApps",
                            *_eigene_ordner())):
        orte += _portable(o)
    gefunden: dict[str, Postfach] = {}
    for ort in orte:
        if not (profil := als_profil(ort)):
            continue
        benutzer = _benutzer(profil)
        try:
            konten = sorted(p for p in (profil / "ImapMail").iterdir() if p.is_dir() and (p / "INBOX.msf").is_file())
        except OSError:
            continue
        for k in konten:
            try:
                offline = (k / "INBOX").stat().st_size > 0
            except OSError:
                offline = False
            p = Postfach(profil, k.name, f"{benutzer[k.name]} ({k.name})" if k.name in benutzer else k.name, offline)
            gefunden.setdefault(os.path.normcase(k), p)
    return list(gefunden.values())


@dataclass(frozen=True)
class Mailordner:
    pfad: str  # unter dem Kontoordner, etwa „INBOX.sbd/Rechnungen“
    name: str  # lesbar, etwa „Posteingang › Rechnungen“
    groesse: int  # 0: leer oder nicht offline verfügbar


def _lesbar(name: str) -> str:
    """IMAP schreibt Umlaute in Ordnernamen als „&APw-“ (Base64 mit Komma, UTF-16)."""
    def teil(m):
        try:
            return base64.b64decode(m[1].replace(",", "/") + "=" * (-len(m[1]) % 4), validate=True).decode("utf-16-be") if m[1] else "&"
        except ValueError:
            return m[0]
    return re.sub(r"&([A-Za-z0-9+,]*)-", teil, name)


def ordnername(pfad: str) -> str:
    teile = [t.removesuffix(".sbd") for t in pfad.split("/")]
    return " › ".join("Posteingang" if i == 0 and t.upper() == "INBOX" else _lesbar(t) for i, t in enumerate(teile))


def mailordner(konto: Path) -> list[Mailordner]:
    """Alle Ordner des Kontos, die Thunderbird kennt (jeder hat eine .msf-Datei). Liest keine Mails."""
    liste = []
    try:
        for msf in konto.rglob("*.msf"):
            mbox = msf.with_suffix("")
            pfad = mbox.relative_to(konto).as_posix()
            if all(t.endswith(".sbd") for t in pfad.split("/")[:-1]):
                liste.append(Mailordner(pfad, ordnername(pfad), mbox.stat().st_size if mbox.is_file() else 0))
    except OSError:
        pass
    return sorted(liste, key=lambda o: (not o.pfad.upper().startswith("INBOX"), o.name.lower()))


def _programm(profil: Path) -> Path:
    """Thunderbird Portable: das Profil liegt unter <Ordner>\\Data\\profile."""
    ordner = profil.parent.parent
    for teil in ("App/Thunderbird64/thunderbird.exe", "App/Thunderbird/thunderbird.exe", "ThunderbirdPortable.exe"):
        if (ordner / teil).is_file():
            return ordner / teil
    # Fest installiertes Thunderbird nur mit einem Profil, das ihm gehört: ein fremdes würde es womöglich umbauen
    if any(os.path.normcase(p) == os.path.normcase(profil) for p in _installierte_profile()):
        for umgebung, unter in (("ProgramW6432", ""), ("ProgramFiles", ""), ("ProgramFiles(x86)", ""), ("LOCALAPPDATA", ""),
                                ("LOCALAPPDATA", "Programs")):
            exe = Path(os.environ.get(umgebung) or "?") / unter / "Mozilla Thunderbird" / "thunderbird.exe"
            if exe.is_file():
                return exe
    raise ThunderbirdFehler("Thunderbird wurde nicht gefunden. Bitte dort von Hand weitermachen.")


def mail_oeffnen(profil: Path, kennung: str) -> None:
    if kennung.startswith("ohne-id-") or not _KENNUNG.fullmatch(kennung):
        raise ThunderbirdFehler("Diese Mail lässt sich nicht automatisch finden. Bitte in Thunderbird selbst "
                                "öffnen.")
    try:
        subprocess.Popen([str(_programm(profil)), "-profile", str(profil), f"mid:{kennung}"])
    except OSError as fehler:
        raise ThunderbirdFehler(f"Thunderbird ließ sich nicht öffnen ({type(fehler).__name__}).") from None


def _sitzung() -> list[str]:
    """Nur die eigene Windows-Anmeldung: auf dem Laptop kann daneben ein zweites Konto angemeldet sein."""
    nummer = ctypes.c_ulong()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(nummer)):
        return []
    return ["/FI", f"SESSION eq {nummer.value}"]


def laeuft() -> bool:
    try:
        liste = subprocess.run(["tasklist", "/FI", "IMAGENAME eq thunderbird.exe", *_sitzung(), "/FO", "CSV", "/NH"], capture_output=True,
                               timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return b"thunderbird.exe" in liste.lower()


def warten(lief: bool) -> None:
    """Zwischen zwei Entwürfen. Startet Thunderbird gerade erst, meldet ein zweiter Aufruf zu früh, es laufe schon."""
    time.sleep(1 if lief else 8)


def entwurf_oeffnen(profil: Path, an: str, betreff: str, text: Path, anhaenge: list[Path]) -> None:
    """Öffnet eine fertige Mail zum Ansehen. Senden drückt Klaus selbst, dafür gibt es hier keinen Weg.

    Der Text kommt aus einer Datei: Absätze und Sonderzeichen im Aufruf wären unsicher."""
    if not re.fullmatch(r"[A-Za-z0-9._+\-]+@[A-Za-z0-9.\-]+", an) or not re.fullmatch(r"[\w .]+", betreff):
        raise ThunderbirdFehler("Adresse oder Betreff enthält ungültige Zeichen.")
    dateien = ",".join(p.resolve().as_uri() for p in anhaenge)
    try:
        subprocess.Popen([str(_programm(profil)), "-profile", str(profil), "-compose",
                          f"to='{an}',subject='{betreff}',message='{text.resolve()}',attachment='{dateien}'"])
    except OSError as fehler:
        raise ThunderbirdFehler(f"Thunderbird ließ sich nicht öffnen ({type(fehler).__name__}).") from None
