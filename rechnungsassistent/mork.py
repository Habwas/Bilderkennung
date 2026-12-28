"""Kleiner, nur lesender Parser für Thunderbirds Indexdateien (.msf, Mork-Format).

Mork besteht aus Wörterbüchern <(id=wert)>, Zeilen [id:scope(^spalte^wert)] und
Tabellen {id:scope ...}. Spätere Einträge ändern frühere. Änderungen können in
Gruppen @$${n{@ ... @$$}n}@ stehen, die erst mit ihrem Ende gültig sind.
"""

from __future__ import annotations

import re

_GRUPPE_ANFANG = re.compile(rb"@\$\$\{([0-9A-Fa-f]+)\{@")
_ID = re.compile(rb"(-?)([0-9A-Fa-f]+)(?::(\^?)([^\s\[\](){}<>^=]+))?")

_GLATT = re.compile(rb"[^)\\$]+")  # Text ohne Sonderzeichen, in einem Stück
_STELLE = re.compile(rb"!\s*[0-9A-Fa-f]*")

MSGS = "ns:msg:db:row:scope:msgs:all"


class MorkFehler(Exception):
    pass


def _nur_gueltige_gruppen(daten: bytes) -> bytes:
    """Entfernt abgebrochene und unvollständige Änderungsgruppen."""
    teile, pos = [], 0
    while m := _GRUPPE_ANFANG.search(daten, pos):
        teile.append(daten[pos:m.start()])
        ende = b"@$$}" + m.group(1) + b"}@"
        stelle = daten.find(ende, m.end())
        naechste = _GRUPPE_ANFANG.search(daten, m.end())
        if stelle < 0 or (naechste and naechste.start() < stelle):
            # nie abgeschlossen: bis zur nächsten Gruppe überspringen
            pos = naechste.start() if naechste else len(daten)
            continue
        teile.append(daten[m.end():stelle])
        pos = stelle + len(ende)
    teile.append(daten[pos:])
    return b"\n".join(teile)


class Mork:
    def __init__(self, daten: bytes):
        if not daten.startswith(b"// <!-- <mdb:mork:z"):
            raise MorkFehler("Die Indexdatei hat kein bekanntes Format")
        self.d = _nur_gueltige_gruppen(daten.split(b"\n", 1)[1] if b"\n" in daten else b"")
        self.p = 0
        self.spalten: dict[str, str] = {}
        self.werte: dict[str, str] = {}
        self.zeilen: dict[tuple[str, str], dict[str, str]] = {}
        self.tabellen: dict[tuple[str, str], set[str]] = {}
        try:
            self._alles()
        except (IndexError, ValueError):
            raise MorkFehler("Die Indexdatei ist unvollständig") from None

    # --- Zeichenebene ---

    def _leer(self) -> None:
        d = self.d
        while self.p < len(d):
            if d[self.p] in b" \t\r\n":
                self.p += 1
            elif d.startswith(b"//", self.p):
                ende = d.find(b"\n", self.p)
                self.p = len(d) if ende < 0 else ende
            else:
                return

    def _wert(self) -> str:
        """Liest ab der aktuellen Stelle bis zur schließenden Klammer."""
        d, aus = self.d, bytearray()
        while (c := d[self.p]) != 0x29:  # )
            if m := _GLATT.match(d, self.p):
                aus += m[0]
                self.p = m.end()
                continue
            if c == 0x5C:  # Backslash
                self.p += 1
                if d[self.p] == 0x0D:
                    self.p += 1
                    if d[self.p] != 0x0A:
                        continue
                if d[self.p] != 0x0A:
                    aus.append(d[self.p])
            elif c == 0x24:  # $XX
                try:
                    aus.append(int(d[self.p + 1:self.p + 3], 16))
                    self.p += 2
                except ValueError:
                    aus.append(c)
            self.p += 1
        self.p += 1
        return aus.decode("utf-8", "replace")

    def _kennung(self, scope: str) -> tuple[bool, str, str]:
        m = _ID.match(self.d, self.p)
        if not m:
            raise MorkFehler("Die Indexdatei ist beschädigt")
        self.p = m.end()
        if m.group(4):
            roh = m.group(4).decode("latin-1")
            scope = self.spalten.get(roh.upper(), roh) if m.group(3) else roh
        return bool(m.group(1)), m.group(2).decode().upper(), scope

    # --- Strukturen ---

    def _alles(self) -> None:
        while True:
            self._leer()
            if self.p >= len(self.d):
                return
            c = self.d[self.p:self.p + 1]
            if c == b"<":
                self._woerterbuch()
            elif c == b"{":
                self._tabelle()
            elif c == b"[":
                self._zeile("")
            else:
                self.p += 1

    def _woerterbuch(self) -> None:
        self.p += 1
        ziel = self.werte
        while True:
            self._leer()
            c = self.d[self.p]
            if c == 0x3E:  # >
                self.p += 1
                return
            if c == 0x3C:  # <(a=c)> schaltet auf Spaltennamen um
                ende = self.d.index(b">", self.p)
                if b"a=c" in self.d[self.p:ende]:
                    ziel = self.spalten
                self.p = ende + 1
            elif c == 0x28:  # (
                gleich = self.d.index(b"=", self.p)
                name = self.d[self.p + 1:gleich].strip().decode("latin-1").upper()
                self.p = gleich + 1
                ziel[name] = self._wert()
            else:
                self.p += 1

    def _zeile(self, scope: str) -> str:
        self.p += 1
        self._leer()
        ersetzen, kennung, scope = self._kennung(scope)
        zeile = self.zeilen.setdefault((scope, kennung), {})
        if ersetzen:
            zeile.clear()
        while True:
            self._leer()
            c = self.d[self.p]
            if c == 0x5D:  # ]
                self.p += 1
                return kennung
            if c == 0x28:
                self.p += 1
                self._zelle(zeile)
            elif c == 0x5B:  # Metazeile
                self.p = self.d.index(b"]", self.p) + 1
            else:
                self.p += 1

    def _zelle(self, zeile: dict[str, str]) -> None:
        m = re.compile(rb"\^([0-9A-Fa-f]+)|([^=^()]+)").match(self.d, self.p)
        if not m:
            self._wert()
            return
        self.p = m.end()
        if m.group(1):
            kennung = m.group(1).decode().upper()
            spalte = self.spalten.get(kennung, "^" + kennung)
        else:
            spalte = m.group(2).decode("latin-1").strip()
        trenner = self.d[self.p]
        if trenner == 0x3D:  # =
            self.p += 1
            zeile[spalte] = self._wert()
        elif trenner == 0x5E:  # ^
            self.p += 1
            zeile[spalte] = self.werte.get(self._wert().split(":")[0].upper(), "")
        else:
            self._wert()

    def _tabelle(self) -> None:
        self.p += 1
        self._leer()
        ersetzen, kennung, scope = self._kennung("")
        mitglieder = self.tabellen.setdefault((scope, kennung), set())
        if ersetzen:
            mitglieder.clear()
        entfernen = False  # ein „-“ davor nimmt die nächste Zeile aus der Tabelle
        while True:
            self._leer()
            c = self.d[self.p]
            if c == 0x7D:  # }
                self.p += 1
                return
            if c == 0x7B:  # Metatabelle
                self._meta()
            elif c == 0x2D:  # -
                self.p += 1
                entfernen = True
            elif c == 0x21:  # !5 nennt nur die neue Stelle der Zeile davor
                self.p = _STELLE.match(self.d, self.p).end()
            elif c == 0x5B or c in b"0123456789ABCDEFabcdef":
                # [2(...)], wenn sich die Zeile zugleich geändert hat, sonst nur 2
                zeile = self._zeile(scope) if c == 0x5B else self._kennung(scope)[1]
                (mitglieder.discard if entfernen else mitglieder.add)(zeile)
                entfernen = False
            else:
                self.p += 1

    def _meta(self) -> None:
        self.p += 1
        while True:
            c = self.d[self.p]
            self.p += 1
            if c == 0x28:
                self._wert()
            elif c == 0x5B:
                self.p = self.d.index(b"]", self.p) + 1
            elif c == 0x7D:
                return

    # --- Ergebnis ---

    def nachrichten(self) -> dict[str, dict[str, str]]:
        """Alle Mails, die der Ordner laut Index enthält (Schlüssel -> Spalten)."""
        alle = self.tabellen.get((MSGS, "1"))
        return {
            kennung: zeile
            for (scope, kennung), zeile in self.zeilen.items()
            if scope == MSGS and "flags" in zeile and (alle is None or kennung in alle)
        }
